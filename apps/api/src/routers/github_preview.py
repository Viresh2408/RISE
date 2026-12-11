"""GitHub File Preview Router.

Provides a lightweight endpoint for the dashboard to fetch live GitHub file
status for monitor-detected patterns.

``GET /github/file-preview?file_path=...&pattern_id=...``

Returns:
  - ``is_bug_present``: whether the anti-pattern is still in the current file
  - ``is_fixed``: whether the fix has already been applied
  - ``current_content_snippet``: the relevant lines from the live file
  - ``proposed_diff``: unified diff of the proposed automated fix
  - ``github_url``: direct link to the file on GitHub
  - ``file_sha``: current commit SHA for the file
"""

from __future__ import annotations

import difflib
import logging
import os
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.api.src.deps import get_db, require_role, UserContext
from apps.api.src.middleware.envelope import build_response

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/github", tags=["GitHub File Preview"])


def _resolve_preview_project(
    db: Session,
    tenant_id: uuid.UUID,
    incident_id: Optional[str],
    project_id: Optional[str],
):
    """Resolve the tenant-scoped project whose repository may be previewed.

    The caller must anchor the request to a project or incident; this endpoint
    never falls back to a globally-configured repo (that leaked another
    tenant's code and used a hardcoded owner/repo). Returns ``(project,
    incident)`` where ``project`` may be ``None``.
    """
    from db.models import Incident, Project

    incident = None
    if incident_id:
        try:
            iid = uuid.UUID(str(incident_id))
        except (ValueError, AttributeError, TypeError):
            raise HTTPException(status_code=400, detail="INVALID_INCIDENT_ID")
        incident = db.execute(
            select(Incident).where(
                Incident.tenant_id == tenant_id,
                Incident.id == iid,
            )
        ).scalars().first()
        if incident is None:
            raise HTTPException(status_code=404, detail="INCIDENT_NOT_FOUND")
        if incident.project_id:
            project = db.execute(
                select(Project).where(
                    Project.tenant_id == tenant_id,
                    Project.id == incident.project_id,
                )
            ).scalars().first()
            return project, incident

    if project_id:
        try:
            pid = uuid.UUID(str(project_id))
        except (ValueError, AttributeError, TypeError):
            raise HTTPException(status_code=400, detail="INVALID_PROJECT_ID")
        project = db.execute(
            select(Project).where(
                Project.tenant_id == tenant_id,
                Project.id == pid,
            )
        ).scalars().first()
        if project is None:
            raise HTTPException(status_code=404, detail="PROJECT_NOT_FOUND")
        return project, incident

    # Pre-project incidents carry no project_id. Fall back to the tenant's sole
    # project, mirroring the incident create/reinvestigate resolution.
    projects = db.execute(
        select(Project).where(Project.tenant_id == tenant_id)
    ).scalars().all()
    if len(projects) == 1:
        return projects[0], incident
    return None, incident


