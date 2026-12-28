"""Tenant resolution from IntegrationConfig for unauthenticated webhook requests.

Webhooks authenticate via HMAC/signature — there is no JWT and therefore no
``user.tenant_id`` claim.  Instead, each source's payload carries a
source-specific identifier that we match against ``integration_configs`` to
resolve a tenant.

If no match is found, the request is **rejected with 400 and audit-logged**.
There is no fallback tenant — unknown source ≠ default tenant.

Identifier extraction
---------------------
| Source       | Identifier                                | Stored in                          |
|--------------|-------------------------------------------|------------------------------------|
| github       | ``repository.owner.login`` (org/user)     | IntegrationConfig.credential_ref   |
| cloudwatch   | AWS account-id from SNS ``TopicArn[4]``   | IntegrationConfig.credential_ref   |
| slack        | ``team_id`` (top-level)                   | IntegrationConfig.credential_ref   |
| alertmanager | ``groupLabels.cluster`` label             | IntegrationConfig.credential_ref   |
"""

from __future__ import annotations

import logging
import re
import uuid
from typing import Any, Dict, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import IntegrationConfig

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Source-specific identifier extractors
# ---------------------------------------------------------------------------


def _extract_github_identifier(payload: Dict[str, Any]) -> Optional[str]:
    """Return the GitHub org/owner login (``repository.owner.login``)."""
    repo = payload.get("repository") or {}
    owner = repo.get("owner") or {}
    login = owner.get("login") or owner.get("name")
    if login:
        return str(login)
    # GitHub App installation events carry the account under ``installation``
    installation = payload.get("installation") or {}
    account = installation.get("account") or {}
    return account.get("login")


def _extract_cloudwatch_identifier(payload: Dict[str, Any]) -> Optional[str]:
    """Return the AWS account-id from SNS ``TopicArn`` (colon-index 4).

    SNS TopicArn format: ``arn:aws:sns:{region}:{account-id}:{topic-name}``

    This is the single, deterministic identifier — we do NOT fall back to any
    other field.  A payload without a valid TopicArn is rejected.
    """
    topic_arn = payload.get("TopicArn", "")
    if not topic_arn:
        return None
    parts = topic_arn.split(":")
    # arn:aws:sns:{region}:{account-id}:{topic-name} → index 4 is account-id
    if len(parts) >= 5 and parts[4]:
        return parts[4]
    return None


def _extract_slack_identifier(payload: Dict[str, Any]) -> Optional[str]:
    """Return the Slack workspace ``team_id`` (top-level field)."""
    team_id = payload.get("team_id")
    return str(team_id) if team_id else None


def _extract_alertmanager_identifier(payload: Dict[str, Any]) -> Optional[str]:
    """Return the Alertmanager cluster identifier from ``groupLabels.cluster``.

    If no ``cluster`` label is present, falls back to the ``externalURL`` host
    (the Alertmanager instance URL), or ``groupKey`` / ``default-alertmanager``.
    """
    group_labels: Dict[str, Any] = payload.get("groupLabels") or {}
    cluster = group_labels.get("cluster")
    if cluster:
        return str(cluster)
    external_url = payload.get("externalURL", "")
    if external_url:
        m = re.match(r"https?://([^/:]+)", external_url)
        if m:
            return m.group(1)
    group_key = payload.get("groupKey")
    if group_key:
        return str(group_key)
    return "default-alertmanager"


_EXTRACTORS = {
    "github": _extract_github_identifier,
    "cloudwatch": _extract_cloudwatch_identifier,
    "slack": _extract_slack_identifier,
    "alertmanager": _extract_alertmanager_identifier,
}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def extract_source_identifier(source: str, payload: Dict[str, Any]) -> Optional[str]:
    """Extract the source-specific identifier from a webhook payload.

    Returns ``None`` if the source is unknown or the identifier cannot be
    determined from the payload.
    """
    extractor = _EXTRACTORS.get(source)
    if extractor is None:
        logger.warning("No identifier extractor registered for source=%s", source)
        return None
    return extractor(payload)


