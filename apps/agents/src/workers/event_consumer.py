"""Durable stream:events -> agent-graph consumer (WS-7, P0).

Closes the gap where Alertmanager/webhook alerts dead-ended after ingestion:
nothing consumed ``stream:events``, so no agent run started without a manual
trigger.

Delivery is at-least-once; correctness comes from:
- Consumer group + XACK only AFTER the graph step for that event is processed.
- Reclaim of pending entries from crashed workers (XAUTOCLAIM/XPENDING).
- Idempotent processing keyed on the application event ID (legacy entries use
  the stream entry ID while they are drained).
- Poison messages -> DLQ (reuse ingestion/dlq.py), never infinite retry.
- Postgres checkpointer (PostgresSaver) on this path so a paused/awaiting-human
  run's checkpoint survives a worker restart instead of being lost. NOTE: this
  consumer only STARTS new runs from events; it does not itself interrupt-resume
  an already-paused thread. Resumption of a paused approval gate is the approval
  path's job (see the operational execution branch in the actions router).

Auto-triggering the GRAPH does not auto-execute remediation: the
decision/approval gate (RiskPolicy, critical->approval, OPA fail-closed) is
unchanged. This wires detection->analysis, not detection->unattended-fix.
"""

from __future__ import annotations

import logging
import os
import time
import uuid
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

EVENTS_STREAM = os.environ.get("EVENTS_REDIS_STREAM", "stream:events")
CONSUMER_GROUP = os.environ.get("EVENTS_CONSUMER_GROUP", "rise-graph-workers")
CONSUMER_NAME = os.environ.get("EVENTS_CONSUMER_NAME", f"worker-{os.getpid()}")
PROCESSED_PREFIX = "events:processed:"
MAX_DELIVERIES = int(os.environ.get("EVENTS_MAX_DELIVERIES", "5"))


def get_checkpointer() -> Any:
    """Return the durable consumer checkpointer for the current environment.

    Production path MUST be PostgresSaver — a MemorySaver loses
    paused/awaiting-human incidents on worker restart. The SQLite dev fallback
    uses MemorySaver only for explicitly local/test environments.

    In current langgraph versions ``PostgresSaver.from_conn_string`` is a
    context manager; it is entered here and the open handle is cached on the
    module so the worker holds it for its whole lifetime.
    """
    db_url = os.getenv("DATABASE_URL", "")
    if db_url.lower().startswith("postgres"):
        try:
            from langgraph.checkpoint.postgres import PostgresSaver

            global _PG_CHECKPOINTER_CM
            _PG_CHECKPOINTER_CM = PostgresSaver.from_conn_string(db_url)
            saver = _PG_CHECKPOINTER_CM.__enter__()
            # Setup creates/verifies the checkpoint tables.  A setup failure is
            # a startup failure; falling through to MemorySaver would make a
            # supposedly durable worker silently lose resumable runs.
            saver.setup()
            logger.info("event_consumer: using PostgresSaver checkpointer")
            return saver
        except Exception as exc:
            logger.error(
                "event_consumer: PostgresSaver setup failed; refusing MemorySaver: %s",
                exc,
            )
            raise

    environment = os.getenv("ENVIRONMENT", "local").strip().lower()
    local_environments = {"local", "development", "dev", "test", "ci"}
    if environment in local_environments and (
        not db_url or db_url.lower().startswith("sqlite")
    ):
        from langgraph.checkpoint.memory import MemorySaver

        logger.info("event_consumer: using MemorySaver (explicit %s path)", environment)
        return MemorySaver()

    raise RuntimeError(
        "Durable event consumer requires a PostgreSQL DATABASE_URL; "
        "MemorySaver is available only for explicit local/test environments"
    )


_PG_CHECKPOINTER_CM: Any = None


def close_checkpointer() -> None:
    """Close the cached PostgresSaver context manager, if one is open.

    Called by the standalone worker on shutdown so its Postgres connection is
    released cleanly instead of being abandoned when the process exits.
    """
    global _PG_CHECKPOINTER_CM
    cm = _PG_CHECKPOINTER_CM
    _PG_CHECKPOINTER_CM = None
    if cm is None:
        return
    try:
        cm.__exit__(None, None, None)
        logger.info("event_consumer: checkpointer closed")
    except Exception as exc:  # pragma: no cover - shutdown best effort
        logger.warning("event_consumer: checkpointer close failed: %s", exc)


def _processed_key(entry_id: str) -> str:
    return f"{PROCESSED_PREFIX}{entry_id}"


