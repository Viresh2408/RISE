"""Tenant-scoped alert detail.

Returns the alert plus the rule that produced it and the owning project name so
the dashboard can render an alert detail page from the alert id alone.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import Alert, AlertRule, Project
from apps.api.src.deps import UserContext, get_db, require_role
from apps.api.src.middleware.envelope import build_response

router = APIRouter(prefix="/alerts", tags=["Alerts"])


def _parse_uuid(value: Any) -> uuid.UUID:
    try:
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "VALIDATION_ERROR",
                "message": f"Invalid UUID: {value}",
                "details": {},
            },
        ) from exc


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, datetime) else value


@router.get("/{alert_id}")
async def get_alert(
    alert_id: str,
    user: UserContext = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    tenant_id = _parse_uuid(user.tenant_id)
    row = db.execute(
        select(Alert, AlertRule, Project)
        .join(AlertRule, AlertRule.id == Alert.rule_id)
        .join(Project, Project.id == Alert.project_id)
        .where(Alert.id == _parse_uuid(alert_id), Alert.tenant_id == tenant_id)
    ).first()
    if row is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            detail={
                "code": "NOT_FOUND",
                "message": f"Alert {alert_id} not found",
                "details": {},
            },
        )

    alert, rule, project = row
    return build_response(
        data={
            "id": str(alert.id),
            "tenant_id": str(alert.tenant_id),
            "project_id": str(alert.project_id),
            "project_name": project.name,
            "rule_id": str(alert.rule_id),
            "state": alert.state,
            "started_at": _iso(alert.started_at),
            "resolved_at": _iso(alert.resolved_at),
            "rule": {
                "id": str(rule.id),
                "metric": rule.metric,
                "comparator": rule.comparator,
                "threshold": rule.threshold,
                "duration_s": rule.duration_s,
                "severity": rule.severity,
                "active": rule.active,
            },
        }
    )
