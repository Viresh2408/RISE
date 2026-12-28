"""Projects router — onboarding wizard backend (WS-1).

Tenant-scoped CRUD + the 10-step wizard sub-steps. Every mutation writes one
hash-chained audit row in the same transaction (fail-loud). Secrets are
reference-only (see secret_refs): values are never accepted, stored, logged,
or returned.
"""

from __future__ import annotations

import logging
import os
import uuid
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import Project, Secret
from apps.api.src.deps import UserContext, get_db, require_role
from apps.api.src.middleware.audit import write_audit_event
from apps.api.src.middleware.envelope import build_response
from apps.api.src.services.repo_analyzer import analyze_repo
from apps.api.src.services.secret_refs import SecretValueRejected, validate_secret_ref

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/projects", tags=["Projects"])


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


def _project_to_dict(p: Project) -> dict[str, Any]:
    created = (
        p.created_at.isoformat()
        if isinstance(p.created_at, datetime)
        else str(p.created_at)
    )
    last_scan_at = (
        p.last_scan_at.isoformat()
        if isinstance(getattr(p, "last_scan_at", None), datetime)
        else None
    )
    next_scan_at = (
        p.next_scan_at.isoformat()
        if isinstance(getattr(p, "next_scan_at", None), datetime)
        else None
    )
    return {
        "id": str(p.id),
        "name": p.name,
        "environment": p.environment,
        "status": p.status,
        "created_at": created,
        "description": p.description,
        "tags": p.tags or [],
        "repo_url": p.repo_url,
        "default_branch": p.default_branch,
        "deploy_config": p.deploy_config or {},
        "runtime_config": p.runtime_config or {},
        "health_config": p.health_config or {},
        "created_by": str(p.created_by) if p.created_by else None,
        # Repository monitoring state (Feature E/F)
        "monitoring_enabled": bool(getattr(p, "monitoring_enabled", True)),
        "last_commit_sha": getattr(p, "last_commit_sha", None),
        "last_scan_status": getattr(p, "last_scan_status", None),
        "last_scan_at": last_scan_at,
        "last_error": getattr(p, "last_error", None),
        "consecutive_failures": int(getattr(p, "consecutive_failures", 0) or 0),
        "next_scan_at": next_scan_at,
    }


def _launch_scan_task(scan_id: str) -> None:
    """Fire-and-forget scan execution without blocking the HTTP response."""
    import asyncio as _asyncio

    try:
        loop = _asyncio.get_running_loop()
    except RuntimeError:
        return
    from apps.api.src.services.repo_scan_runner import execute_scan as _execute

    loop.create_task(_execute(scan_id))


def _load_project(db: Session, project_id: str, tenant_id: uuid.UUID) -> Project:
    row = db.execute(
        select(Project).where(
            Project.id == _parse_uuid(project_id), Project.tenant_id == tenant_id
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            detail={
                "code": "NOT_FOUND",
                "message": f"Project {project_id} not found",
                "details": {},
            },
        )
    return row


class ProjectCreateRequest(BaseModel):
    name: str = Field(..., max_length=255)
    description: Optional[str] = None
    environment: str = Field(...)
    tags: list[str] = Field(default_factory=list)
    repo_url: Optional[str] = None
    default_branch: Optional[str] = None
    # The live website/health endpoint RISE polls for 5xx (stored as
    # health_config.url). Optional — repos without a running site may omit it.
    website_url: Optional[str] = None


class ProjectPatchRequest(BaseModel):
    name: Optional[str] = Field(default=None, max_length=255)
    description: Optional[str] = None
    environment: Optional[str] = None
    tags: Optional[list[str]] = None
    repo_url: Optional[str] = None
    default_branch: Optional[str] = None
    deploy_config: Optional[dict[str, Any]] = None
    runtime_config: Optional[dict[str, Any]] = None
    health_config: Optional[dict[str, Any]] = None
    status: Optional[str] = None


class ConnectRepoRequest(BaseModel):
    repo_url: str
    # Absent/empty = auto-discover the repository's actual default branch
    # from provider metadata. An explicit value is kept only if it validates.
    default_branch: Optional[str] = None


class ConfigRequest(BaseModel):
    config: dict[str, Any] = Field(default_factory=dict)


class SecretRefRequest(BaseModel):
    key: str
    provider: str
    reference: str

    model_config = {"extra": "forbid"}


def _validate_repo_url(repo_url: str) -> str:
    """Validate + canonicalize to https://github.com/owner/repo (SSRF-safe)."""
    from apps.api.src.services.repo_urls import RepoURLRejected, normalize_repo_url

    try:
        return normalize_repo_url(repo_url)
    except RepoURLRejected as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": exc.code, "message": str(exc), "details": {}},
        ) from exc


def _validate_website_url(raw: str) -> str:
    """Validate the live website/health endpoint (http/https, public host).

    Stored as ``health_config.url`` and polled by the detection loop.
    Rejects embedded credentials and loopback/private/link-local/metadata
    targets (SSRF guard matching ``repo_urls.parse_repo_url``).
    """
    import ipaddress
    from urllib.parse import urlparse

    value = (raw or "").strip()
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "VALIDATION_ERROR",
                "message": (
                    "Website URL must be an absolute http:// or https:// URL, "
                    "e.g. https://shop.example.com/health."
                ),
                "details": {},
            },
        )
    if parsed.username is not None or parsed.password is not None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "WEBSITE_URL_CREDENTIALS_FORBIDDEN",
                "message": "Credentials must not be embedded in the website URL.",
                "details": {},
            },
        )
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "VALIDATION_ERROR",
                "message": "Website URL has no host.",
                "details": {},
            },
        )
    if (
        host in ("localhost", "metadata.google.internal")
        or host.endswith(".localhost")
        or host.endswith(".internal")
    ):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "WEBSITE_URL_SSRF_BLOCKED",
                "message": "Loopback/internal website hosts are not allowed.",
                "details": {},
            },
        )
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None and (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "WEBSITE_URL_SSRF_BLOCKED",
                "message": "Private, loopback, or reserved IP website hosts are not allowed.",
                "details": {},
            },
        )
    return value


def _validate_health_config(cfg: dict[str, Any]) -> dict[str, Any]:
    out = dict(cfg or {})
    if "url" in out and out["url"] is not None:
        raw_url = str(out["url"]).strip()
        if raw_url:
            out["url"] = _validate_website_url(raw_url)
        else:
            out.pop("url", None)
    return out


def _duplicate_repo_project(
    db: Session, tenant_id: uuid.UUID, canonical_url: str, exclude_id: Any = None
) -> Optional[Project]:
    rows = (
        db.execute(select(Project).where(Project.tenant_id == tenant_id))
        .scalars()
        .all()
    )
    want = canonical_url.strip().lower()
    for r in rows:
        if exclude_id is not None and str(r.id) == str(exclude_id):
            continue
        if (r.repo_url or "").strip().lower() == want:
            return r
    return None