def resolve_tenant_from_integration(
    db: Session,
    source: str,
    identifier: str,
) -> Optional[uuid.UUID]:
    """Look up the tenant_id for a webhook source + identifier pair.
    Matches ``IntegrationConfig`` rows by ``type=source`` and
    ``credential_ref=identifier``.  The ``credential_ref`` column stores the
    per-tenant integration identifier (org name, AWS account ID, Slack team ID,
    Alertmanager host) set when the operator connects the integration.

    Returns
    -------
    uuid.UUID
        The tenant_id of the matching row.
    None
        No match — the caller must reject the request and audit-log the attempt.
    """
    stmt = (
        select(IntegrationConfig)
        .where(
            IntegrationConfig.type == source,
            IntegrationConfig.credential_ref == identifier,
        )
        .limit(1)
    )
    config = db.execute(stmt).scalar_one_or_none()
    if config is None:
        logger.warning(
            "No IntegrationConfig found for source=%s identifier=%r — rejecting",
            source,
            identifier,
        )
        return None
    return config.tenant_id


def resolve_project_for_webhook(
    db: Session,
    tenant_id: uuid.UUID,
    source: str,
    payload: Dict[str, Any],
) -> Optional[uuid.UUID]:
    """Resolve the project for an inbound webhook payload.

    Resolution order:
    1. Explicit payload hints (``project_id`` / ``projectId`` UUID, or
       ``labels``/``groupLabels`` project name).
    2. GitHub: match ``Project.repo_url`` against the payload's owner/repo.
    3. Fallback: the tenant's single project (any status) when exactly one
       exists — the common single-project tenant. Multiple projects with no
       explicit hint is ambiguous and returns None.

    Returns None when unresolvable. Callers with at least one tenant project
    must treat None as ``project_unresolved`` (DLQ, no incident). Tenants with
    zero projects are pre-project legacy callers; the caller may preserve the
    legacy project-less row so old tests/tenants keep working until onboarding.
    """
    from db.models import Project

    for key in ("project_id", "projectId", "project"):
        raw = payload.get(key)
        if isinstance(raw, str) and raw.strip():
            try:
                pid = uuid.UUID(raw.strip())
            except (ValueError, TypeError, AttributeError):
                # A project NAME hint — match by tenant + name.
                name = raw.strip()
                row = db.execute(
                    select(Project).where(
                        Project.tenant_id == tenant_id,
                        Project.name == name,
                    ).limit(1)
                ).scalar_one_or_none()
                return row.id if row is not None else None
            row = db.execute(
                select(Project).where(
                    Project.id == pid, Project.tenant_id == tenant_id
                )
            ).scalar_one_or_none()
            if row is not None:
                return row.id
            return None

    # Labels hint (Alertmanager/Prometheus style).
    for container_key in ("labels", "groupLabels"):
        container = payload.get(container_key) or {}
        if isinstance(container, dict):
            for label_key in ("project", "project_id", "rise_project"):
                hint = container.get(label_key)
                if isinstance(hint, str) and hint.strip():
                    try:
                        pid = uuid.UUID(hint.strip())
                        row = db.execute(
                            select(Project).where(
                                Project.id == pid,
                                Project.tenant_id == tenant_id,
                            )
                        ).scalar_one_or_none()
                        if row is not None:
                            return row.id
                        return None
                    except (ValueError, TypeError, AttributeError):
                        row = db.execute(
                            select(Project).where(
                                Project.tenant_id == tenant_id,
                                Project.name == hint.strip(),
                            ).limit(1)
                        ).scalar_one_or_none()
                        return row.id if row is not None else None

    if source == "github":
        repo = payload.get("repository") or {}
        full_name = repo.get("full_name") or ""
        owner = (repo.get("owner") or {}).get("login", "")
        name = repo.get("name", "")
        candidates = [c for c in (full_name, f"{owner}/{name}" if owner and name else "") if c]
        for candidate in candidates:
            rows = db.execute(
                select(Project).where(Project.tenant_id == tenant_id)
            ).scalars().all()
            for row in rows:
                repo_url = (row.repo_url or "").strip()
                if repo_url and candidate.lower() in repo_url.lower():
                    return row.id

    rows = db.execute(
        select(Project).where(Project.tenant_id == tenant_id)
    ).scalars().all()
    if len(rows) == 1:
        return rows[0].id
    return None


def tenant_has_projects(db: Session, tenant_id: uuid.UUID) -> bool:
    """Whether the tenant owns any project (controls strict project gating)."""
    from db.models import Project

    row = db.execute(
        select(Project.id).where(Project.tenant_id == tenant_id).limit(1)
    ).first()
    return row is not None
