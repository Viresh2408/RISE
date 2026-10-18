"""Verification Router — real DB-backed reads + post-settle re-verification."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import Incident, VerificationResult
from schemas import CheckItemDTO, VerificationDTO
from apps.api.src.deps import require_role, UserContext, get_db
from apps.api.src.middleware.envelope import build_response
from apps.api.src.services.incident_views import _parse_uuid

router = APIRouter(prefix="/incidents/{incident_id}", tags=["Verification"])


def _normalise_check(check: Any) -> CheckItemDTO:
    """Coerce a stored check entry into a CheckItemDTO.

    Stored checks (VerificationResult.checks JSONB) come from the verification
    agent and use varying key names (result/passed/status, value/actual/detail),
    so normalise defensively rather than assume one shape.
    """
    if not isinstance(check, dict):
        return CheckItemDTO(name=str(check), result="unknown", value="")

    name = str(check.get("name") or check.get("check") or "check")

    result = check.get("result")
    if result is None:
        passed = check.get("passed")
        if passed is not None:
            result = "pass" if passed else "fail"
        else:
            result = str(check.get("status", "unknown"))

    value = check.get("value")
    if value is None:
        value = check.get("actual") or check.get("detail") or check.get("message") or ""

    return CheckItemDTO(name=name, result=str(result), value=str(value))


@router.get("/verification")
async def get_verification(
    incident_id: str,
    user: UserContext = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    tenant_id = _parse_uuid(user.tenant_id)
    inc_uuid = _parse_uuid(incident_id)

    incident = db.execute(
        select(Incident).where(Incident.id == inc_uuid, Incident.tenant_id == tenant_id)
    ).scalar_one_or_none()
    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "NOT_FOUND", "message": f"Incident {incident_id} not found", "details": {}},
        )

    verif = db.execute(
        select(VerificationResult).where(
            VerificationResult.tenant_id == tenant_id,
            VerificationResult.incident_id == incident.id,
        ).order_by(VerificationResult.checked_at.desc())
    ).scalars().first()

    if verif is None:
        # No verification has run for this incident yet — report that honestly
        # rather than fabricating a passed result.
        ver = VerificationDTO(status="pending", checks=[]).model_dump()
        return build_response(data=ver)

    checks = verif.checks if isinstance(verif.checks, list) else []
    ver = VerificationDTO(
        status=verif.status,
        checks=[_normalise_check(c) for c in checks],
    ).model_dump()
    return build_response(data=ver)


def _lifecycle_payload(row: VerificationResult) -> dict[str, Any]:
    """Serialize the durable lifecycle cursor for API consumers."""
    return {
        "verification_state": row.lifecycle_state,
        "status": row.status,
        "attempts": row.attempts,
        "commit_sha": row.commit_sha,
        "fix_completed_at": row.fix_completed_at.isoformat() if row.fix_completed_at else None,
        "settle_deadline": row.settle_deadline.isoformat() if row.settle_deadline else None,
        "checked_at": row.checked_at.isoformat() if row.checked_at else None,
    }


@router.post("/verification/reverify")
async def reverify_incident(
    incident_id: str,
    user: UserContext = Depends(require_role("approver")),
    db: Session = Depends(get_db),
):
    """Operator-triggered re-verification of a pending lifecycle row.

    Authorization-bound (approver role + tenant-scoped incident) and settle-window
    faithful: the re-check is refused before the persisted deadline — the drain
    loop or this endpoint may only act once the deadline has passed. The actual
    verification reuses the shared lifecycle engine."""
    from datetime import datetime, timezone

    from apps.api.src.services.verification_lifecycle import (
        pending_state_for_incident,
        recheck_pending_verification,
    )

    tenant_id = _parse_uuid(user.tenant_id)
    inc_uuid = _parse_uuid(incident_id)

    incident = db.execute(
        select(Incident).where(Incident.id == inc_uuid, Incident.tenant_id == tenant_id)
    ).scalar_one_or_none()
    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "NOT_FOUND", "message": f"Incident {incident_id} not found", "details": {}},
        )

    pending = pending_state_for_incident(db, incident)
    if pending is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "NO_PENDING_VERIFICATION",
                "message": "This incident has no pending verification lifecycle row",
                "details": {},
            },
        )

    deadline = pending.settle_deadline
    if deadline is not None and deadline.tzinfo is None:
        from apps.api.src.services.verification_lifecycle import _as_utc as _aware
        deadline = _aware(deadline)
    if deadline is not None and datetime.now(timezone.utc) < deadline:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "SETTLE_WINDOW_NOT_ELAPSED",
                "message": "Cannot re-verify before the settle window elapses; "
                           "wait for the scheduled drain or this deadline",
                "details": {"settle_deadline": deadline.isoformat()},
            },
        )

    result = await recheck_pending_verification(
        db,
        verification_id=pending.id,
        tenant_id=tenant_id,
    )

    refreshed = db.execute(
        select(VerificationResult).where(VerificationResult.id == pending.id,
                                         VerificationResult.tenant_id == tenant_id)
    ).scalar_one_or_none()
    data = {
        "outcome": result.get("outcome"),
        "reason": result.get("reason"),
        "lifecycle": _lifecycle_payload(refreshed) if refreshed is not None else _lifecycle_payload(pending),
    }
    return build_response(data=data)