def is_duplicate(redis_client: Any, entry_id: str) -> bool:
    try:
        return bool(redis_client.get(_processed_key(entry_id)))
    except Exception:
        return False


def mark_processed(
    redis_client: Any, entry_id: str, ttl_s: int = 7 * 24 * 3600
) -> None:
    try:
        # SETNX semantics: only first worker wins; redis-py set(nx=True) or mock.
        set_fn = getattr(redis_client, "set", None)
        if set_fn is not None:
            try:
                set_fn(_processed_key(entry_id), "1", ex=ttl_s, nx=True)
                return
            except TypeError:
                set_fn(_processed_key(entry_id), "1")
                return
    except Exception as exc:
        logger.warning("event_consumer: mark_processed failed: %s", exc)


def _delivery_key(entry_id: str) -> str:
    return f"events:deliveries:{entry_id}"


def _note_transient_failure(redis_client: Any, entry_id: str) -> int:
    """Count one failed delivery attempt; return the new attempt count.

    Best-effort against real Redis (INCR) with an in-memory-fake fallback
    (GET/SET). A counter failure never blocks the retry itself — it returns 1.
    """
    key = _delivery_key(entry_id)
    try:
        incr = getattr(redis_client, "incr", None)
        if callable(incr):
            return int(incr(key))
    except Exception:
        pass
    try:
        raw = redis_client.get(key)
        count = int(raw) if raw is not None else 0
    except Exception:
        return 1
    count += 1
    try:
        set_fn = getattr(redis_client, "set", None)
        if callable(set_fn):
            try:
                set_fn(key, str(count), ex=7 * 24 * 3600)
            except TypeError:
                set_fn(key, str(count))
    except Exception:
        pass
    return count


def _clear_delivery_counter(redis_client: Any, entry_id: str) -> None:
    try:
        delete_fn = getattr(redis_client, "delete", None)
        if callable(delete_fn):
            delete_fn(_delivery_key(entry_id))
    except Exception:
        pass


def _dlq_after_max_deliveries(
    redis_client: Any, entry_id: str, fields: dict[str, str], attempts: int
) -> None:
    from apps.api.src.services.ingestion.dlq import send_to_dlq_strict

    send_to_dlq_strict(
        redis_client,
        source=fields.get("source", "unknown"),
        raw_body=str(
            {"transport_id": entry_id, "fields": fields, "attempts": attempts}
        ).encode(),
        reason="consumer_max_deliveries_exceeded",
        error_detail=(
            f"stream entry {entry_id} failed {attempts} times "
            f"(max {MAX_DELIVERIES}); moved to DLQ to bound retries"
        ),
    )


def _ensure_group(redis_client: Any) -> None:
    try:
        redis_client.xgroup_create(EVENTS_STREAM, CONSUMER_GROUP, id="0", mkstream=True)
    except Exception as exc:
        # BUSYGROUP = already exists; anything else is logged, not fatal.
        if "BUSYGROUP" not in str(exc):
            logger.debug("event_consumer: xgroup_create: %s", exc)


def _fields_to_str(fields: Any) -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in dict(fields or {}).items():
        ks = k.decode() if isinstance(k, bytes) else str(k)
        vs = v.decode() if isinstance(v, bytes) else str(v)
        out[ks] = vs
    return out


def _send_consumer_to_dlq(
    redis_client: Any,
    *,
    entry_id: str,
    fields: dict[str, str],
    reason: str,
    error_detail: str,
) -> None:
    """Route a permanent envelope/reference failure to the DLQ strictly."""
    from apps.api.src.services.ingestion.dlq import send_to_dlq_strict

    send_to_dlq_strict(
        redis_client,
        source=fields.get("source", "unknown"),
        raw_body=str({"transport_id": entry_id, "fields": fields}).encode(),
        reason=reason,
        error_detail=error_detail,
    )


