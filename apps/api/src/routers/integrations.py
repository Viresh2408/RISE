"""Integrations Router — DB-backed, tenant-scoped integration connections.

Persists per-tenant connection state in ``IntegrationConfig`` (PostgreSQL with
RLS, SQLite fallback in unit tests) and records an immutable hash-chained
audit event for every connect/disconnect mutation.
"""

from __future__ import annotations

import os
import secrets
import uuid
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import urlencode

from fastapi import APIRouter, Body, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import IntegrationConfig
from db.runtime import allows_local_fallbacks
from schemas import IntegrationConnectResponse, IntegrationDTO
from apps.api.src.deps import UserContext, get_db, require_role
from apps.api.src.middleware.audit import write_audit_event
from apps.api.src.middleware.envelope import build_response
from apps.api.src.services.incident_views import _parse_uuid

router = APIRouter(prefix="/integrations", tags=["Integrations"])

# ---------------------------------------------------------------------------
# Catalog
# ---------------------------------------------------------------------------

CATALOG: dict[str, dict[str, Any]] = {
    "github": {
        "name": "GitHub Repository & App",
        "description": "Pull request creation, automated code diff analysis, and commit context ingestion.",
        "icon": "github",
        "scopes": ["repo", "workflow", "read:org"],
    },
    "slack": {
        "name": "Slack Workspace ChatOps",
        "description": "Real-time alert notifications, interactive approval cards, and operator slash commands.",
        "icon": "slack",
        "scopes": ["chat:write", "channels:read", "app_mentions:read"],
    },
    "cloudwatch": {
        "name": "AWS CloudWatch Metrics & Logs",
        "description": "Inbound alarm webhooks, CloudWatch logs correlation, and EC2/Lambda execution telemetry.",
        "icon": "cloudwatch",
        "scopes": ["logs:DescribeLogGroups", "cloudwatch:GetMetricData"],
    },
    "alertmanager": {
        "name": "Prometheus Alertmanager",
        "description": "Prometheus metric stream alerts, firing rule webhook receiver, and target health state.",
        "icon": "alertmanager",
        "scopes": ["webhook:receiver"],
    },
}

_RAW_SECRET_PREFIXES = ("ghp_", "gho_", "ghu_", "ghs_", "github_pat_", "xoxb-", "xoxp-", "xapp-", "AKIA")


class ConnectIntegrationRequest(BaseModel):
    credential_ref: Optional[str] = None


def _validate_identifier_ref(raw_ref: Optional[str]) -> Optional[str]:
    if raw_ref is None:
        return None
    cleaned = raw_ref.strip()
    if not cleaned:
        return None
    if cleaned.startswith(_RAW_SECRET_PREFIXES):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "VALIDATION_ERROR",
                "message": "Raw secret tokens are not accepted; pass an organization/account identifier reference instead.",
                "details": {},
            },
        )
    return cleaned


def _has_env_credentials(type_: str) -> bool:
    if type_ == "github":
        # Only GITHUB_TOKEN is actually consumed by repo_scanner, github_service,
        # and verification. Do not report connected for GITHUB_APP_ID alone until
        # installation-token minting is implemented.
        return bool((os.getenv("GITHUB_TOKEN") or "").strip())
    if type_ == "slack":
        return bool((os.getenv("SLACK_BOT_TOKEN") or os.getenv("SLACK_SIGNING_SECRET") or "").strip())
    if type_ == "cloudwatch":
        return bool((os.getenv("AWS_ACCESS_KEY_ID") or os.getenv("RISE_AWS_LIVE") or "").strip())
    if type_ == "alertmanager":
        return bool((os.getenv("ALERTMANAGER_WEBHOOK_SECRET") or os.getenv("ALERTMANAGER_URL") or "").strip())
    return False


def _default_identifier(type_: str) -> str:
    if type_ == "github":
        return (os.getenv("GITHUB_OWNER") or "default").strip() or "default"
    return "default"