@router.post("", status_code=201)
async def create_project(
    req: ProjectCreateRequest,
    user: UserContext = Depends(require_role("engineer")),
    db: Session = Depends(get_db),
):
    tenant_id = _parse_uuid(user.tenant_id)
    actor_uuid: Optional[uuid.UUID]
    try:
        actor_uuid = uuid.UUID(str(user.user_id))
    except (ValueError, TypeError):
        actor_uuid = None
    canonical_repo: Optional[str] = None
    if req.repo_url:
        canonical_repo = _validate_repo_url(req.repo_url)
        dup = _duplicate_repo_project(db, tenant_id, canonical_repo)
        if dup is not None:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                detail={
                    "code": "REPO_ALREADY_REGISTERED",
                    "message": f"Repository is already registered as '{dup.name}'.",
                    "details": {"project_id": str(dup.id)},
                },
            )
    health_config: dict[str, Any] = {}
    if req.website_url:
        health_config["url"] = _validate_website_url(req.website_url)
    row = Project(
        tenant_id=tenant_id,
        name=req.name.strip(),
        description=req.description,
        tags=list(req.tags or []),
        environment=req.environment.strip(),
        repo_url=canonical_repo,
        default_branch=req.default_branch or "main",
        deploy_config={},
        runtime_config={},
        health_config=health_config,
        status="onboarding",
        created_by=actor_uuid,
    )
    db.add(row)
    db.flush()
    try:
        write_audit_event(
            db,
            actor=f"user:{user.user_id}",
            tenant_id=tenant_id,
            action="project.created",
            after_state={"project_id": str(row.id), "name": row.name},
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            500,
            detail={
                "code": "AUDIT_WRITE_FAILED",
                "message": "Project could not be recorded; audit write failed",
                "details": {},
            },
        ) from exc
    db.refresh(row)
    return build_response(data=_project_to_dict(row), status_code=201)


@router.get("")
async def list_projects(
    user: UserContext = Depends(require_role("viewer")), db: Session = Depends(get_db)
):
    tenant_id = _parse_uuid(user.tenant_id)
    rows = (
        db.execute(
            select(Project)
            .where(Project.tenant_id == tenant_id)
            .order_by(Project.created_at.desc())
        )
        .scalars()
        .all()
    )
    from db.models import Incident as _Incident, RepoScan as _RepoScan

    items = []
    for p in rows:
        open_inc = (
            db.query(_Incident)
            .filter(
                _Incident.tenant_id == tenant_id,
                _Incident.project_id == p.id,
                _Incident.status.in_(["open", "investigating", "awaiting_approval"]),
            )
            .count()
        )
        last_scan = (
            db.query(_RepoScan)
            .filter(_RepoScan.tenant_id == tenant_id, _RepoScan.project_id == p.id)
            .order_by(_RepoScan.created_at.desc())
            .first()
        )
        items.append(
            {
                "id": str(p.id),
                "name": p.name,
                "environment": p.environment,
                "status": p.status,
                "created_at": (
                    p.created_at.isoformat()
                    if isinstance(p.created_at, datetime)
                    else str(p.created_at)
                ),
                "repo_url": p.repo_url,
                "default_branch": p.default_branch,
                "monitoring_enabled": bool(getattr(p, "monitoring_enabled", True)),
                "last_scan_status": getattr(p, "last_scan_status", None),
                "last_commit_sha": getattr(p, "last_commit_sha", None),
                "open_incidents": open_inc,
                "last_scan": (
                    {
                        "id": str(last_scan.id),
                        "status": last_scan.status,
                        "trigger": last_scan.trigger,
                        "commit_sha": last_scan.commit_sha,
                        "findings_count": last_scan.findings_count,
                        "created_at": (
                            last_scan.created_at.isoformat()
                            if isinstance(last_scan.created_at, datetime)
                            else str(last_scan.created_at)
                        ),
                    }
                    if last_scan is not None
                    else None
                ),
            }
        )
    return build_response(data=items)


@router.get("/{project_id}")
async def get_project(
    project_id: str,
    user: UserContext = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    row = _load_project(db, project_id, _parse_uuid(user.tenant_id))
    return build_response(data=_project_to_dict(row))


@router.patch("/{project_id}")
async def patch_project(
    project_id: str,
    req: ProjectPatchRequest,
    user: UserContext = Depends(require_role("engineer")),
    db: Session = Depends(get_db),
):
    tenant_id = _parse_uuid(user.tenant_id)
    row = _load_project(db, project_id, tenant_id)
    before = {"name": row.name, "status": row.status}
    data = req.model_dump(exclude_unset=True)
    if "repo_url" in data and data["repo_url"]:
        canonical_patch_url = _validate_repo_url(data["repo_url"])
        dup = _duplicate_repo_project(db, tenant_id, canonical_patch_url,
                                      exclude_id=row.id)
        if dup is not None:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                detail={"code": "REPO_ALREADY_REGISTERED",
                                        "message": f"Repository is already registered as '{dup.name}'.",
                                        "details": {"project_id": str(dup.id)}})
        data["repo_url"] = canonical_patch_url
    if "health_config" in data and data["health_config"] is not None:
        data["health_config"] = _validate_health_config(data["health_config"])
    for k in (
        "name",
        "description",
        "environment",
        "tags",
        "repo_url",
        "default_branch",
        "deploy_config",
        "runtime_config",
        "health_config",
        "status",
    ):
        if k in data and data[k] is not None:
            setattr(row, k, data[k])
    db.flush()
    try:
        write_audit_event(
            db,
            actor=f"user:{user.user_id}",
            tenant_id=tenant_id,
            action="project.updated",
            before_state=before,
            after_state={
                "project_id": str(row.id),
                "name": row.name,
                "status": row.status,
            },
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            500,
            detail={
                "code": "AUDIT_WRITE_FAILED",
                "message": "Project update could not be recorded",
                "details": {},
            },
        ) from exc
    db.refresh(row)
    return build_response(data=_project_to_dict(row))


@router.delete("/{project_id}")
async def delete_project(
    project_id: str,
    user: UserContext = Depends(require_role("engineer")),
    db: Session = Depends(get_db),
):
    tenant_id = _parse_uuid(user.tenant_id)
    row = _load_project(db, project_id, tenant_id)
    before = {"project_id": str(row.id), "name": row.name}
    db.delete(row)
    try:
        write_audit_event(
            db,
            actor=f"user:{user.user_id}",
            tenant_id=tenant_id,
            action="project.deleted",
            before_state=before,
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            500,
            detail={
                "code": "AUDIT_WRITE_FAILED",
                "message": "Project delete could not be recorded",
                "details": {},
            },
        ) from exc
    return build_response(data={"deleted": str(project_id)})