def _validate_persisted_references(
    db: Any,
    *,
    tenant_id: uuid.UUID,
    incident_id: uuid.UUID,
    event_id: uuid.UUID,
    project_id: Optional[uuid.UUID],
) -> None:
    """Validate the stream envelope against tenant-scoped persisted rows.

    The consumer remains unit-testable without a DB session.  When a session
    is supplied, an event is never allowed to start a graph run unless its
    persisted ``IncidentEvent``, ``Incident``, and resolved ``Project`` all
    belong to the asserted tenant and relationships agree.
    """
    from sqlalchemy import select
    from db.models import Incident, IncidentEvent, Project

    event_row = db.execute(
        select(IncidentEvent).where(
            IncidentEvent.id == event_id,
            IncidentEvent.tenant_id == tenant_id,
            IncidentEvent.incident_id == incident_id,
        )
    ).scalar_one_or_none()
    if event_row is None:
        raise ValueError("persisted incident event not found for stream envelope")

    incident = db.execute(
        select(Incident).where(
            Incident.id == incident_id,
            Incident.tenant_id == tenant_id,
        )
    ).scalar_one_or_none()
    if incident is None:
        raise ValueError("persisted incident not found for stream envelope")

    persisted_project = getattr(incident, "project_id", None)
    persisted_project_id = (
        uuid.UUID(str(persisted_project)) if persisted_project is not None else None
    )
    if project_id is not None and persisted_project_id != project_id:
        raise ValueError("stream project_id does not match incident project")

    resolved_project_id = project_id or persisted_project_id
    if resolved_project_id is None:
        # Pre-project contract: ``publish_event`` documents an empty project_id
        # for legacy incidents that predate the project aggregate. Tenant /
        # incident / event consistency is still enforced above; only the
        # project hop is skipped when neither side asserts one.
        return

    project = db.execute(
        select(Project).where(
            Project.id == resolved_project_id,
            Project.tenant_id == tenant_id,
        )
    ).scalar_one_or_none()
    if project is None:
        raise ValueError("persisted project not found for stream envelope")


def _validate_references_in_tenant_scope(
    db: Any,
    *,
    tenant_id: uuid.UUID,
    incident_id: uuid.UUID,
    event_id: uuid.UUID,
    project_id: Optional[uuid.UUID],
) -> None:
    """Validate persisted references with RLS scoped to the envelope tenant.

    ``_validate_persisted_references`` filters by ``tenant_id`` explicitly, but
    PostgreSQL row-level security additionally requires ``app.current_tenant_id``
    to be set on the connection or every SELECT returns zero rows.  Borrowing the
    caller's session through ``tenant_session`` sets (and then clears) that GUC.
    """
    from db.session import tenant_session

    with tenant_session(str(tenant_id), db=db):
        _validate_persisted_references(
            db,
            tenant_id=tenant_id,
            incident_id=incident_id,
            event_id=event_id,
            project_id=project_id,
        )