def _oauth_redirect_url(type_: str, tenant_id: uuid.UUID) -> Optional[str]:
    state_token = f"{tenant_id}:{secrets.token_urlsafe(16)}"
    if type_ == "github":
        client_id = (os.getenv("GITHUB_OAUTH_CLIENT_ID") or "").strip()
        if not client_id:
            return None
        params = {
            "client_id": client_id,
            "scope": "repo read:org",
            "state": state_token,
        }
        redirect_uri = (os.getenv("GITHUB_OAUTH_REDIRECT_URI") or "").strip()
        if redirect_uri:
            params["redirect_uri"] = redirect_uri
        return f"https://github.com/login/oauth/authorize?{urlencode(params)}"
    if type_ == "slack":
        client_id = (os.getenv("SLACK_OAUTH_CLIENT_ID") or "").strip()
        if not client_id:
            return None
        params = {
            "client_id": client_id,
            "scope": "chat:write,channels:read,app_mentions:read",
            "state": state_token,
        }
        redirect_uri = (os.getenv("SLACK_OAUTH_REDIRECT_URI") or "").strip()
        if redirect_uri:
            params["redirect_uri"] = redirect_uri
        return f"https://slack.com/oauth/v2/authorize?{urlencode(params)}"
    return None


def _build_dto(type_: str, row: Optional[IntegrationConfig]) -> dict[str, Any]:
    meta = CATALOG.get(type_, {})
    default_scopes = list(meta.get("scopes", []))

    if row is None:
        return IntegrationDTO(
            type=type_,
            name=meta.get("name", type_),
            description=meta.get("description", ""),
            status="disconnected",
            scopes=default_scopes,
            connected_at=None,
            icon=meta.get("icon"),
        ).model_dump()

    raw_scopes = row.scopes if isinstance(row.scopes, dict) else {}
    stored_scopes = raw_scopes.get("scopes")
    scopes = stored_scopes if isinstance(stored_scopes, list) else default_scopes
    connected_at = raw_scopes.get("connected_at") if row.status == "connected" else None

    return IntegrationDTO(
        type=type_,
        name=meta.get("name", type_),
        description=meta.get("description", ""),
        status=row.status,
        scopes=scopes,
        connected_at=connected_at,
        icon=meta.get("icon"),
    ).model_dump()


def _load_tenant_rows(db: Session, tenant_id: uuid.UUID) -> dict[str, IntegrationConfig]:
    rows = db.execute(
        select(IntegrationConfig).where(IntegrationConfig.tenant_id == tenant_id)
    ).scalars().all()
    by_type: dict[str, IntegrationConfig] = {}
    for r in rows:
        existing = by_type.get(r.type)
        if existing is None or (existing.status != "connected" and r.status == "connected"):
            by_type[r.type] = r
    return by_type


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@router.get("")
async def list_integrations(
    user: UserContext = Depends(require_role("admin")),
    db: Session = Depends(get_db),
):
    """Return all integration cards with current tenant-scoped connection status."""
    tenant_id = _parse_uuid(user.tenant_id)
    by_type = _load_tenant_rows(db, tenant_id)
    integrations = [_build_dto(t, by_type.get(t)) for t in CATALOG]
    return build_response(data=integrations)