@router.post("/{project_id}/connect-repo")
async def connect_repo(
    project_id: str,
    req: ConnectRepoRequest,
    user: UserContext = Depends(require_role("engineer")),
    db: Session = Depends(get_db),
):
    from apps.api.src.services.repo_urls import parse_repo_url, RepoURLRejected
    from apps.api.src.services.repo_scanner import validate_repo_access

    tenant_id = _parse_uuid(user.tenant_id)
    row = _load_project(db, project_id, tenant_id)
    canonical = _validate_repo_url(req.repo_url)
    dup = _duplicate_repo_project(db, tenant_id, canonical, exclude_id=row.id)
    if dup is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={
                "code": "REPO_ALREADY_REGISTERED",
                "message": f"Repository is already registered as '{dup.name}'.",
                "details": {"project_id": str(dup.id)},
            },
        )
    # An explicitly configured branch is used only as a candidate: it must
    # validate as existing and accessible. Empty/absent means auto-discover
    # the repository's actual default branch from provider metadata — never
    # assume "main".
    explicit_branch = (req.default_branch or "").strip() or None
    # Live access validation (server-side token only; never from the client).
    try:
        parsed = parse_repo_url(canonical)
    except RepoURLRejected as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": exc.code, "message": str(exc), "details": {}},
        ) from exc
    try:
        access = await validate_repo_access(
            parsed.owner, parsed.repo, explicit_branch or ""
        )
    except Exception as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            detail={
                "code": "PROVIDER_UNREACHABLE",
                "message": f"Could not reach the repository provider: {exc}",
                "details": {},
            },
        ) from exc
    branch_fallback: Optional[str] = None
    if not access.get("ok") and access.get("code") == "BRANCH_NOT_FOUND":
        # The requested branch does not exist but the repo is reachable and
        # its actual default branch is known from provider metadata. Recover
        # by re-validating the discovered default instead of failing — the
        # caller guessed a branch name (often "main") that is not canonical.
        discovered = (access.get("default_branch") or "").strip() or None
        if discovered and discovered != (explicit_branch or ""):
            try:
                retry = await validate_repo_access(
                    parsed.owner, parsed.repo, discovered
                )
            except Exception:
                retry = {}
            if retry.get("ok"):
                branch_fallback = (
                    f"Requested branch '{explicit_branch}' was not found; "
                    f"using the repository's default branch '{discovered}'."
                )
                access = retry
    if not access.get("ok"):
        code = access.get("code", "REPO_NOT_FOUND")
        status_map = {
            "BRANCH_NOT_FOUND": 422,
            "REPO_NOT_FOUND": 404,
            "ACCESS_DENIED": 403,
        }
        # Persist the actionable backend error on the project so the detail
        # page / monitoring endpoint surfaces it instead of leaving the
        # project silently in an onboarding state with no explanation.
        actionable = access.get("message", "")
        try:
            row.last_error = f"{code}: {actionable}"[:1000] if actionable else code
            row.consecutive_failures = int(getattr(row, "consecutive_failures", 0) or 0) + 1
            db.flush()
            write_audit_event(
                db,
                actor=f"user:{user.user_id}",
                tenant_id=tenant_id,
                action="project.repo_connect_failed",
                after_state={
                    "project_id": str(row.id),
                    "repo_url": canonical,
                    "code": code,
                    "message": actionable,
                    "default_branch_hint": access.get("default_branch"),
                },
            )
            db.commit()
        except Exception:
            try:
                db.rollback()
            except Exception:
                pass
        raise HTTPException(
            status_map.get(code, 422),
            detail={
                "code": code,
                "message": actionable,
                "details": {"default_branch": access.get("default_branch")},
            },
        )
    row.repo_url = canonical
    # Persist the validated branch: the explicit value when given and valid,
    # otherwise the default branch discovered from provider metadata.
    row.default_branch = access.get("branch") or explicit_branch or row.default_branch
    if access.get("commit_sha"):
        # Record HEAD optimistically; the initial scan re-resolves it.
        pass
    row.monitoring_enabled = True
    row.last_error = None
    db.flush()
    try:
        write_audit_event(
            db,
            actor=f"user:{user.user_id}",
            tenant_id=tenant_id,
            action="project.repo_connected",
            after_state={
                "project_id": str(row.id),
                "repo_url": canonical,
                "default_branch": row.default_branch,
                "commit_sha": access.get("commit_sha"),
            },
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            500,
            detail={
                "code": "AUDIT_WRITE_FAILED",
                "message": "Repo connection could not be recorded",
                "details": {},
            },
        ) from exc
    # Queue the initial scan automatically (idempotent vs in-flight).
    scan_id: Optional[str] = None
    scan_error: Optional[str] = None
    from db.models import RepoScan as _RepoScan
    from apps.api.src.services.repo_scan_runner import queue_scan as _queue

    try:
        in_flight = (
            db.query(_RepoScan)
            .filter(
                _RepoScan.tenant_id == tenant_id,
                _RepoScan.project_id == row.id,
                _RepoScan.status.in_(["queued", "in_progress"]),
            )
            .first()
        )
        if in_flight is None:
            scan = _queue(
                db,
                tenant_id=tenant_id,
                project=row,
                trigger="initial",
                branch=row.default_branch,
            )
            scan_id = str(scan.id)
            _launch_scan_task(scan_id)
        else:
            scan_id = str(in_flight.id)
    except Exception as exc:
        # Do not report a successful scan that never started. Surface the
        # failure so the dashboard can show an honest "scan not queued" state.
        scan_error = f"{type(exc).__name__}: {exc}"
        logger.warning(
            "[projects] initial scan could not be queued for project %s: %s",
            row.id,
            exc,
        )
    db.refresh(row)
    data = _project_to_dict(row)
    data["initial_scan_id"] = scan_id
    data["initial_scan_error"] = scan_error
    data["validated_commit_sha"] = access.get("commit_sha")
    if branch_fallback:
        data["branch_fallback"] = branch_fallback
    return build_response(data=data)


class ValidateAccessRequest(BaseModel):
    repo_url: str
    # Absent/empty = auto-discover the repository's actual default branch
    # from provider metadata instead of assuming one.
    default_branch: Optional[str] = None


@router.post("/{project_id}/validate-access")
async def validate_access(
    project_id: str,
    req: ValidateAccessRequest,
    user: UserContext = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    """Validate URL/provider/permissions without persisting anything."""
    from apps.api.src.services.repo_urls import parse_repo_url, RepoURLRejected
    from apps.api.src.services.repo_scanner import validate_repo_access

    _load_project(db, project_id, _parse_uuid(user.tenant_id))
    try:
        parsed = parse_repo_url(req.repo_url)
    except RepoURLRejected as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": exc.code, "message": str(exc), "details": {}},
        ) from exc
    try:
        result = await validate_repo_access(
            parsed.owner, parsed.repo, (req.default_branch or "").strip() or ""
        )
    except Exception as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            detail={
                "code": "PROVIDER_UNREACHABLE",
                "message": f"Could not reach the repository provider: {exc}",
                "details": {},
            },
        ) from exc
    if not result.get("ok"):
        code = result.get("code", "REPO_NOT_FOUND")
        status_map = {
            "BRANCH_NOT_FOUND": 422,
            "REPO_NOT_FOUND": 404,
            "ACCESS_DENIED": 403,
        }
        raise HTTPException(
            status_map.get(code, 422),
            detail={
                "code": code,
                "message": result.get("message", ""),
                "details": {"default_branch": result.get("default_branch")},
            },
        )
    return build_response(
        data={"ok": True, "canonical_url": parsed.canonical_url, **result}
    )


@router.post("/{project_id}/analyze")
async def analyze_project(
    project_id: str,
    user: UserContext = Depends(require_role("engineer")),
    db: Session = Depends(get_db),
):
    tenant_id = _parse_uuid(user.tenant_id)
    row = _load_project(db, project_id, tenant_id)
    if not row.repo_url:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={
                "code": "REPO_NOT_CONNECTED",
                "message": "Connect a repo before analysis",
                "details": {},
            },
        )
    analysis = await analyze_repo(
        row.repo_url, default_branch=row.default_branch or "main"
    )
    return build_response(data=analysis.to_dict())