@router.get("/file-preview")
async def get_github_file_preview(
    file_path: str = Query(..., description="Repo-relative file path, e.g. apps/api/src/deps/redis.py"),
    pattern_id: Optional[str] = Query(None, description="Monitor pattern ID to evaluate"),
    incident_id: Optional[str] = Query(None, description="Incident anchoring the tenant-scoped project repo"),
    project_id: Optional[str] = Query(None, description="Project whose repository should be previewed"),
    user: UserContext = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    """Fetch the live GitHub file and evaluate it against the named monitor pattern.

    This is a READ-ONLY operation — nothing is written to GitHub.
    The response lets the dashboard show the operator:
      1. Whether the bug is still present in the current GitHub file
      2. The relevant buggy lines
      3. The exact diff that will be applied when they click Approve

    The repository is resolved from the tenant-scoped project (via
    ``incident_id``/``project_id``), never a global default.
    """
    clean_path = file_path.lstrip("/").replace("\\", "/")
    if not clean_path or ".." in clean_path.split("/"):
        return build_response(data={
            "file_path": clean_path,
            "github_url": None,
            "error": "invalid_file_path",
            "is_bug_present": None,
            "is_fixed": None,
            "current_content_snippet": None,
            "proposed_diff": None,
            "file_sha": None,
        })

    try:
        tenant_uuid = uuid.UUID(str(user.tenant_id))
    except (ValueError, AttributeError, TypeError):
        raise HTTPException(status_code=400, detail="INVALID_TENANT_CONTEXT")

    project, _incident = _resolve_preview_project(db, tenant_uuid, incident_id, project_id)

    if project is None or not (project.repo_url or "").strip():
        return build_response(data={
            "file_path": clean_path,
            "github_url": None,
            "error": "project_repository_not_configured",
            "is_bug_present": None,
            "is_fixed": None,
            "current_content_snippet": None,
            "proposed_diff": None,
            "file_sha": None,
        })

    from apps.api.src.services.repo_urls import RepoURLRejected, parse_repo_url

    try:
        parsed = parse_repo_url(project.repo_url)
    except RepoURLRejected as exc:
        return build_response(data={
            "file_path": clean_path,
            "github_url": None,
            "error": f"invalid_project_repository: {exc.code}",
            "is_bug_present": None,
            "is_fixed": None,
            "current_content_snippet": None,
            "proposed_diff": None,
            "file_sha": None,
        })

    owner, repo = parsed.owner, parsed.repo
    github_repo = f"{owner}/{repo}"
    ref = (project.default_branch or "main").strip() or "main"
    github_token = os.getenv("GITHUB_TOKEN") or os.getenv("GITHUB_READ_TOKEN", "")
    github_url = f"https://github.com/{owner}/{repo}/blob/{ref}/{clean_path}"

    # -- Fetch current file from GitHub ----------------------------------------
    file_result = None
    try:
        from apps.agents.src.nodes.github_file_fetcher import fetch_github_file_content
        file_result = fetch_github_file_content(
            clean_path,
            repo=github_repo,
            ref=ref,
            github_token=github_token,
            timeout_s=10.0,
        )
    except Exception as exc:
        logger.warning("[file-preview] Could not fetch %s: %s", clean_path, exc)

    if file_result is None:
        return build_response(data={
            "file_path": clean_path,
            "github_url": github_url,
            "error": "Could not fetch file from GitHub. Check GITHUB_TOKEN and file path.",
            "is_bug_present": None,
            "is_fixed": None,
            "current_content_snippet": None,
            "proposed_diff": None,
            "file_sha": None,
        })

    current_content = file_result.content
    file_sha = file_result.sha

    # -- Evaluate against known monitor patterns --------------------------------
    is_bug_present = None
    is_fixed = None
    matched_pattern = None

    try:
        from apps.api.src.services.github_monitor import _make_patterns
        patterns = _make_patterns()
        for p in patterns:
            if p.file_path != clean_path:
                continue
            if pattern_id and p.pattern_id != pattern_id:
                continue
            is_bug_present = p.detect(current_content)
            is_fixed = p.is_fixed(current_content)
            matched_pattern = p
            break
    except Exception as exc:
        logger.debug("[file-preview] Pattern eval error: %s", exc)

    # -- Extract the buggy snippet ---------------------------------------------
    current_content_snippet = None
    if matched_pattern:
        try:
            from apps.api.src.services.github_monitor import _extract_buggy_context
            current_content_snippet = _extract_buggy_context(current_content, matched_pattern)
        except Exception:
            pass

    # -- Compute proposed diff -------------------------------------------------
    proposed_diff = None
    if is_bug_present and not is_fixed and matched_pattern:
        try:
            from apps.api.src.services.github_service import apply_patch_to_text
            proposed_content = apply_patch_to_text(
                current_content, clean_path, matched_pattern.title
            )
            if proposed_content != current_content:
                before_lines = current_content.splitlines(keepends=True)
                after_lines = proposed_content.splitlines(keepends=True)
                diff_lines = list(
                    difflib.unified_diff(
                        before_lines,
                        after_lines,
                        fromfile=f"a/{clean_path}",
                        tofile=f"b/{clean_path}",
                        lineterm="",
                    )
                )
                proposed_diff = "\n".join(diff_lines)
        except Exception as exc:
            logger.debug("[file-preview] Diff compute error: %s", exc)

    return build_response(data={
        "file_path": clean_path,
        "github_url": github_url,
        "file_sha": file_sha,
        "ref": ref,
        "is_bug_present": is_bug_present,
        "is_fixed": is_fixed,
        "pattern_id": matched_pattern.pattern_id if matched_pattern else pattern_id,
        "pattern_title": matched_pattern.title if matched_pattern else None,
        "pattern_description": matched_pattern.description if matched_pattern else None,
        "current_content_snippet": current_content_snippet,
        "proposed_diff": proposed_diff,
    })
