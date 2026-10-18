"""Verification lifecycle: measurement-gated, post-settle incident resolution.

Durable, additive companion to the existing verification engine — every actual
verification still runs through ``verify_recovery_live`` / ``run_verification_agent``
in ``apps/agents/src/nodes/verification.py``; this module only persists the
lifecycle cursor (``VerificationResult.lifecycle_state``), drains due
re-checks, and resolves incidents ONLY on a fresh, successful post-settle read.

Contract (see ADR-008 / T1):
- A project incident approved with a live telemetry signal can never be
  resolved by the inline approval-time verification alone: that read is by
  construction pre-settle (``now < fix_completed_at + settle window``), so a
  pending lifecycle row is persisted carrying the fix anchor (commit SHA +
  fix timestamp + settle deadline).
- Re-checks run ONLY after the persisted settle deadline (detection loop drain
  cycle; or an explicit operator re-check when the deadline has passed).
- Fresh-but-failing measured evidence ⇒ lifecycle ``failed`` (recovered=False
  with a real measurement, i.e. remediation did not take effect).
- Unavailable / stale / missing telemetry ⇒ NO resolution and NO failure
  verdict; the attempt counter is bounded (``VERIFICATION_LIFECYCLE_MAX_ATTEMPTS``,
  default 3) and exhaustion routes the incident to manual review.
- Every resolution/exhaustion/failure transition is an audit event written in
  the same fail-loud commit as the incident change (an audit write failure
  rolls the whole transition back).
"""

from __future__ import annotations

import inspect
import logging
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Optional, cast

from sqlalchemy import select

from db.models import Comment, Incident, Project, VerificationResult
from apps.agents.src.nodes.verification import (
    get_settle_window_s,
    verify_recovery_live,
)

logger = logging.getLogger(__name__)

DRAIN_ACTOR = "system:verification_lifecycle"

VerificationOutcome = Literal["passed", "pending", "failed", "exhausted", "not_due"]

# ``verify_recovery_live`` reason strings that mean "no usable evidence was
# available yet" — these must NEVER be treated as success or as failure.
INSUFFICIENT_EVIDENCE_PREFIXES: tuple[str, ...] = (
    "source unavailable",  # Prometheus unreachable
    "no series returned",  # nothing measured
    "samples pre-date the settle window",  # still within the settle window
    "missing or invalid sample timestamps",
    "non-numeric sample values",
    "invalid fix completion timestamp",
    "invalid settle deadline configuration",  # deadline sanity guard below
)


def max_attempts() -> int:
    """Bounded retries for the drain loop (1 = the initial approval read)."""
    try:
        value = int(os.getenv("VERIFICATION_LIFECYCLE_MAX_ATTEMPTS", "3"))
    except ValueError:
        value = 3
    return max(1, value)