def process_entry(
    entry_id: str,
    fields: dict[str, str],
    *,
    redis_client: Any,
    run_graph: Optional[Callable[..., Any]] = None,
    checkpointer: Any = None,
    db: Any = None,
) -> str:
    """Process one stream entry. Returns 'ok' | 'duplicate' | 'dlq'.

    - XACK is performed by the caller ONLY on 'ok'/'duplicate'/'dlq' (i.e.
      after processing). Transient failures raise so the entry stays pending
      for reclaim; poison messages are DLQ'd and acked (no infinite loop).
    """
    # Application event identity is the idempotency key.  Older producers did
    # not include it, so retain transport-id semantics only for those legacy
    # entries while they are drained.
    event_id_raw = fields.get("event_id")
    dedup_id = event_id_raw.strip() if event_id_raw is not None else entry_id
    if is_duplicate(redis_client, dedup_id):
        return "duplicate"

    event_uuid: Optional[uuid.UUID] = None
    if event_id_raw is not None:
        try:
            event_uuid = uuid.UUID(event_id_raw.strip())
        except (ValueError, TypeError, AttributeError):
            _send_consumer_to_dlq(
                redis_client,
                entry_id=entry_id,
                fields=fields,
                reason="consumer_bad_uuid",
                error_detail=f"stream entry {entry_id} has a non-UUID event_id",
            )
            mark_processed(redis_client, dedup_id)
            return "dlq"

    tenant_id = (fields.get("tenant_id") or "").strip()
    incident_id = (fields.get("incident_id") or "").strip()
    if not tenant_id or not incident_id:
        _send_consumer_to_dlq(
            redis_client,
            entry_id=entry_id,
            fields=fields,
            reason="consumer_missing_ids",
            error_detail=f"stream entry {entry_id} lacks tenant_id/incident_id",
        )
        mark_processed(redis_client, dedup_id)
        return "dlq"
    try:
        tid = uuid.UUID(tenant_id)
        iid = uuid.UUID(incident_id)
    except (ValueError, TypeError, AttributeError):
        _send_consumer_to_dlq(
            redis_client,
            entry_id=entry_id,
            fields=fields,
            reason="consumer_bad_uuid",
            error_detail=f"stream entry {entry_id} has non-UUID tenant_id/incident_id",
        )
        mark_processed(redis_client, dedup_id)
        return "dlq"

    project_id_raw = (fields.get("project_id") or "").strip()
    project_uuid: Optional[uuid.UUID] = None
    if project_id_raw:
        try:
            project_uuid = uuid.UUID(project_id_raw)
        except (ValueError, TypeError, AttributeError):
            _send_consumer_to_dlq(
                redis_client,
                entry_id=entry_id,
                fields=fields,
                reason="consumer_bad_uuid",
                error_detail=f"stream entry {entry_id} has a non-UUID project_id",
            )
            mark_processed(redis_client, dedup_id)
            return "dlq"

    if db is not None:
        if event_uuid is None:
            # A DB-backed consumer cannot prove the source event for a legacy
            # envelope.  Keep the old no-DB unit contract, but fail closed when
            # persistence validation is available.
            _send_consumer_to_dlq(
                redis_client,
                entry_id=entry_id,
                fields=fields,
                reason="consumer_missing_event_id",
                error_detail=f"stream entry {entry_id} lacks event_id",
            )
            mark_processed(redis_client, dedup_id)
            return "dlq"
        try:
            _validate_references_in_tenant_scope(
                db,
                tenant_id=tid,
                incident_id=iid,
                event_id=event_uuid,
                project_id=project_uuid,
            )
        except ValueError as exc:
            _send_consumer_to_dlq(
                redis_client,
                entry_id=entry_id,
                fields=fields,
                reason="consumer_persisted_reference_invalid",
                error_detail=str(exc),
            )
            mark_processed(redis_client, dedup_id)
            return "dlq"

    runner = run_graph
    if runner is None:
        from apps.agents.src.orchestrator.graph import run_incident as _run

        runner = _run
    cp = checkpointer if checkpointer is not None else get_checkpointer()
    run_kwargs: dict[str, Any] = {"checkpointer": cp}
    if fields.get("agent_run_id"):
        run_kwargs["agent_run_id"] = str(fields["agent_run_id"])
    try:
        runner(str(tenant_id), str(incident_id), dict(fields), **run_kwargs)
    except Exception as exc:
        logger.warning("event_consumer: graph run failed for %s: %s", entry_id, exc)
        raise
    mark_processed(redis_client, dedup_id)
    return "ok"


def consume_once(
    redis_client: Any,
    *,
    count: int = 10,
    block_ms: int = 2000,
    run_graph: Optional[Callable[..., Any]] = None,
    checkpointer: Any = None,
    db: Any = None,
) -> int:
    """Read up to ``count`` entries via the consumer group and process them.

    Returns the number of entries acked. Reclaims stale pending entries first
    so a crashed worker never strands an incident.
    """
    _ensure_group(redis_client)
    acked = 0
    acked += _reclaim_pending(
        redis_client, run_graph=run_graph, checkpointer=checkpointer, db=db
    )
    try:
        resp = redis_client.xreadgroup(
            CONSUMER_GROUP,
            CONSUMER_NAME,
            {EVENTS_STREAM: ">"},
            count=count,
            block=block_ms,
        )
    except Exception as exc:
        logger.warning("event_consumer: xreadgroup failed: %s", exc)
        return acked
    for _stream, entries in resp or []:
        for entry_id, fields in entries or []:
            eid = entry_id.decode() if isinstance(entry_id, bytes) else str(entry_id)
            fdict = _fields_to_str(fields)
            try:
                process_entry(
                    eid,
                    fdict,
                    redis_client=redis_client,
                    run_graph=run_graph,
                    checkpointer=checkpointer,
                    db=db,
                )
            except Exception:
                # Transient failure: stays pending for reclaim until bounded.
                attempts = _note_transient_failure(redis_client, eid)
                if attempts >= MAX_DELIVERIES:
                    try:
                        _dlq_after_max_deliveries(redis_client, eid, fdict, attempts)
                    except Exception as exc:
                        logger.warning(
                            "event_consumer: strict DLQ write failed for %s: %s",
                            eid,
                            exc,
                        )
                        continue  # never ack-on-DLQ-failure; retry stays bounded by counter
                    mark_processed(redis_client, fdict.get("event_id", eid))
                    _clear_delivery_counter(redis_client, eid)
                    try:
                        redis_client.xack(EVENTS_STREAM, CONSUMER_GROUP, eid)
                        acked += 1
                    except Exception as exc:
                        logger.warning(
                            "event_consumer: xack failed for %s: %s", eid, exc
                        )
                continue  # never ack-on-failure
            _clear_delivery_counter(redis_client, eid)
            try:
                redis_client.xack(EVENTS_STREAM, CONSUMER_GROUP, eid)
                acked += 1
            except Exception as exc:
                logger.warning("event_consumer: xack failed for %s: %s", eid, exc)
    return acked