def _put_config(field: str, action: str):
    async def _handler(
        project_id: str,
        req: ConfigRequest,
        user: UserContext = Depends(require_role("engineer")),
        db: Session = Depends(get_db),
    ):
        tenant_id = _parse_uuid(user.tenant_id)
        row = _load_project(db, project_id, tenant_id)
        cfg = dict(req.config or {})
        if field == "health_config":
            cfg = _validate_health_config(cfg)
        setattr(row, field, cfg)
        db.flush()
        try:
            write_audit_event(
                db,
                actor=f"user:{user.user_id}",
                tenant_id=tenant_id,
                action=action,
                after_state={"project_id": str(row.id), field: getattr(row, field)},
            )
            db.commit()
        except Exception as exc:
            db.rollback()
            raise HTTPException(
                500,
                detail={
                    "code": "AUDIT_WRITE_FAILED",
                    "message": "Config could not be recorded",
                    "details": {},
                },
            ) from exc
        db.refresh(row)
        return build_response(data=_project_to_dict(row))

    return _handler


# ── Breadth read endpoints (all tenant- + project-scoped, honest empties) ──


def _snap_to_dict(snap: Any, project_id: uuid.UUID) -> dict[str, Any]:
    return {
        "id": str(snap.id),
        "project_id": str(project_id),
        "service_id": str(snap.service_id) if snap.service_id else None,
        "status": snap.status,
        "summary": snap.summary or {},
        "captured_at": (
            snap.captured_at.isoformat()
            if isinstance(snap.captured_at, datetime)
            else str(snap.captured_at)
        ),
    }


