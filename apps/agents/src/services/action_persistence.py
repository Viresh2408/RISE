"""Persist the Decision & Plan agent's remediation plan as a ``RemediationAction``.

This is the missing bridge between the agent graph and the API/approval layer.
The graph computes an ``action_plan`` into state, but until a real DB row exists
``GET /incidents/{id}`` has no action for an approver to act on and
``POST /actions/{id}/approve`` 404s (the old read path fabricated a non-UUID
``act-...`` placeholder). Persistence here is what makes the human-approval flow
real.

Design constraints (see ADR-003 / ADR-005):

* **Grounded only.** A row is written only when a genuine plan with an
  ``action_type`` exists. We never invent a plan.
* **Tenant-bound.** The incident must exist in the same tenant; we never bind an
  action to a foreign or non-existent incident.
* **Idempotent.** Re-running the decision node for an unchanged plan reuses the
  existing live row instead of duplicating it. A *changed* plan supersedes the
  stale ``pending_approval`` row so two approvals can never both look current.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from typing import Any, Dict, Optional

from sqlalchemy import select

from db.models import Incident, RemediationAction

logger = logging.getLogger(__name__)

# Live statuses: an identical re-run must not duplicate any of these. Terminal
# (executed/failed/superseded) rows are ignored so a fresh plan can still be made.
_LIVE_STATUSES = ("pending_approval", "auto_approved", "approved", "executing")


def _as_uuid(value: Any) -> Optional[uuid.UUID]:
    if value is None:
        return None
    try:
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def _plan_fingerprint(plan: Any) -> str:
    """Stable hash of a plan for idempotency comparison (not a security anchor)."""
    canonical = json.dumps(plan, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def persist_remediation_action(
    db: Any,
    *,
    tenant_id: Any,
    incident_id: Any,
    decision: Dict[str, Any],
    project_id: Any = None,
) -> Optional[RemediationAction]:
    """Persist ``decision['action_plan']`` as a live ``RemediationAction``.

    Returns the live row (newly created or reused), or ``None`` when there is no
    real plan or the incident does not belong to ``tenant_id``.
    """
    tenant_uuid = _as_uuid(tenant_id)
    incident_uuid = _as_uuid(incident_id)
    if db is None or tenant_uuid is None or incident_uuid is None:
        return None

    plan = (decision or {}).get("action_plan")
    if not isinstance(plan, dict) or not plan.get("action_type"):
        return None

    # Bind to a real incident in this tenant. Doubles as integrity check and as
    # the source of the project scope when the caller did not pass one.
    incident_row = db.execute(
        select(Incident.id, Incident.project_id).where(
            Incident.id == incident_uuid,
            Incident.tenant_id == tenant_uuid,
        )
    ).first()
    if incident_row is None:
        logger.warning(
            "persist_remediation_action: incident %s not found for tenant %s; "
            "refusing to bind an action to it",
            incident_uuid,
            tenant_uuid,
        )
        return None

    project_uuid = _as_uuid(project_id) or _as_uuid(getattr(incident_row, "project_id", None))
    fingerprint = _plan_fingerprint(plan)
    requires_approval = bool((decision or {}).get("requires_approval", True))
    new_status = "pending_approval" if requires_approval else "auto_approved"

    existing = db.execute(
        select(RemediationAction)
        .where(
            RemediationAction.tenant_id == tenant_uuid,
            RemediationAction.incident_id == incident_uuid,
        )
        .order_by(RemediationAction.created_at.desc())
    ).scalars().all()

    for row in existing:
        if row.status in _LIVE_STATUSES and _plan_fingerprint(row.action_plan) == fingerprint:
            # Idempotent: this exact plan is already persisted and live.
            return row

    # A different plan replaces any still-pending one so a human cannot approve
    # a stale plan after the agent has produced a newer one.
    for row in existing:
        if row.status == "pending_approval":
            row.status = "superseded"

    action = RemediationAction(
        tenant_id=tenant_uuid,
        incident_id=incident_uuid,
        project_id=project_uuid,
        action_type=str(plan.get("action_type")),
        action_plan=plan,
        risk_tier=str((decision or {}).get("risk_tier") or "high"),
        status=new_status,
    )
    db.add(action)
    db.flush()
    db.commit()
    return action
