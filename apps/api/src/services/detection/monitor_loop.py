"""Per-project detection loop (WS-3): AlertRules x live telemetry -> incidents.

Each cycle, per monitored project:
1. Evaluate every active ``AlertRule`` against Prometheus (read-through only).
   Prometheus unreachable -> the rule is SKIPPED honestly (no synthesized
   metrics, no invented incidents).
2. Poll the project's health endpoint when ``health_config`` carries one;
   a >=500 response OR an unreachable endpoint (connect/timeout/DNS/TLS)
   becomes a ``health-poller`` signal with the URL + failure as evidence.
3. Correlate breached signals (correlation_engine) and open ONE incident per
   cluster (dedup: an open incident with the same title for the project wins).
4. Persist a firing ``Alert`` row per breached rule + ``IncidentEvent`` rows.

Runs ALONGSIDE (not replacing) the GitHub code-smell monitor.
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from apps.api.src.services.ingestion.dlq import publish_event

logger = logging.getLogger(__name__)

_MONITOR_ACTOR = "system:detection_loop"


def _publish_detection_event(
    *,
    event_row: Any,
    incident: Any,
    signal: Any,
    tenant_id: Any,
    project_id: Any,
    redis_client: Any = None,
    event_publisher: Optional[Callable[..., Any]] = None,
) -> None:
    """Publish one committed detection event without affecting DB success.

    Detection is run by a background task rather than a request dependency, so
    it may receive an injected Redis client/publisher in tests.  The production
    fallback owns a short-lived client for this publish operation.  The
    incident and event rows are already committed before this helper is
    called; a broker failure therefore cannot roll back or duplicate the DB
    transaction.
    """
    owned_client = False
    client = redis_client
    if event_publisher is None and client is None:
        try:
            import redis

            client = redis.Redis.from_url(
                os.getenv("REDIS_URL", "redis://localhost:6379/0"),
                decode_responses=False,
            )
            owned_client = True
        except Exception as exc:  # noqa: BLE001
            logger.error("detection_loop: unable to create Redis publisher: %s", exc)
            return

    try:
        publisher = event_publisher or publish_event
        publisher(
            client,
            event_id=str(event_row.id),
            incident_id=str(incident.id),
            tenant_id=str(tenant_id),
            project_id=str(project_id),
            source=str(signal.source),
            event_type=str(signal.name),
            resource_id=str(signal.resource_id),
            severity_hint=str(signal.severity),
        )
    except Exception as exc:  # noqa: BLE001
        # The database transaction is authoritative and already committed.
        # Keep detection healthy while making the publish failure visible.
        logger.error(
            "detection_loop: failed to publish event_id=%s for incident %s: %s",
            event_row.id,
            incident.id,
            exc,
        )
    finally:
        if owned_client:
            try:
                client.close()
            except Exception:
                pass


def _evaluate_comparator(value: float, comparator: str, threshold: float) -> bool:
    ops = {">": lambda a, b: a > b, "<": lambda a, b: a < b,
           ">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b,
           "==": lambda a, b: a == b, "!=": lambda a, b: a != b}
    fn = ops.get((comparator or "").strip())
    if fn is None:
        logger.warning("detection_loop: unknown comparator %r — rule skipped", comparator)
        return False
    try:
        return bool(fn(float(value), float(threshold)))
    except (TypeError, ValueError):
        return False


def _latest_series_value(series: dict[str, Any]) -> Optional[float]:
    try:
        return float((series.get("value") or [None, None])[1])
    except (TypeError, ValueError, IndexError):
        return None


def evaluate_project(
    db: Any,
    tenant_id: Any,
    project: Any,
    *,
    prom_client: Any = None,
    http_client: Any = None,
    redis_client: Any = None,
    event_publisher: Optional[Callable[..., Any]] = None,
    window_s: float = 300.0,
) -> list[Any]:
    """Run ONE detection pass for a project; return opened (or deduped) incidents.

    Pure-ish and testable: ``prom_client`` / ``http_client`` are injectable
    httpx-compatible clients. Prometheus-down -> no signals, no incidents.
    """
    import sys as _sys
    from pathlib import Path as _Path
    _root = _Path(__file__).resolve().parents[5]
    for _p in (str(_root), str(_root / "packages" / "rise-core")):
        if _p not in _sys.path:
            _sys.path.insert(0, _p)

    from sqlalchemy import select
    from db.models import Alert, AlertRule, Incident, IncidentEvent, Project
    from apps.agents.src.engines.correlation_engine import Signal, correlate
    from apps.api.src.middleware.audit import write_audit_event
    from apps.api.src.services.telemetry.poller import scrape_prometheus

    if isinstance(project, uuid.UUID):
        project = db.execute(select(Project).where(
            Project.id == project, Project.tenant_id == tenant_id)).scalar_one_or_none()
    if project is None:
        return []

    rules = db.execute(select(AlertRule).where(
        AlertRule.tenant_id == tenant_id, AlertRule.project_id == project.id,
        AlertRule.active.is_(True))).scalars().all()

    signals: list[Signal] = []
    breached_rules: list[Any] = []
    now = datetime.now(timezone.utc).isoformat()

    for rule in rules:
        try:
            data = scrape_prometheus(rule.metric, client=prom_client)
        except Exception as exc:
            # Honest skip: source unavailable -> no signal, never synthesized.
            logger.warning("detection_loop: Prometheus unavailable for rule %s: %s", rule.id, exc)
            continue
        for series in data.get("result", []):
            value = _latest_series_value(series)
            if value is None:
                continue
            if _evaluate_comparator(value, rule.comparator, rule.threshold):
                resource = ((series.get("metric") or {}).get("job")
                            or (series.get("metric") or {}).get("instance")
                            or project.name)
                signals.append(Signal(
                    source="prometheus", name=rule.metric, resource_id=str(resource),
                    severity=rule.severity,
                    timestamp=now,
                    detail=f"{rule.metric} {rule.comparator} {rule.threshold} observed {value}"))
                if rule not in breached_rules:
                    breached_rules.append(rule)
                break  # one signal per breached rule per cycle

    # Optional health-endpoint poll from the project's health_config.
    health_url = (project.health_config or {}).get("url") if isinstance(project.health_config, dict) else None
    if health_url:
        try:
            import httpx as _httpx
            client = http_client or _httpx.Client(timeout=5.0)
            close_client = http_client is None
            try:
                resp = client.get(str(health_url))
                if resp.status_code >= 500:
                    signals.append(Signal(
                        source="health-poller", name="health_endpoint_5xx",
                        resource_id=project.name, severity="SEV2", timestamp=now,
                        detail=f"GET {health_url} -> HTTP {resp.status_code}"))
                elif resp.status_code >= 400:
                    signals.append(Signal(
                        source="health-poller", name="health_endpoint_4xx",
                        resource_id=project.name, severity="SEV3", timestamp=now,
                        detail=f"GET {health_url} -> HTTP {resp.status_code}"))
            finally:
                if close_client:
                    try:
                        client.close()
                    except Exception:
                        pass
        except Exception as exc:
            # The health URL is the user-configured monitored target, so its
            # unreachability (connect error / timeout / DNS / TLS) IS the
            # failure signal — not a telemetry-source outage to skip silently
            # (contrast Prometheus above). Open an incident with evidence,
            # via the same correlate/dedup/audit path as a 5xx response.
            logger.warning("detection_loop: health poll failed for %s: %s", project.id, exc)
            signals.append(Signal(
                source="health-poller", name="health_endpoint_unreachable",
                resource_id=project.name, severity="SEV2", timestamp=now,
                detail=f"GET {health_url} failed: {type(exc).__name__}: {exc}"))

    if not signals:
        return []

    topology = ((project.deploy_config or {}).get("topology")
                if isinstance(project.deploy_config, dict) else None) or {}
    candidates = correlate(signals, topology, window_s=window_s)

    opened: list[Any] = []
    for candidate in candidates:
        existing = db.execute(select(Incident).where(
            Incident.tenant_id == tenant_id,
            Incident.project_id == project.id,
            Incident.title == candidate.title,
            Incident.status.in_(["open", "investigating", "awaiting_approval"]),
        ).order_by(Incident.created_at.desc())).scalars().first()
        if existing is not None:
            opened.append(existing)
            continue
        incident = Incident(
            id=uuid.uuid4(), tenant_id=tenant_id, project_id=project.id,
            title=candidate.title,
            description=candidate.correlation_rationale,
            status="open", severity=candidate.severity)
        db.add(incident)
        db.flush()
        event_rows: list[tuple[Any, Any]] = []
        for sig in candidate.signals:
            event_row = IncidentEvent(
                id=uuid.uuid4(), tenant_id=tenant_id, incident_id=incident.id,
                source=sig.source,
                raw_payload={"name": sig.name, "resource_id": sig.resource_id,
                             "severity": sig.severity, "detail": sig.detail,
                             "timestamp": sig.timestamp})
            db.add(event_row)
            event_rows.append((event_row, sig))
        for rule in breached_rules:
            db.add(Alert(id=uuid.uuid4(), tenant_id=tenant_id, project_id=project.id,
                         rule_id=rule.id, state="firing"))
        db.flush()
        try:
            write_audit_event(
                db, actor=_MONITOR_ACTOR, tenant_id=tenant_id,
                action="incident.created_by_detection",
                after_state={"incident_id": str(incident.id),
                             "project_id": str(project.id),
                             "signals": len(candidate.signals),
                             "confidence": candidate.confidence},
                incident_id=incident.id)
            db.commit()
        except Exception as exc:
            db.rollback()
            logger.error("detection_loop: audit write failed for %s: %s", project.id, exc)
            raise
        for event_row, signal in event_rows:
            _publish_detection_event(
                event_row=event_row,
                incident=incident,
                signal=signal,
                tenant_id=tenant_id,
                project_id=project.id,
                redis_client=redis_client,
                event_publisher=event_publisher,
            )
        logger.info("detection_loop: opened incident %s (%d signals) for project %s",
                    incident.id, len(candidate.signals), project.id)
        opened.append(incident)
    return opened


async def _run_detection_cycle() -> None:
    """One full cycle across all monitoring projects (per-project isolation)."""
    from sqlalchemy import select
    from db.models import Project
    from db.session import SessionLocal

    db = SessionLocal()
    try:
        # T1: drain due post-settle verifications first — resolution of
        # approved remediations is measurement-gated on this loop. Failures
        # are contained per row inside drain_due_verifications and must not
        # break detection itself.
        try:
            from apps.api.src.services.verification_lifecycle import (
                drain_due_verifications,
            )
            drain_outcomes = await drain_due_verifications(db)
            if drain_outcomes:
                logger.info("detection_loop: verification drain: %s", drain_outcomes)
        except Exception as exc:
            logger.exception("detection_loop: verification drain failed, continuing: %s", exc)
        projects = db.execute(select(Project).where(Project.status == "monitoring")).scalars().all()
        for project in projects:
            try:
                # Telemetry heartbeat: persist one HealthSnapshot aggregate per
                # monitored project per cycle (read-through, aggregates only).
                try:
                    from apps.api.src.services.telemetry.poller import query_health
                    query_health(project.id, tenant_id=project.tenant_id, db=db)
                    db.commit()
                except Exception as exc:
                    logger.warning("detection_loop: query_health failed for %s: %s",
                                   project.id, exc)
                    try:
                        db.rollback()
                    except Exception:
                        pass
                evaluate_project(db, project.tenant_id, project)
            except Exception as exc:
                logger.exception("detection_loop: project %s failed, continuing: %s", project.id, exc)
    finally:
        db.close()


async def run_detection_loop(interval_seconds: int = 60) -> None:
    """Long-running background coroutine for the API lifespan."""
    logger.info("[DetectionLoop] Starting (interval=%ds)", interval_seconds)
    await _run_detection_cycle()
    while True:
        try:
            await asyncio.sleep(interval_seconds)
            await _run_detection_cycle()
        except asyncio.CancelledError:
            logger.info("[DetectionLoop] Shutting down cleanly.")
            break
        except Exception as exc:
            logger.exception("[DetectionLoop] Unexpected error, will retry: %s", exc)