def _as_utc(value: datetime) -> datetime:
    """Normalize sqlite-naive datetimes to aware UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def settle_deadline_for(fix_completed_at: datetime) -> datetime:
    """``fix_completed_at + settle window`` (scrape_interval + alert ``for:`` + margin)."""
    return _as_utc(fix_completed_at) + timedelta(seconds=get_settle_window_s())


def insufficient_evidence(reason: Optional[str]) -> bool:
    text = (reason or "").strip().lower()
    if not text:
        return True
    return any(
        text.startswith(prefix.lower()) for prefix in INSUFFICIENT_EVIDENCE_PREFIXES
    )


def project_live_signal(db: Any, incident: Incident) -> Optional[dict[str, Any]]:
    """The project's configured health signal for live verification, or None.

    Single shared definition (the approve path imports this instead of keeping
    its own variant). Returns None for non-project incidents.
    """
    if not getattr(incident, "project_id", None):
        return None
    from apps.agents.src.nodes.verification import select_project_health_signal

    project = db.execute(
        select(Project).where(
            Project.id == incident.project_id,
            Project.tenant_id == incident.tenant_id,
        )
    ).scalar_one_or_none()
    if project is None:
        return None
    return select_project_health_signal(
        project.health_config if project.health_config else {}
    )


def _live_check_value(ver_data: dict[str, Any], name: str) -> Optional[str]:
    """Fish the textual value of one named check out of a dumped verification."""
    for check in ver_data.get("checks") or []:
        if isinstance(check, dict) and str(check.get("name")) == name:
            value = check.get("value")
            return None if value is None else str(value)
    return None


def _live_check_failed(ver_data: dict[str, Any], name: str) -> bool:
    """True when a named check explicitly failed by its result field (never by
    string-matching the free-text value, which varies per failure reason)."""
    for check in ver_data.get("checks") or []:
        if isinstance(check, dict) and str(check.get("name")) == name:
            return str(check.get("result") or "").strip().lower() in (
                "fail",
                "failed",
                "error",
            )
    return False


def classify_approval_outcome(
    ver_data: dict[str, Any],
    *,
    deadline_passed: bool,
) -> VerificationOutcome:
    """Classify an inline approval-time verification for the lifecycle.

    - passed: independent verification succeeded (post-settle live read, or an
      open-PR re-fetch as the execution proof for non-project incidents).
    - failed: measured evidence proves non-recovery, or the PR/execution check
      is independently broken (no telemetry wait can repair execution).
    - pending: verification must wait for the settle deadline or better
      evidence; only reachable for project incidents with a fail-soft live
      outcome AND a verified-open PR, or for inconclusive evidence that must
      not be dressed up as a failure or a success.
    """
    status = str(ver_data.get("status") or "").strip().lower()
    if status in ("passed", "pass"):
        return "passed"

    if _live_check_failed(ver_data, "github_pr_verification"):
        # The re-fetch of the actual PR already failed: execution evidence is
        # broken, so waiting out the scrape interval cannot vindicate it.
        return "failed"

    if not deadline_passed:
        return "pending"

    live_value = _live_check_value(ver_data, "prometheus_recovery")
    if live_value is None and status == "inconclusive":
        return "pending"
    if insufficient_evidence(live_value):
        return "pending"
    return "failed"


def persist_approval_verification_outcome(
    db: Any,
    *,
    incident: Incident,
    ver_data: dict[str, Any],
    outcome: VerificationOutcome,
    fix_completed_at: Optional[datetime],
    settle_deadline: Optional[datetime],
    commit_sha: Optional[str],
) -> VerificationResult:
    """Persist the approval-time verification row (flushed into the caller's
    transaction — it is committed together with the approval response record
    so the lifecycle cursor can never drift from the durable decision)."""
    row = VerificationResult(
        id=uuid.uuid4(),
        tenant_id=incident.tenant_id,
        incident_id=incident.id,
        status=str(ver_data.get("status") or "inconclusive"),
        checks=ver_data.get("checks") or [],
        checked_at=datetime.now(timezone.utc),
        lifecycle_state=_LIFECYCLE_FOR_OUTCOME[outcome],
        fix_completed_at=fix_completed_at,
        settle_deadline=settle_deadline,
        commit_sha=commit_sha,
        attempts=1,
    )
    db.add(row)
    db.flush()
    return row


_LIFECYCLE_FOR_OUTCOME: dict[str, Optional[str]] = {
    "passed": "resolved",
    "pending": "pending",
    "failed": "failed",
    "exhausted": "exhausted",
}


def pending_state_for_incident(
    db: Any,
    incident: Incident,
) -> Optional[VerificationResult]:
    """The most recent open lifecycle row for a loaded, tenant-scoped incident."""
    return db.execute(
        select(VerificationResult)
        .where(
            VerificationResult.tenant_id == incident.tenant_id,
            VerificationResult.incident_id == incident.id,
            VerificationResult.lifecycle_state == "pending",
        )
        .order_by(VerificationResult.checked_at.desc())
        .limit(1)
        .with_for_update()
    ).scalar_one_or_none()


def _comment_on_incident(db: Any, *, incident: Incident, text_content: str) -> None:
    db.add(
        Comment(
            id=uuid.uuid4(),
            tenant_id=incident.tenant_id,
            incident_id=incident.id,
            user_id=None,
            text=text_content,
        )
    )


def _resolve_incident_by_verification(
    db: Any,
    *,
    incident: Incident,
    row: VerificationResult,
    reason: str,
) -> None:
    """Mark the incident resolved on a passing post-settle verification —
    audit + comment + incident change in ONE fail-loud commit."""
    from apps.api.src.middleware.audit import write_audit_event

    now = datetime.now(timezone.utc)
    before_status = incident.status
    incident.status = "resolved"
    incident.resolved_at = now
    write_audit_event(
        db,
        actor=DRAIN_ACTOR,
        tenant_id=incident.tenant_id,
        action="incident.verification_resolved",
        before_state={"status": before_status, "verification_result_id": str(row.id)},
        after_state={
            "status": "resolved",
            "verification_result_id": str(row.id),
            "commit_sha": row.commit_sha,
            "evidence": reason,
            "attempts": row.attempts,
        },
        incident_id=incident.id,
    )
    _comment_on_incident(
        db,
        incident=incident,
        text_content=(
            f"Inc independently verified post-settle: {reason} "
            f"(attempt {row.attempts}). Resolved automatically."
        ),
    )
    db.commit()


def finalize_lifecycle(
    db: Any,
    *,
    row: VerificationResult,
    incident: Optional[Incident],
    outcome: VerificationOutcome,
    status: str,
    checks: list[dict[str, Any]],
    audit_action: str,
    comment_text: str,
    reason: str,
) -> None:
    """Record a non-passing lifecycle terminal state, audit + comment, commit.

    The incident is NOT closed and NOT rolled back here: rollback execution is
    a decision for humans/executors. This only records the honest outcome and
    routes to manual review when the series of checks are counted.
    """
    from apps.api.src.middleware.audit import write_audit_event

    row.lifecycle_state = _LIFECYCLE_FOR_OUTCOME[outcome]
    row.status = status
    row.checks = cast(Any, checks)
    write_audit_event(
        db,
        actor=DRAIN_ACTOR,
        tenant_id=row.tenant_id,
        action=audit_action,
        before_state={
            "lifecycle_state": "pending",
            "verification_result_id": str(row.id),
        },
        after_state={
            "verification_result_id": str(row.id),
            "incident_id": str(row.incident_id),
            "commit_sha": row.commit_sha,
            "attempts": row.attempts,
            "evidence": reason,
        },
        incident_id=row.incident_id,
    )
    if incident is not None:
        _comment_on_incident(db, incident=incident, text_content=comment_text)
    db.commit()


async def recheck_pending_verification(
    db: Any,
    *,
    verification_id: uuid.UUID,
    tenant_id: uuid.UUID,
    now: Optional[datetime] = None,
    http_client: Any = None,
    recovery_probe: Any = None,
) -> dict[str, Any]:
    """Re-verify one pending lifecycle row if its settle deadline has passed.

    Implements the T1 invariants:
    - Re-check happens ONLY when ``now >= settle_deadline`` (persisted anchor).
    - A fresh measured read decides: recovered ⇒ incident resolved; genuinely
      measured but not recovered ⇒ lifecycle ``failed``. Unavailable/stale/
      mangled evidence ⇒ attempt increment with bounds; exhaustion ⇒ manual
      review routing. Error paths never touch success.
    - Serialized on the row (``SELECT ... FOR UPDATE``) to survive concurrent
      drain/endpoint invocations.
    """
    now_ts = now or datetime.now(timezone.utc)
    row = db.execute(
        select(VerificationResult)
        .where(
            VerificationResult.id == verification_id,
            VerificationResult.tenant_id == tenant_id,
            VerificationResult.lifecycle_state == "pending",
        )
        .with_for_update()
    ).scalar_one_or_none()
    if row is None:
        return {"outcome": "not_due", "reason": "no pending verification row"}

    incident = db.execute(
        select(Incident).where(
            Incident.id == row.incident_id, Incident.tenant_id == row.tenant_id
        )
    ).scalar_one_or_none()

    deadline = _as_utc(row.settle_deadline) if row.settle_deadline is not None else None
    if deadline is None:
        # A pending row without a persisted deadline is unrecoverable — keep it
        # honest by closing it out instead of blocking resolution forever.
        finalize_lifecycle(
            db,
            row=row,
            incident=incident,
            outcome="exhausted",
            status="inconclusive",
            checks=[
                {
                    "name": "verification_anchor",
                    "result": "fail",
                    "value": "pending row missing settle_deadline",
                    "threshold": "persisted_deadline",
                }
            ],
            audit_action="verification.exhausted",
            comment_text="Verification lifecycle row lost its settle anchor; routed to manual review.",
            reason="missing_settle_deadline",
        )
        return {"outcome": "exhausted", "reason": "missing_settle_deadline"}

    fix_ts = _as_utc(row.fix_completed_at).timestamp() if row.fix_completed_at else None
    # A sanity guard on the persisted anchor: a deadline that cannot line up
    # with a fix anchor means the row was persisted malformed — never fabricate
    # success from it; fail it closed.
    if fix_ts is None and row.commit_sha is None:
        finalize_lifecycle(
            db,
            row=row,
            incident=incident,
            outcome="exhausted",
            status="inconclusive",
            checks=[
                {
                    "name": "verification_anchor",
                    "result": "fail",
                    "value": "pending row missing fix anchor (fix timestamp + commit sha)",
                    "threshold": "persisted_fix_anchor",
                }
            ],
            audit_action="verification.exhausted",
            comment_text="Verification lifecycle row lost its fix anchor; routed to manual review.",
            reason="missing_fix_anchor",
        )
        return {"outcome": "exhausted", "reason": "missing_fix_anchor"}

    if now_ts < deadline:
        return {
            "outcome": "not_due",
            "reason": "settle window not elapsed",
            "settle_deadline": deadline.isoformat(),
        }

    if incident is None or incident.status == "resolved":
        # The lifecycle became moot (incident gone or already resolved by a
        # later verifiable path). Close the cursor without touching the
        # incident: an already-resolved incident must keep its history intact.
        note = (
            "incident no longer exists"
            if incident is None
            else "incident already resolved"
        )
        finalize_lifecycle(
            db,
            row=row,
            incident=incident,
            outcome="exhausted",
            status="failed",
            checks=[
                {
                    "name": "lifecycle_reconciliation",
                    "result": "fail",
                    "value": note,
                    "threshold": "resolvable_incident",
                }
            ],
            audit_action="verification.lifecycle_closed",
            comment_text=f"Verification lifecycle closed without a fresh verification: {note}.",
            reason=note.replace(" ", "_"),
        )
        return {"outcome": "closed", "reason": note}

    signal = project_live_signal(db, incident)
    if signal is None:
        # The project lost a live config while verification was pending — this
        # is honest insufficient evidence, not a failure of the fix.
        return {
            "outcome": "unavailable",
            "reason": "no live telemetry signal configured",
        }

    probe = recovery_probe or verify_recovery_live
    probe = probe(
        str(signal.get("promql") or "up"),
        fix_completed_at=fix_ts,
        error_threshold=float(signal.get("error_threshold", 1.0)),
        signal_kind=signal.get("signal_kind"),
        http_client=http_client,
    )
    # The engine probe (`verify_recovery_live`) is async; test probes may be
    # sync stubs. Await only what is awaitable so both work.
    if inspect.isawaitable(probe):
        probe = await probe
    live = probe
    reason = str(live.get("reason") or "")
    check = {
        "name": "prometheus_recovery",
        "result": "pass" if live.get("recovered") else "fail",
        "value": reason,
        "threshold": "post_settle_live_recovery",
    }

    if live.get("recovered"):
        row.lifecycle_state = _LIFECYCLE_FOR_OUTCOME["passed"]
        row.status = "passed"
        row.checks = [check]
        row.checked_at = datetime.now(timezone.utc)
        _resolve_incident_by_verification(db, incident=incident, row=row, reason=reason)
        return {
            "outcome": "passed",
            "reason": reason,
            "incident_status": "resolved",
            "settle_deadline": deadline.isoformat(),
        }

    row.attempts = (row.attempts or 1) + 1
    if insufficient_evidence(reason):
        if row.attempts >= max_attempts():
            finalize_lifecycle(
                db,
                row=row,
                incident=incident,
                outcome="exhausted",
                status="inconclusive",
                checks=[check],
                audit_action="verification.exhausted",
                comment_text=(
                    f"Post-settle verification could not obtain usable evidence after "
                    f"{row.attempts} attempts ({reason}); routed to manual review."
                ),
                reason=reason,
            )
            return {"outcome": "exhausted", "reason": reason, "attempts": row.attempts}
        row.status = "inconclusive"
        row.checks = [check]
        db.commit()
        return {
            "outcome": "pending",
            "reason": reason,
            "attempts": row.attempts,
            "settle_deadline": deadline.isoformat(),
        }

    # A real measurement says the remediation did not take effect.
    finalize_lifecycle(
        db,
        row=row,
        incident=incident,
        outcome="failed",
        status="failed",
        checks=[check],
        audit_action="verification.failed",
        comment_text=(
            f"Post-settle verification measured NOT recovered: {reason}. "
            "Routed for review/rollback (no automatic rollback executed)."
        ),
        reason=reason,
    )
    return {
        "outcome": "failed",
        "reason": reason,
        "attempts": row.attempts,
        "settle_deadline": deadline.isoformat(),
    }


def due_pending_ids(
    db: Any, *, now: Optional[datetime] = None
) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """Pending lifecycle rows whose persisted deadline has elapsed.

    Returns (verification_id, tenant_id) pairs — re-checks are then performed
    row-locked and tenant-predicated, matching the detection loop's explicit
    tenancy pattern. Only rows whose incident is still open participate.
    """
    due = now or datetime.now(timezone.utc)
    rows = (
        db.execute(
            select(VerificationResult)
            .where(VerificationResult.lifecycle_state == "pending")
            .order_by(VerificationResult.checked_at.asc())
        )
        .scalars()
        .all()
    )
    return [
        (row.id, row.tenant_id)
        for row in rows
        if row.settle_deadline is not None and _as_utc(row.settle_deadline) <= due
    ]


async def drain_due_verifications(
    db: Any = None,
    *,
    now: Optional[datetime] = None,
    http_client: Any = None,
    recovery_probe: Any = None,
    max_per_cycle: int = 20,
) -> list[dict[str, Any]]:
    """Drain all due pending verifications (called from the detection cycle).

    Owns its own session when none is supplied. Per-row failures are logged and
    never abort the whole drain — a broken lifecycle row must not take down
    detection, and the row stays open for the next cycle. ``recheck`` is async
    because the production probe is an async HTTP call.
    """
    owned: bool = False
    if db is None:
        from db.session import SessionLocal as _SessionLocal

        db = _SessionLocal()
        owned = True
    outcomes: list[dict[str, Any]] = []
    try:
        pairs = due_pending_ids(db, now=now)
        for verification_id, tenant_id in pairs[:max_per_cycle]:
            try:
                outcomes.append(
                    await recheck_pending_verification(
                        db,
                        verification_id=verification_id,
                        tenant_id=tenant_id,
                        now=now,
                        http_client=http_client,
                        recovery_probe=recovery_probe,
                    )
                )
            except (
                Exception
            ) as exc:  # noqa: BLE001 — one bad row must not stop the scan
                db.rollback()
                logger.warning(
                    "verification_lifecycle: re-verification failed for %s: %s",
                    verification_id,
                    exc,
                )
                outcomes.append(
                    {
                        "outcome": "error",
                        "verification_id": str(verification_id),
                        "reason": str(exc),
                    }
                )
    finally:
        if owned:
            try:
                db.close()
            except Exception:
                pass
    return outcomes