@router.get("/{project_id}/services")
async def list_project_services(
    project_id: str,
    user: UserContext = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    from db.models import Service

    tenant_id = _parse_uuid(user.tenant_id)
    row = _load_project(db, project_id, tenant_id)
    rows = (
        db.execute(
            select(Service)
            .where(
                Service.tenant_id == tenant_id,
                Service.project_id == row.id,
            )
            .order_by(Service.name)
        )
        .scalars()
        .all()
    )
    return build_response(
        data=[
            {
                "id": str(s.id),
                "name": s.name,
                "environment": s.environment,
                "is_auto_created": bool(s.is_auto_created),
            }
            for s in rows
        ]
    )


@router.get("/{project_id}/deployments")
async def list_project_deployments(
    project_id: str,
    user: UserContext = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    from db.models import Deployment

    tenant_id = _parse_uuid(user.tenant_id)
    row = _load_project(db, project_id, tenant_id)
    rows = (
        db.execute(
            select(Deployment)
            .where(
                Deployment.tenant_id == tenant_id,
                Deployment.project_id == row.id,
            )
            .order_by(Deployment.started_at.desc())
            .limit(50)
        )
        .scalars()
        .all()
    )
    return build_response(
        data=[
            {
                "id": str(d.id),
                "version": d.version,
                "commit_sha": d.commit_sha,
                "author": d.author,
                "status": d.status,
                "changed_files": d.changed_files or [],
                "started_at": (
                    d.started_at.isoformat()
                    if isinstance(d.started_at, datetime)
                    else str(d.started_at)
                ),
            }
            for d in rows
        ]
    )


@router.get("/{project_id}/resources")
async def list_project_resources(
    project_id: str,
    user: UserContext = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    from db.models import ComputeResource, KubernetesResource

    tenant_id = _parse_uuid(user.tenant_id)
    row = _load_project(db, project_id, tenant_id)
    compute = (
        db.execute(
            select(ComputeResource)
            .where(
                ComputeResource.tenant_id == tenant_id,
                ComputeResource.project_id == row.id,
            )
            .order_by(ComputeResource.name)
        )
        .scalars()
        .all()
    )
    k8s = (
        db.execute(
            select(KubernetesResource)
            .where(
                KubernetesResource.tenant_id == tenant_id,
                KubernetesResource.project_id == row.id,
            )
            .order_by(KubernetesResource.name)
        )
        .scalars()
        .all()
    )
    return build_response(
        data={
            "compute": [
                {
                    "id": str(r.id),
                    "kind": r.kind,
                    "name": r.name,
                    "status": r.status,
                    "metadata": r.resource_metadata or {},
                }
                for r in compute
            ],
            "kubernetes": [
                {
                    "id": str(r.id),
                    "kind": r.kind,
                    "name": r.name,
                    "status": r.status,
                    "metadata": r.resource_metadata or {},
                }
                for r in k8s
            ],
        }
    )


class AlertRuleCreateRequest(BaseModel):
    metric: str
    comparator: str = Field(default=">")
    threshold: float = Field(...)
    duration_s: int = Field(default=0)
    severity: str = Field(default="SEV3")
    active: bool = Field(default=True)


@router.get("/{project_id}/alert-rules")
async def list_alert_rules(
    project_id: str,
    user: UserContext = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    from db.models import AlertRule

    tenant_id = _parse_uuid(user.tenant_id)
    row = _load_project(db, project_id, tenant_id)
    rows = (
        db.execute(
            select(AlertRule)
            .where(
                AlertRule.tenant_id == tenant_id,
                AlertRule.project_id == row.id,
            )
            .order_by(AlertRule.metric)
        )
        .scalars()
        .all()
    )
    return build_response(
        data=[
            {
                "id": str(r.id),
                "metric": r.metric,
                "comparator": r.comparator,
                "threshold": r.threshold,
                "duration_s": r.duration_s,
                "severity": r.severity,
                "active": bool(r.active),
            }
            for r in rows
        ]
    )


@router.post("/{project_id}/alert-rules", status_code=201)
async def create_alert_rule(
    project_id: str,
    req: AlertRuleCreateRequest,
    user: UserContext = Depends(require_role("engineer")),
    db: Session = Depends(get_db),
):
    from db.models import AlertRule

    tenant_id = _parse_uuid(user.tenant_id)
    row = _load_project(db, project_id, tenant_id)
    if req.comparator not in (">", "<", ">=", "<=", "==", "!="):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "VALIDATION_ERROR",
                "message": f"Unknown comparator: {req.comparator}",
                "details": {},
            },
        )
    rule = AlertRule(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        project_id=row.id,
        metric=req.metric.strip(),
        comparator=req.comparator,
        threshold=req.threshold,
        duration_s=req.duration_s,
        severity=req.severity,
        active=req.active,
    )
    db.add(rule)
    db.flush()
    try:
        write_audit_event(
            db,
            actor=f"user:{user.user_id}",
            tenant_id=tenant_id,
            action="project.alert_rule_created",
            after_state={"project_id": str(row.id), "metric": rule.metric},
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            500,
            detail={
                "code": "AUDIT_WRITE_FAILED",
                "message": "Alert rule could not be recorded",
                "details": {},
            },
        ) from exc
    db.refresh(rule)
    return build_response(
        data={
            "id": str(rule.id),
            "metric": rule.metric,
            "comparator": rule.comparator,
            "threshold": rule.threshold,
            "duration_s": rule.duration_s,
            "severity": rule.severity,
            "active": bool(rule.active),
        },
        status_code=201,
    )


@router.get("/{project_id}/alerts")
async def list_project_alerts(
    project_id: str,
    state: Optional[str] = None,
    user: UserContext = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    from db.models import Alert

    tenant_id = _parse_uuid(user.tenant_id)
    row = _load_project(db, project_id, tenant_id)
    stmt = (
        select(Alert)
        .where(Alert.tenant_id == tenant_id, Alert.project_id == row.id)
        .order_by(Alert.started_at.desc())
        .limit(50)
    )
    if state:
        stmt = stmt.where(Alert.state == state)
    rows = db.execute(stmt).scalars().all()
    return build_response(
        data=[
            {
                "id": str(a.id),
                "rule_id": str(a.rule_id),
                "state": a.state,
                "started_at": (
                    a.started_at.isoformat()
                    if isinstance(a.started_at, datetime)
                    else str(a.started_at)
                ),
                "resolved_at": (
                    a.resolved_at.isoformat()
                    if isinstance(a.resolved_at, datetime)
                    else None
                ),
            }
            for a in rows
        ]
    )


@router.get("/{project_id}/health-history")
async def health_history(
    project_id: str,
    limit: int = 50,
    user: UserContext = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    from db.models import HealthSnapshot

    tenant_id = _parse_uuid(user.tenant_id)
    row = _load_project(db, project_id, tenant_id)
    rows = (
        db.execute(
            select(HealthSnapshot)
            .where(
                HealthSnapshot.tenant_id == tenant_id,
                HealthSnapshot.project_id == row.id,
            )
            .order_by(HealthSnapshot.captured_at.desc())
            .limit(min(limit, 200))
        )
        .scalars()
        .all()
    )
    return build_response(data=[_snap_to_dict(s, row.id) for s in rows])


@router.get("/{project_id}/security-findings")
async def list_security_findings(
    project_id: str,
    user: UserContext = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    # Scan findings are persisted as RepoFinding rows by the repo scan runner;
    # the legacy SecurityFinding table has no production writer, so reading it
    # here permanently returned an empty (false-clean) list. Map the real
    # rows onto the same DTO the dashboard consumes: package/vuln id come
    # from the scanner evidence recorded at scan time, and runtime_impact is
    # null unless a scanner actually recorded runtime evidence.
    from db.models import RepoFinding

    tenant_id = _parse_uuid(user.tenant_id)
    row = _load_project(db, project_id, tenant_id)
    rows = (
        db.execute(
            select(RepoFinding)
            .where(
                RepoFinding.tenant_id == tenant_id,
                RepoFinding.project_id == row.id,
                RepoFinding.status != "resolved",
            )
            .order_by(RepoFinding.last_seen_at.desc())
        )
        .scalars()
        .all()
    )

    def _to_dict(f: Any) -> dict[str, Any]:
        evidence = f.evidence or {}
        return {
            "id": str(f.id),
            "severity": f.severity,
            "package": evidence.get("pkg") or evidence.get("package"),
            "cve": evidence.get("vuln_id"),
            "runtime_impact": evidence.get("runtime_impact"),
            "title": f.title,
            "description": f.description,
            "category": f.category,
            "rule_id": f.rule_id,
            "file_path": f.file_path,
            "line_start": f.line_start,
            "status": f.status,
            "incident_id": str(f.incident_id) if f.incident_id else None,
        }

    return build_response(data=[_to_dict(f) for f in rows])


@router.get("/{project_id}/insights/narrative")
async def get_project_narrative(
    project_id: str,
    user: UserContext = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    from apps.api.src.services.project_insights import (
        build_insight_payload,
        get_cached_insight,
        insight_input_hash,
        serialize_insight,
    )

    tenant_id = _parse_uuid(user.tenant_id)
    project = _load_project(db, project_id, tenant_id)
    cached = get_cached_insight(db, tenant_id, project.id)
    if cached is None:
        return build_response(
            data={
                "status": "none",
                "narrative": None,
                "observations": [],
                "input_hash": None,
                "generated_at": None,
                "stale": True,
            }
        )
    current_hash = insight_input_hash(build_insight_payload(db, project, tenant_id))
    stale = cached.input_hash != current_hash
    return build_response(
        data=serialize_insight(
            cached, stale=stale, status="stale" if stale else "cached"
        )
    )


@router.post("/{project_id}/insights/narrative")
async def generate_project_narrative(
    project_id: str,
    force: bool = Query(default=False),
    user: UserContext = Depends(require_role("engineer")),
    db: Session = Depends(get_db),
):
    from apps.api.src.services.project_insights import (
        InsightUnavailableError,
        generate_project_insight,
    )

    tenant_id = _parse_uuid(user.tenant_id)
    project = _load_project(db, project_id, tenant_id)
    try:
        data = await generate_project_insight(
            db, project, tenant_id, force=force
        )
    except InsightUnavailableError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "LLM_UNAVAILABLE",
                "message": str(exc),
                "details": {},
            },
        ) from exc
    return build_response(data=data)


class NotificationRuleCreateRequest(BaseModel):
    condition: str
    channel: str
    target: str


@router.get("/{project_id}/notification-rules")
async def list_notification_rules(
    project_id: str,
    user: UserContext = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    from db.models import NotificationRule

    tenant_id = _parse_uuid(user.tenant_id)
    row = _load_project(db, project_id, tenant_id)
    rows = (
        db.execute(
            select(NotificationRule).where(
                NotificationRule.tenant_id == tenant_id,
                NotificationRule.project_id == row.id,
            )
        )
        .scalars()
        .all()
    )
    return build_response(
        data=[
            {
                "id": str(n.id),
                "condition": n.condition,
                "channel": n.channel,
                "target": n.target,
            }
            for n in rows
        ]
    )


@router.post("/{project_id}/notification-rules", status_code=201)
async def create_notification_rule(
    project_id: str,
    req: NotificationRuleCreateRequest,
    user: UserContext = Depends(require_role("engineer")),
    db: Session = Depends(get_db),
):
    from db.models import NotificationRule

    tenant_id = _parse_uuid(user.tenant_id)
    row = _load_project(db, project_id, tenant_id)
    rule = NotificationRule(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        project_id=row.id,
        condition=req.condition.strip(),
        channel=req.channel.strip(),
        target=req.target.strip(),
    )
    db.add(rule)
    db.flush()
    try:
        write_audit_event(
            db,
            actor=f"user:{user.user_id}",
            tenant_id=tenant_id,
            action="project.notification_rule_created",
            after_state={"project_id": str(row.id), "channel": rule.channel},
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            500,
            detail={
                "code": "AUDIT_WRITE_FAILED",
                "message": "Notification rule could not be recorded",
                "details": {},
            },
        ) from exc
    db.refresh(rule)
    return build_response(
        data={
            "id": str(rule.id),
            "condition": rule.condition,
            "channel": rule.channel,
            "target": rule.target,
        },
        status_code=201,
    )


@router.get("/{project_id}/logs")
async def query_project_logs(
    project_id: str,
    query: str = "",
    user: UserContext = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    """Loki read-through for a project (references only, honest unavailable)."""
    tenant_id = _parse_uuid(user.tenant_id)
    row = _load_project(db, project_id, tenant_id)
    logql = query.strip() or f'{{project="{row.name}"}}'
    try:
        import httpx as _httpx

        base = os.getenv("LOKI_URL", "http://localhost:3100").rstrip("/")
        async with _httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(
                f"{base}/loki/api/v1/query_range", params={"query": logql, "limit": 50}
            )
            resp.raise_for_status()
            result = resp.json().get("data", {}).get("result", [])
        return build_response(data={"query": logql, "entries": result})
    except Exception as exc:
        return build_response(
            data={
                "query": logql,
                "entries": [],
                "unavailable": f"source unavailable: {exc}",
            }
        )


teams_router = APIRouter(prefix="/teams", tags=["Teams"])


class TeamCreateRequest(BaseModel):
    name: str = Field(..., max_length=255)


class MembershipCreateRequest(BaseModel):
    user_id: str
    role: str = Field(default="viewer")


@teams_router.get("")
async def list_teams(
    user: UserContext = Depends(require_role("viewer")), db: Session = Depends(get_db)
):
    from db.models import Team

    tenant_id = _parse_uuid(user.tenant_id)
    rows = (
        db.execute(select(Team).where(Team.tenant_id == tenant_id).order_by(Team.name))
        .scalars()
        .all()
    )
    return build_response(data=[{"id": str(t.id), "name": t.name} for t in rows])


@teams_router.post("", status_code=201)
async def create_team(
    req: TeamCreateRequest,
    user: UserContext = Depends(require_role("engineer")),
    db: Session = Depends(get_db),
):
    from db.models import Team

    tenant_id = _parse_uuid(user.tenant_id)
    team = Team(id=uuid.uuid4(), tenant_id=tenant_id, name=req.name.strip())
    db.add(team)
    db.flush()
    try:
        write_audit_event(
            db,
            actor=f"user:{user.user_id}",
            tenant_id=tenant_id,
            action="team.created",
            after_state={"team_id": str(team.id), "name": team.name},
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            500,
            detail={
                "code": "AUDIT_WRITE_FAILED",
                "message": "Team could not be recorded",
                "details": {},
            },
        ) from exc
    db.refresh(team)
    return build_response(data={"id": str(team.id), "name": team.name}, status_code=201)


@teams_router.get("/{team_id}/members")
async def list_members(
    team_id: str,
    user: UserContext = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    from db.models import Membership, Team

    tenant_id = _parse_uuid(user.tenant_id)
    team = db.execute(
        select(Team).where(Team.id == _parse_uuid(team_id), Team.tenant_id == tenant_id)
    ).scalar_one_or_none()
    if team is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            detail={"code": "NOT_FOUND", "message": "Team not found", "details": {}},
        )
    rows = (
        db.execute(select(Membership).where(Membership.team_id == team.id))
        .scalars()
        .all()
    )
    return build_response(
        data=[
            {"id": str(m.id), "user_id": str(m.user_id), "role": m.role} for m in rows
        ]
    )


@teams_router.post("/{team_id}/members", status_code=201)
async def add_member(
    team_id: str,
    req: MembershipCreateRequest,
    user: UserContext = Depends(require_role("engineer")),
    db: Session = Depends(get_db),
):
    from db.models import Membership, Team, User

    tenant_id = _parse_uuid(user.tenant_id)
    team = db.execute(
        select(Team).where(Team.id == _parse_uuid(team_id), Team.tenant_id == tenant_id)
    ).scalar_one_or_none()
    if team is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            detail={"code": "NOT_FOUND", "message": "Team not found", "details": {}},
        )
    # The member must belong to the caller's tenant. Without this check an
    # engineer could add a user from another tenant into this tenant's team.
    target_user_id = _parse_uuid(req.user_id)
    target_user = db.execute(
        select(User).where(User.id == target_user_id, User.tenant_id == tenant_id)
    ).scalar_one_or_none()
    if target_user is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            detail={"code": "NOT_FOUND", "message": "User not found", "details": {}},
        )
    if req.role not in ("owner", "developer", "viewer"):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "VALIDATION_ERROR",
                "message": "role must be owner|developer|viewer",
                "details": {},
            },
        )
    member = Membership(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        team_id=team.id,
        user_id=target_user_id,
        role=req.role,
    )
    db.add(member)
    try:
        db.flush()
        write_audit_event(
            db,
            actor=f"user:{user.user_id}",
            tenant_id=tenant_id,
            action="team.member_added",
            after_state={"team_id": str(team.id), "role": req.role},
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            500,
            detail={
                "code": "AUDIT_WRITE_FAILED",
                "message": "Membership could not be recorded",
                "details": {},
            },
        ) from exc
    db.refresh(member)
    return build_response(
        data={
            "id": str(member.id),
            "user_id": str(member.user_id),
            "role": member.role,
        },
        status_code=201,
    )


@router.get("/{project_id}/health")
async def latest_health(
    project_id: str,
    user: UserContext = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    """Latest HealthSnapshot aggregate for a project (WS-5 live wiring).

    Honest empty (``{"snapshot": None}``) when no telemetry has been ingested —
    never demo data, never synthesized metrics.
    """
    from db.models import HealthSnapshot

    tenant_id = _parse_uuid(user.tenant_id)
    row = _load_project(db, project_id, tenant_id)
    snap = (
        db.execute(
            select(HealthSnapshot)
            .where(
                HealthSnapshot.tenant_id == tenant_id,
                HealthSnapshot.project_id == row.id,
            )
            .order_by(HealthSnapshot.captured_at.desc())
        )
        .scalars()
        .first()
    )
    if snap is None:
        return build_response(data={"snapshot": None})
    return build_response(
        data={
            "snapshot": {
                "id": str(snap.id),
                "project_id": str(row.id),
                "service_id": str(snap.service_id) if snap.service_id else None,
                "status": snap.status,
                "summary": snap.summary or {},
                "captured_at": (
                    snap.captured_at.isoformat()
                    if isinstance(snap.captured_at, datetime)
                    else str(snap.captured_at)
                ),
            }
        }
    )


put_deploy_config = _put_config("deploy_config", "project.deploy_config_updated")
put_runtime_config = _put_config("runtime_config", "project.runtime_config_updated")
put_health_config = _put_config("health_config", "project.health_config_updated")

router.put("/{project_id}/deploy-config")(put_deploy_config)
router.put("/{project_id}/runtime-config")(put_runtime_config)
router.put("/{project_id}/health-config")(put_health_config)


@router.put("/{project_id}/dependencies")
async def put_dependencies(
    project_id: str,
    req: ConfigRequest,
    user: UserContext = Depends(require_role("engineer")),
    db: Session = Depends(get_db),
):
    tenant_id = _parse_uuid(user.tenant_id)
    row = _load_project(db, project_id, tenant_id)
    cfg = dict(row.deploy_config or {})
    cfg["dependencies"] = dict(req.config or {})
    row.deploy_config = cfg
    db.flush()
    try:
        write_audit_event(
            db,
            actor=f"user:{user.user_id}",
            tenant_id=tenant_id,
            action="project.dependencies_updated",
            after_state={"project_id": str(row.id)},
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            500,
            detail={
                "code": "AUDIT_WRITE_FAILED",
                "message": "Dependencies could not be recorded",
                "details": {},
            },
        ) from exc
    db.refresh(row)
    return build_response(data=_project_to_dict(row))


@router.post("/{project_id}/secrets", status_code=201)
async def register_secret(
    project_id: str,
    req: SecretRefRequest,
    user: UserContext = Depends(require_role("engineer")),
    db: Session = Depends(get_db),
):
    tenant_id = _parse_uuid(user.tenant_id)
    row = _load_project(db, project_id, tenant_id)
    # Extra body scan: forbid any value-like key even if smuggled past the model
    # (model_config=forbid already rejects unknown fields at validation).
    try:
        clean = validate_secret_ref(req.model_dump())
    except SecretValueRejected as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "SECRET_VALUE_FORBIDDEN",
                "message": str(exc),
                "details": {},
            },
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "VALIDATION_ERROR", "message": str(exc), "details": {}},
        ) from exc
    existing = db.execute(
        select(Secret).where(
            Secret.tenant_id == tenant_id,
            Secret.project_id == row.id,
            Secret.key == clean["key"],
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={
                "code": "SECRET_KEY_EXISTS",
                "message": f"Secret key '{clean['key']}' already registered",
                "details": {},
            },
        )
    sec = Secret(
        tenant_id=tenant_id,
        project_id=row.id,
        key=clean["key"],
        provider=clean["provider"],
        reference=clean["reference"],
    )
    db.add(sec)
    db.flush()
    try:
        write_audit_event(
            db,
            actor=f"user:{user.user_id}",
            tenant_id=tenant_id,
            action="project.secret_registered",
            after_state={
                "project_id": str(row.id),
                "key": clean["key"],
                "provider": clean["provider"],
            },
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            500,
            detail={
                "code": "AUDIT_WRITE_FAILED",
                "message": "Secret registration could not be recorded",
                "details": {},
            },
        ) from exc
    db.refresh(sec)
    # Reference-only response: NEVER a value or ciphertext.
    return build_response(
        data={
            "id": str(sec.id),
            "project_id": str(row.id),
            "key": sec.key,
            "provider": sec.provider,
            "reference": sec.reference,
        },
        status_code=201,
    )


@router.get("/{project_id}/secrets")
async def list_secrets(
    project_id: str,
    user: UserContext = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    tenant_id = _parse_uuid(user.tenant_id)
    row = _load_project(db, project_id, tenant_id)
    rows = (
        db.execute(
            select(Secret).where(
                Secret.tenant_id == tenant_id, Secret.project_id == row.id
            )
        )
        .scalars()
        .all()
    )
    return build_response(
        data=[
            {
                "id": str(s.id),
                "project_id": str(row.id),
                "key": s.key,
                "provider": s.provider,
                "reference": s.reference,
            }
            for s in rows
        ]
    )


@router.get("/{project_id}/review")
async def review_project(
    project_id: str,
    user: UserContext = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    tenant_id = _parse_uuid(user.tenant_id)
    row = _load_project(db, project_id, tenant_id)
    secrets = (
        db.execute(
            select(Secret).where(
                Secret.tenant_id == tenant_id, Secret.project_id == row.id
            )
        )
        .scalars()
        .all()
    )
    return build_response(
        data={
            "project": _project_to_dict(row),
            "secrets": [
                {"key": s.key, "provider": s.provider, "reference": s.reference}
                for s in secrets
            ],
            "steps_complete": {
                "repo_connected": bool(row.repo_url),
                "deploy_config": bool(row.deploy_config),
                "runtime_config": bool(row.runtime_config),
                "health_config": bool(row.health_config),
            },
        }
    )


@router.post("/{project_id}/finalize")
async def finalize_project(
    project_id: str,
    user: UserContext = Depends(require_role("engineer")),
    db: Session = Depends(get_db),
):
    tenant_id = _parse_uuid(user.tenant_id)
    row = _load_project(db, project_id, tenant_id)
    has_health_url = bool(
        isinstance(row.health_config, dict)
        and str(row.health_config.get("url") or "").strip()
    )
    if not row.repo_url and not has_health_url:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={
                "code": "REPO_NOT_CONNECTED",
                "message": "Connect a repo or configure a health URL before finalizing",
                "details": {},
            },
        )
    before = {"status": row.status}
    row.status = "monitoring"
    row.monitoring_enabled = True
    db.flush()
    try:
        write_audit_event(
            db,
            actor=f"user:{user.user_id}",
            tenant_id=tenant_id,
            action="project.finalized",
            before_state=before,
            after_state={"project_id": str(row.id), "status": "monitoring"},
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            500,
            detail={
                "code": "AUDIT_WRITE_FAILED",
                "message": "Finalize could not be recorded",
                "details": {},
            },
        ) from exc
    db.refresh(row)
    return build_response(data=_project_to_dict(row))


# ── Repository scanning + monitoring endpoints (Features C/D/E) ──


def _scan_to_dict(s: Any) -> dict[str, Any]:
    def _iso(v: Any) -> Optional[str]:
        return v.isoformat() if isinstance(v, datetime) else (str(v) if v else None)

    return {
        "id": str(s.id),
        "project_id": str(s.project_id),
        "trigger": s.trigger,
        "status": s.status,
        "branch": s.branch,
        "commit_sha": s.commit_sha,
        "findings_count": s.findings_count,
        "new_findings_count": s.new_findings_count,
        "error": s.error,
        "stats": s.stats or {},
        "started_at": _iso(s.started_at),
        "finished_at": _iso(s.finished_at),
        "created_at": _iso(s.created_at),
    }


def _finding_to_dict(f: Any) -> dict[str, Any]:
    def _iso(v: Any) -> Optional[str]:
        return v.isoformat() if isinstance(v, datetime) else (str(v) if v else None)

    return {
        "id": str(f.id),
        "project_id": str(f.project_id),
        "fingerprint": f.fingerprint,
        "rule_id": f.rule_id,
        "category": f.category,
        "severity": f.severity,
        "title": f.title,
        "description": f.description,
        "file_path": f.file_path,
        "line_start": f.line_start,
        "line_end": f.line_end,
        "evidence": f.evidence or {},
        "commit_sha": f.commit_sha,
        "status": f.status,
        "confidence": f.confidence,
        "remediation": f.remediation,
        "incident_id": str(f.incident_id) if f.incident_id else None,
        "first_seen_at": _iso(f.first_seen_at),
        "last_seen_at": _iso(f.last_seen_at),
    }


@router.get("/{project_id}/scans")
async def list_scans(
    project_id: str,
    limit: int = 20,
    user: UserContext = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    from db.models import RepoScan

    tenant_id = _parse_uuid(user.tenant_id)
    row = _load_project(db, project_id, tenant_id)
    rows = (
        db.query(RepoScan)
        .filter(RepoScan.tenant_id == tenant_id, RepoScan.project_id == row.id)
        .order_by(RepoScan.created_at.desc())
        .limit(min(max(limit, 1), 100))
        .all()
    )
    return build_response(data=[_scan_to_dict(s) for s in rows])


@router.get("/{project_id}/scans/{scan_id}")
async def get_scan(
    project_id: str,
    scan_id: str,
    user: UserContext = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    from db.models import RepoScan

    tenant_id = _parse_uuid(user.tenant_id)
    row = _load_project(db, project_id, tenant_id)
    scan = (
        db.query(RepoScan)
        .filter(
            RepoScan.tenant_id == tenant_id,
            RepoScan.project_id == row.id,
            RepoScan.id == _parse_uuid(scan_id),
        )
        .first()
    )
    if scan is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            detail={"code": "NOT_FOUND", "message": "Scan not found", "details": {}},
        )
    return build_response(data=_scan_to_dict(scan))


@router.post("/{project_id}/rescan")
async def rescan_project(
    project_id: str,
    user: UserContext = Depends(require_role("engineer")),
    db: Session = Depends(get_db),
):
    tenant_id = _parse_uuid(user.tenant_id)
    row = _load_project(db, project_id, tenant_id)
    if not row.repo_url:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={
                "code": "REPO_NOT_CONNECTED",
                "message": "Connect a repo before rescanning",
                "details": {},
            },
        )
    if not row.monitoring_enabled:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={
                "code": "MONITORING_PAUSED",
                "message": "Monitoring is paused; resume before rescanning.",
                "details": {},
            },
        )
    from apps.api.src.services.repo_scan_runner import queue_scan as _queue

    scan = _queue(
        db,
        tenant_id=tenant_id,
        project=row,
        trigger="manual",
        branch=row.default_branch or "main",
    )
    db.refresh(scan)
    _launch_scan_task(str(scan.id))
    try:
        write_audit_event(
            db,
            actor=f"user:{user.user_id}",
            tenant_id=tenant_id,
            action="repo.rescan_requested",
            after_state={"project_id": str(row.id), "scan_id": str(scan.id)},
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            500,
            detail={
                "code": "AUDIT_WRITE_FAILED",
                "message": "Rescan could not be recorded",
                "details": {},
            },
        ) from exc
    return build_response(data=_scan_to_dict(scan), status_code=201)


@router.post("/{project_id}/pause")
async def pause_monitoring(
    project_id: str,
    user: UserContext = Depends(require_role("engineer")),
    db: Session = Depends(get_db),
):
    tenant_id = _parse_uuid(user.tenant_id)
    row = _load_project(db, project_id, tenant_id)
    row.monitoring_enabled = False
    db.flush()
    try:
        write_audit_event(
            db,
            actor=f"user:{user.user_id}",
            tenant_id=tenant_id,
            action="repo.monitoring_paused",
            after_state={"project_id": str(row.id)},
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            500,
            detail={
                "code": "AUDIT_WRITE_FAILED",
                "message": "Pause could not be recorded",
                "details": {},
            },
        ) from exc
    db.refresh(row)
    return build_response(data=_project_to_dict(row))


@router.post("/{project_id}/resume")
async def resume_monitoring(
    project_id: str,
    user: UserContext = Depends(require_role("engineer")),
    db: Session = Depends(get_db),
):
    tenant_id = _parse_uuid(user.tenant_id)
    row = _load_project(db, project_id, tenant_id)
    row.monitoring_enabled = True
    row.last_error = None
    db.flush()
    try:
        write_audit_event(
            db,
            actor=f"user:{user.user_id}",
            tenant_id=tenant_id,
            action="repo.monitoring_resumed",
            after_state={"project_id": str(row.id)},
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            500,
            detail={
                "code": "AUDIT_WRITE_FAILED",
                "message": "Resume could not be recorded",
                "details": {},
            },
        ) from exc
    db.refresh(row)
    return build_response(data=_project_to_dict(row))


@router.get("/{project_id}/findings")
async def list_findings(
    project_id: str,
    severity: Optional[str] = None,
    category: Optional[str] = None,
    status_q: Optional[str] = Query(default=None, alias="status"),
    user: UserContext = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    from db.models import RepoFinding

    tenant_id = _parse_uuid(user.tenant_id)
    row = _load_project(db, project_id, tenant_id)
    q = db.query(RepoFinding).filter(
        RepoFinding.tenant_id == tenant_id, RepoFinding.project_id == row.id
    )
    if severity:
        q = q.filter(RepoFinding.severity == severity)
    if category:
        q = q.filter(RepoFinding.category == category)
    if status_q:
        q = q.filter(RepoFinding.status == status_q)
    rows = q.order_by(RepoFinding.last_seen_at.desc()).limit(200).all()
    return build_response(data=[_finding_to_dict(f) for f in rows])


@router.get("/{project_id}/monitoring")
async def monitoring_status(
    project_id: str,
    user: UserContext = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    from db.models import RepoScan, RepoFinding, Incident
    from sqlalchemy import func as _func

    tenant_id = _parse_uuid(user.tenant_id)
    row = _load_project(db, project_id, tenant_id)
    last_scan = (
        db.query(RepoScan)
        .filter(RepoScan.tenant_id == tenant_id, RepoScan.project_id == row.id)
        .order_by(RepoScan.created_at.desc())
        .first()
    )
    open_inc = (
        db.query(Incident)
        .filter(
            Incident.tenant_id == tenant_id,
            Incident.project_id == row.id,
            Incident.status.in_(["open", "investigating", "awaiting_approval"]),
        )
        .count()
    )
    sev_rows = (
        db.query(RepoFinding.severity, _func.count(RepoFinding.id))
        .filter(
            RepoFinding.tenant_id == tenant_id,
            RepoFinding.project_id == row.id,
            RepoFinding.status == "open",
        )
        .group_by(RepoFinding.severity)
        .all()
    )
    state = "not_configured"
    if not row.repo_url:
        state = "not_configured"
    elif not row.monitoring_enabled:
        state = "monitoring_paused"
    elif last_scan is None:
        state = "queued_for_scan"
    elif last_scan.status in ("queued", "in_progress"):
        state = (
            "scan_in_progress"
            if last_scan.status == "in_progress"
            else "queued_for_scan"
        )
    elif last_scan.status == "failed":
        state = "scan_failed"
    else:
        state = "monitoring_active"
    return build_response(
        data={
            "project_id": str(row.id),
            "state": state,
            "monitoring_enabled": bool(row.monitoring_enabled),
            "repo_url": row.repo_url,
            "default_branch": row.default_branch,
            "last_commit_sha": row.last_commit_sha,
            "last_scan": _scan_to_dict(last_scan) if last_scan else None,
            "last_error": row.last_error,
            "consecutive_failures": int(row.consecutive_failures or 0),
            "open_incidents": open_inc,
            "severity_breakdown": {sev: cnt for sev, cnt in sev_rows},
        }
    )


@router.post("/{project_id}/disconnect")
async def disconnect_repo(
    project_id: str,
    user: UserContext = Depends(require_role("engineer")),
    db: Session = Depends(get_db),
):
    """Disconnect the repository but keep scan history/findings for audit."""
    tenant_id = _parse_uuid(user.tenant_id)
    row = _load_project(db, project_id, tenant_id)
    before = {"repo_url": row.repo_url}
    row.repo_url = None
    row.monitoring_enabled = False
    row.last_error = None
    db.flush()
    try:
        write_audit_event(
            db,
            actor=f"user:{user.user_id}",
            tenant_id=tenant_id,
            action="project.repo_disconnected",
            before_state=before,
            after_state={"project_id": str(row.id)},
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            500,
            detail={
                "code": "AUDIT_WRITE_FAILED",
                "message": "Disconnect could not be recorded",
                "details": {},
            },
        ) from exc
    db.refresh(row)
    return build_response(data=_project_to_dict(row))