@router.post("/{type}/connect")
async def connect_integration(
    type: str,
    req: Optional[ConnectIntegrationRequest] = Body(default=None),
    user: UserContext = Depends(require_role("admin")),
    db: Session = Depends(get_db),
):
    """Connect an integration for the authenticated tenant.

    - OAuth providers (github, slack) return a ``redirect_url`` when an OAuth
      client ID is configured and no explicit ``credential_ref`` was provided.
    - Webhook/env-configured providers persist ``IntegrationConfig`` directly in
      PostgreSQL with an immutable audit event.
    - In deployed environments without OAuth or credentials, fails honestly with
      ``success=False`` rather than fabricating a demo connection.
    """
    if type not in CATALOG:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "NOT_FOUND", "message": f"Unknown integration type: {type}", "details": {}},
        )

    tenant_id = _parse_uuid(user.tenant_id)
    actor = f"user:{user.user_id}"
    explicit_ref = _validate_identifier_ref(req.credential_ref if req else None)

    if explicit_ref is None:
        oauth_url = _oauth_redirect_url(type, tenant_id)
        if oauth_url is not None:
            res = IntegrationConnectResponse(
                redirect_url=oauth_url,
                success=True,
                message=f"Redirecting to {CATALOG[type]['name']} authorization.",
            ).model_dump()
            return build_response(data=res)

    if not allows_local_fallbacks() and explicit_ref is None and not _has_env_credentials(type):
        res = IntegrationConnectResponse(
            redirect_url=None,
            success=False,
            message=(
                f"{CATALOG[type]['name']} cannot be connected yet: configure OAuth client "
                "credentials or supply a provider identifier."
            ),
        ).model_dump()
        return build_response(data=res)

    now = datetime.now(timezone.utc).isoformat()
    row = db.execute(
        select(IntegrationConfig).where(
            IntegrationConfig.tenant_id == tenant_id,
            IntegrationConfig.type == type,
        )
    ).scalars().first()

    before_state = (
        {"status": row.status, "credential_ref": row.credential_ref}
        if row is not None
        else None
    )

    if row is None:
        row = IntegrationConfig(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            type=type,
            status="connected",
            credential_ref=explicit_ref or _default_identifier(type),
            scopes={"scopes": list(CATALOG[type]["scopes"]), "connected_at": now},
        )
        db.add(row)
    else:
        row.status = "connected"
        if explicit_ref is not None:
            row.credential_ref = explicit_ref
        row.scopes = {"scopes": list(CATALOG[type]["scopes"]), "connected_at": now}

    db.flush()
    write_audit_event(
        db,
        actor=actor,
        tenant_id=tenant_id,
        action="integration.connected",
        before_state=before_state,
        after_state={
            "type": type,
            "status": row.status,
            "credential_ref": row.credential_ref,
        },
    )
    db.commit()

    if type in ("github", "slack"):
        msg = (
            f"{CATALOG[type]['name']} connected"
            + (" via local/env credentials." if allows_local_fallbacks() else ".")
        )
    else:
        msg = (
            f"{CATALOG[type]['name']} connected. Configure your webhook endpoint "
            "to forward alerts."
        )

    res = IntegrationConnectResponse(
        redirect_url=None,
        success=True,
        message=msg,
    ).model_dump()
    return build_response(data=res)


@router.delete("/{type}")
async def disconnect_integration(
    type: str,
    user: UserContext = Depends(require_role("admin")),
    db: Session = Depends(get_db),
):
    """Disconnect an integration for the authenticated tenant."""
    if type not in CATALOG:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "NOT_FOUND", "message": f"Unknown integration type: {type}", "details": {}},
        )

    tenant_id = _parse_uuid(user.tenant_id)
    actor = f"user:{user.user_id}"

    rows = db.execute(
        select(IntegrationConfig).where(
            IntegrationConfig.tenant_id == tenant_id,
            IntegrationConfig.type == type,
        )
    ).scalars().all()

    before_status = rows[0].status if rows else "disconnected"
    for row in rows:
        row.status = "disconnected"
        existing_scopes = row.scopes if isinstance(row.scopes, dict) else {}
        scopes_list = (
            existing_scopes.get("scopes")
            if isinstance(existing_scopes.get("scopes"), list)
            else list(CATALOG[type]["scopes"])
        )
        row.scopes = {"scopes": scopes_list, "connected_at": None}

    write_audit_event(
        db,
        actor=actor,
        tenant_id=tenant_id,
        action="integration.disconnected",
        before_state={"type": type, "status": before_status},
        after_state={"type": type, "status": "disconnected"},
    )
    db.commit()

    return build_response(data={"disconnected": True, "type": type})