def _reclaim_pending(
    redis_client: Any,
    *,
    run_graph: Optional[Callable[..., Any]] = None,
    checkpointer: Any = None,
    db: Any = None,
    min_idle_ms: int = 60_000,
) -> int:
    """Reclaim entries pending beyond ``min_idle_ms`` and process them."""
    acked = 0
    if hasattr(redis_client, "xpending_range"):
        try:
            pending = redis_client.xpending_range(
                EVENTS_STREAM, CONSUMER_GROUP, "-", "+", 20
            )
            for info in pending or []:
                eid = info["message_id"]
                eid = eid.decode() if isinstance(eid, bytes) else str(eid)
                attempts = int(info.get("times_delivered") or 0)
                if attempts < MAX_DELIVERIES:
                    continue
                try:
                    claimed = redis_client.xrange(EVENTS_STREAM, eid, eid)
                    fdict = _fields_to_str(claimed[0][1]) if claimed else {}
                except Exception:
                    continue
                if not fdict:
                    continue
                try:
                    _dlq_after_max_deliveries(redis_client, eid, fdict, attempts)
                except Exception as exc:
                    logger.warning(
                        "event_consumer: strict DLQ write failed for %s: %s", eid, exc
                    )
                    continue
                mark_processed(redis_client, fdict.get("event_id", eid))
                _clear_delivery_counter(redis_client, eid)
                try:
                    redis_client.xack(EVENTS_STREAM, CONSUMER_GROUP, eid)
                    acked += 1
                except Exception:
                    pass
        except Exception as exc:
            logger.debug("event_consumer: poison pending probe failed: %s", exc)
    try:
        if hasattr(redis_client, "xautoclaim"):
            _next, entries = redis_client.xautoclaim(
                EVENTS_STREAM,
                CONSUMER_GROUP,
                CONSUMER_NAME,
                min_idle_ms,
                "0-0",
                count=20,
            )
        elif hasattr(redis_client, "xpending_range"):
            entries = redis_client.xpending_range(
                EVENTS_STREAM, CONSUMER_GROUP, "-", "+", 20
            )
            entries = [(e["message_id"], {}) for e in entries] if entries else []
        else:
            return 0
    except Exception as exc:
        logger.debug("event_consumer: reclaim probe failed: %s", exc)
        return acked
    for entry_id, fields in entries or []:
        eid = entry_id.decode() if isinstance(entry_id, bytes) else str(entry_id)
        fdict = _fields_to_str(fields)
        if not fdict:
            # Fetch the entry body if the pending listing omitted it.
            try:
                claimed = redis_client.xrange(EVENTS_STREAM, eid, eid)
                if claimed:
                    fdict = _fields_to_str(claimed[0][1])
            except Exception:
                continue
        if not fdict:
            continue
        try:
            process_entry(
                eid,
                fdict,
                redis_client=redis_client,
                run_graph=run_graph,
                checkpointer=checkpointer,
                db=db,
            )
        except Exception:
            attempts = _note_transient_failure(redis_client, eid)
            if attempts >= MAX_DELIVERIES:
                try:
                    _dlq_after_max_deliveries(redis_client, eid, fdict, attempts)
                except Exception as exc:
                    logger.warning(
                        "event_consumer: strict DLQ write failed for %s: %s", eid, exc
                    )
                    continue
                mark_processed(redis_client, fdict.get("event_id", eid))
                _clear_delivery_counter(redis_client, eid)
                try:
                    redis_client.xack(EVENTS_STREAM, CONSUMER_GROUP, eid)
                    acked += 1
                except Exception:
                    pass
            continue
        _clear_delivery_counter(redis_client, eid)
        try:
            redis_client.xack(EVENTS_STREAM, CONSUMER_GROUP, eid)
            acked += 1
        except Exception:
            pass
    return acked


def run_forever(
    redis_client: Any,
    *,
    poll_interval_s: float = 1.0,
    run_graph: Optional[Callable[..., Any]] = None,
    db: Any = None,
) -> None:
    """Long-running worker loop (started from API lifespan via the integrator)."""
    cp = get_checkpointer()
    while True:
        consume_once(redis_client, run_graph=run_graph, checkpointer=cp, db=db)
        time.sleep(poll_interval_s)
