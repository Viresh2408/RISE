"""Repository scan execution: persist scans, findings, and incidents.

Flow per scan:
1. Mark RepoScan in_progress (durable job row).
2. Fetch real repo bytes via GitHub API (repo_scanner.fetch_repo_files).
3. Run builtin checks over real bytes; normalize with stable fingerprints.
4. Upsert RepoFinding rows (fingerprint-unique per project).
5. Create one Incident per genuinely new fingerprint; refresh last_seen on
   recurrence; mark disappeared findings pending_verification (never auto-resolve).
6. Update Project monitoring state; write hash-chained audit rows (fail-loud).
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

logger = logging.getLogger(__name__)

_SCAN_ACTOR = "system:repo_scanner"
_SCAN_LOCKS: dict[str, asyncio.Lock] = {}


def _scan_lock(project_id: str) -> asyncio.Lock:
    lock = _SCAN_LOCKS.get(project_id)
    if lock is None:
        lock = asyncio.Lock()
        _SCAN_LOCKS[project_id] = lock
    return lock


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _severity_rank(sev: str) -> int:
    return {"SEV1": 0, "SEV2": 1, "SEV3": 2, "SEV4": 3}.get((sev or "").upper(), 4)


def queue_scan(
    db: Any,
    *,
    tenant_id: Any,
    project: Any,
    trigger: str = "manual",
    branch: Optional[str] = None,
) -> Any:
    """Create a durable queued RepoScan row (idempotent vs in-flight scans).

    If a queued/in_progress scan already exists for the project, the existing
    row is returned instead of creating a duplicate.
    """
    from db.models import RepoScan

    existing = (
        db.query(RepoScan)
        .filter(
            RepoScan.tenant_id == tenant_id,
            RepoScan.project_id == project.id,
            RepoScan.status.in_(["queued", "in_progress"]),
        )
        .order_by(RepoScan.created_at.desc())
        .first()
    )
    if existing is not None:
        return existing
    row = RepoScan(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        project_id=project.id,
        trigger=trigger,
        status="queued",
        branch=(branch or project.default_branch or "main"),
    )
    db.add(row)
    db.flush()
    try:
        from apps.api.src.middleware.audit import write_audit_event

        write_audit_event(
            db,
            actor=_SCAN_ACTOR,
            tenant_id=tenant_id,
            action="repo.scan_queued",
            after_state={
                "project_id": str(project.id),
                "scan_id": str(row.id),
                "trigger": trigger,
            },
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.error("repo_scan_runner: audit write failed on queue: %s", exc)
        raise
    db.refresh(row)
    return row


async def execute_scan(
    scan_id: Any,
    *,
    files_override: Optional[dict[str, str]] = None,
    commit_override: Optional[str] = None,
) -> dict[str, Any]:
    """Execute one queued scan to completion. Safe to call from background tasks.

    ``files_override`` supplies in-memory {path: content} instead of hitting
    GitHub (used by tests/fixtures). Real deployments always fetch live bytes.
    """
    from sqlalchemy import select
    from db.session import SessionLocal
    from db.models import RepoScan, Project
    from apps.api.src.services.repo_urls import parse_repo_url
    from apps.api.src.services import repo_scanner as _scanner

    db = SessionLocal()
    try:
        try:
            scan_uuid = (
                scan_id if isinstance(scan_id, uuid.UUID) else uuid.UUID(str(scan_id))
            )
        except (ValueError, TypeError, AttributeError):
            return {"ok": False, "code": "SCAN_NOT_FOUND"}
        scan = db.execute(
            select(RepoScan).where(RepoScan.id == scan_uuid)
        ).scalar_one_or_none()
        if scan is None:
            return {"ok": False, "code": "SCAN_NOT_FOUND"}
        if scan.status not in ("queued", "in_progress"):
            return {
                "ok": True,
                "scan_id": str(scan.id),
                "status": scan.status,
                "deduped": True,
            }
        project = db.execute(
            select(Project).where(
                Project.id == scan.project_id, Project.tenant_id == scan.tenant_id
            )
        ).scalar_one_or_none()
        if project is None:
            scan.status = "failed"
            scan.error = "Project no longer exists."
            scan.finished_at = _utcnow()
            db.commit()
            return {"ok": False, "code": "PROJECT_NOT_FOUND"}
        lock = _scan_lock(str(project.id))
        if lock.locked():
            return {
                "ok": True,
                "scan_id": str(scan.id),
                "status": scan.status,
                "deduped": True,
            }
        async with lock:
            db.refresh(scan)
            if scan.status not in ("queued", "in_progress"):
                return {"ok": True, "scan_id": str(scan.id), "status": scan.status}
            scan.status = "in_progress"
            scan.started_at = _utcnow()
            scan.error = None
            db.commit()

            try:
                parsed = parse_repo_url(project.repo_url or "")
            except Exception as exc:
                code = getattr(exc, "code", "REPO_URL_INVALID")
                return _fail_scan(db, scan, project, code, str(exc))

            branch = scan.branch or project.default_branch or "main"
            if files_override is not None:
                files = dict(files_override)
                commit_sha = commit_override or project.last_commit_sha
                stats: dict[str, Any] = {"files_fetched": len(files), "fixture": True}
            else:
                try:
                    files, commit_sha, stats = await _scanner.fetch_repo_files(
                        parsed.owner, parsed.repo, branch
                    )
                except Exception as exc:
                    logger.warning("repo scan fetch failed for %s: %s", project.id, exc)
                    return _fail_scan(
                        db,
                        scan,
                        project,
                        "FETCH_FAILED",
                        f"Could not fetch repository contents: {exc}",
                    )
                if stats.get("error") == "access_denied":
                    project.last_error = "Repository access denied."
                    return _fail_scan(
                        db,
                        scan,
                        project,
                        "ACCESS_DENIED",
                        "Repository access was denied. Check visibility/permissions.",
                    )
                if stats.get("error") == "repo_or_branch_not_found":
                    return _fail_scan(
                        db,
                        scan,
                        project,
                        "REPO_NOT_FOUND",
                        "Repository or branch was not found.",
                    )
                if stats.get("error") == "rate_limited":
                    return _fail_scan(
                        db,
                        scan,
                        project,
                        "RATE_LIMITED",
                        "GitHub rate limit reached; retry later.",
                    )
            # Both passes are blocking work (CPU regex scan; external scanner
            # subprocesses with per-scanner timeouts up to RISE_SEC_SCAN_TIMEOUT_S,
            # default 300s). Running them inline would freeze the API event
            # loop for the duration — offload to threads so connect/poll/webhook
            # requests stay responsive while a scan runs.
            raw_findings = await asyncio.to_thread(_scanner.scan_local_files, files)
            external_findings, scanner_status = await asyncio.to_thread(
                _collect_external, files
            )
            raw_findings = list(raw_findings) + list(external_findings)
            return _finish_scan(
                db,
                scan,
                project,
                branch,
                commit_sha,
                files,
                raw_findings,
                stats,
                scanner_status=scanner_status,
            )
    finally:
        try:
            db.close()
        except Exception:
            pass


def _collect_external(files: dict[str, str]) -> tuple[list[Any], dict[str, Any]]:
    """Run external security scanners; never fails a scan by raising.

    Scanner subprocesses are treated as untrusted producers: their findings
    are plain data normalized here — shell-out values, stray HTML, or prompt
    text inside scanner output can never alter control flow.
    """
    try:
        from apps.api.src.services.security_scanners.collect import (
            collect_external_findings,
        )

        return collect_external_findings(files)
    except Exception as exc:
        logger.exception(
            "repo_scan_runner: external scanner collection failed: %s", exc
        )
        return [], {"collection_error": str(exc)[:300]}


def _fail_scan(
    db: Any, scan: Any, project: Any, code: str, message: str
) -> dict[str, Any]:
    from apps.api.src.middleware.audit import write_audit_event

    scan.status = "failed"
    scan.error = f"{code}: {message[:500]}"
    scan.finished_at = _utcnow()
    project.last_scan_status = "failed"
    project.last_scan_at = _utcnow()
    project.last_error = scan.error
    project.consecutive_failures = (project.consecutive_failures or 0) + 1
    db.flush()
    try:
        write_audit_event(
            db,
            actor=_SCAN_ACTOR,
            tenant_id=scan.tenant_id,
            action="repo.scan_failed",
            after_state={
                "project_id": str(project.id),
                "scan_id": str(scan.id),
                "code": code,
            },
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.error("repo_scan_runner: audit write failed on scan failure: %s", exc)
        scan.status = "failed"
        db.commit()
    return {"ok": False, "code": code, "message": message, "scan_id": str(scan.id)}


def _finish_scan(
    db: Any,
    scan: Any,
    project: Any,
    branch: str,
    commit_sha: Optional[str],
    files: dict[str, str],
    raw_findings: list[Any],
    stats: dict[str, Any],
    scanner_status: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    from db.models import RepoFinding
    from apps.api.src.middleware.audit import write_audit_event
    from apps.api.src.services.repo_scanner import fingerprint_for

    now = _utcnow()
    seen: set[str] = set()
    new_count = 0
    for raw in raw_findings:
        fp = fingerprint_for(str(project.id), raw.rule_id, raw.file_path or "")
        seen.add(fp)
        existing = (
            db.query(RepoFinding)
            .filter(
                RepoFinding.tenant_id == scan.tenant_id,
                RepoFinding.project_id == project.id,
                RepoFinding.fingerprint == fp,
            )
            .first()
        )
        if existing is None:
            finding = RepoFinding(
                id=uuid.uuid4(),
                tenant_id=scan.tenant_id,
                project_id=project.id,
                fingerprint=fp,
                rule_id=raw.rule_id,
                category=raw.category,
                severity=raw.severity,
                title=raw.title[:500],
                description=raw.description,
                file_path=raw.file_path,
                line_start=raw.line_start,
                line_end=raw.line_end,
                evidence={
                    **(raw.evidence or {}),
                    "commit_sha": commit_sha,
                    "branch": branch,
                    "scan_id": str(scan.id),
                },
                commit_sha=commit_sha,
                status="open",
                confidence=raw.confidence,
                remediation=raw.remediation,
                first_seen_at=now,
                last_seen_at=now,
            )
            db.add(finding)
            db.flush()
            incident = _create_incident_for_finding(db, scan, project, finding, raw)
            finding.incident_id = incident.id
            new_count += 1
        else:
            existing.last_seen_at = now
            existing.line_start = raw.line_start
            existing.line_end = raw.line_end
            existing.commit_sha = commit_sha or existing.commit_sha
            existing.evidence = {
                **(existing.evidence or {}),
                **(raw.evidence or {}),
                "commit_sha": commit_sha,
                "branch": branch,
                "scan_id": str(scan.id),
            }
            if existing.status in ("pending_verification", "resolved"):
                # Recurrence: reopen and note it on the linked incident.
                existing.status = "open"
                _comment_on_incident(
                    db,
                    scan,
                    existing,
                    "Finding observed again by repository scan; reopened.",
                )
    # Findings not seen in this scan → pending_verification (never auto-resolve).
    disappeared = (
        db.query(RepoFinding)
        .filter(
            RepoFinding.tenant_id == scan.tenant_id,
            RepoFinding.project_id == project.id,
            RepoFinding.status == "open",
        )
        .all()
    )
    pending_count = 0
    for row in disappeared:
        if row.fingerprint not in seen:
            row.status = "pending_verification"
            pending_count += 1
            _comment_on_incident(
                db,
                scan,
                row,
                "Finding no longer detected by repository scan; "
                "awaiting verification before resolution.",
            )
    scan.status = "completed"
    scan.commit_sha = commit_sha
    scan.findings_count = len(raw_findings)
    scan.new_findings_count = new_count
    if scanner_status:
        stats = {**(stats or {}), "scanner_status": scanner_status}
        try:
            from apps.api.src.services.security_scanners.collect import (
                scan_is_incomplete,
            )

            if scan_is_incomplete(scanner_status):
                # Honest incompleteness: some requested scanners could not
                # run. A clean "completed" must mean every scanner ran.
                scan.status = "incomplete"
        except Exception as exc:
            logger.warning("repo_scan_runner: incompleteness check failed: %s", exc)
    # Honest incompleteness on the fetch side too: a truncated tree, scan caps
    # hit, or blob HTTP failures mean some files were never scanned — a clean
    # "completed" would overstate coverage.
    _fetch_stats = stats or {}
    if (
        _fetch_stats.get("tree_truncated")
        or _fetch_stats.get("truncated_by_limit")
        or (_fetch_stats.get("blob_fetch_failures") or 0) > 0
    ):
        scan.status = "incomplete"
    scan.stats = {**(stats or {}), "pending_verification": pending_count}
    scan.finished_at = now
    project.last_scan_status = scan.status
    project.last_scan_at = now
    project.last_error = None
    project.consecutive_failures = 0
    if commit_sha:
        project.last_commit_sha = commit_sha
    if project.status == "onboarding":
        project.status = "monitoring"
    db.flush()
    try:
        write_audit_event(
            db,
            actor=_SCAN_ACTOR,
            tenant_id=scan.tenant_id,
            action="repo.scan_completed",
            after_state={
                "project_id": str(project.id),
                "scan_id": str(scan.id),
                "findings": len(raw_findings),
                "new_findings": new_count,
                "commit_sha": commit_sha,
            },
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.error("repo_scan_runner: audit write failed on completion: %s", exc)
        raise
    return {
        "ok": True,
        "scan_id": str(scan.id),
        "status": scan.status,  # completed | incomplete — never claim clean when a scanner failed
        "findings": len(raw_findings),
        "new_findings": new_count,
        "commit_sha": commit_sha,
    }


def _service_for_project(db: Any, scan: Any, project: Any) -> Any:
    from db.models import Service

    name = f"repo:{project.name}"
    svc = (
        db.query(Service)
        .filter(Service.tenant_id == scan.tenant_id, Service.name == name)
        .first()
    )
    if svc is None:
        svc = Service(
            tenant_id=scan.tenant_id,
            name=name,
            environment="repo",
            is_auto_created=True,
        )
        db.add(svc)
        db.flush()
    return svc


def _create_incident_for_finding(
    db: Any, scan: Any, project: Any, finding: Any, raw: Any
) -> Any:
    from db.models import Incident, IncidentEvent
    from apps.api.src.middleware.audit import write_audit_event

    svc = _service_for_project(db, scan, project)
    snippet = (raw.evidence or {}).get("snippet", "")
    incident = Incident(
        id=uuid.uuid4(),
        tenant_id=scan.tenant_id,
        project_id=project.id,
        title=finding.title[:255],
        description=(
            f"{finding.description or ''}\n\n"
            f"Source: repository scan {scan.id} "
            f"(rule {finding.rule_id}, {finding.file_path or 'unknown file'}"
            f"{f':{finding.line_start}' if finding.line_start else ''}, "
            f"commit {finding.commit_sha or 'unknown'}).\n"
            f"Evidence:\n{snippet[:2000]}"
        ),
        status="open",
        severity=finding.severity,
        affected_service_id=svc.id,
    )
    db.add(incident)
    db.flush()
    db.add(
        IncidentEvent(
            id=uuid.uuid4(),
            tenant_id=scan.tenant_id,
            incident_id=incident.id,
            source="repo_scan",
            raw_payload={
                "scan_id": str(scan.id),
                "finding_id": str(finding.id),
                "fingerprint": finding.fingerprint,
                "rule_id": finding.rule_id,
                "file_path": finding.file_path,
                "commit_sha": finding.commit_sha,
                "severity": finding.severity,
            },
        )
    )
    # Evidence-driven investigation seed (Feature G): a deterministic RootCause
    # row grounded ONLY in scanner output — no LLM explanation is claimed.
    # The agent pipeline (reinvestigate) can build on this evidence later.
    from db.models import RootCause, Evidence

    rc = RootCause(
        id=uuid.uuid4(),
        tenant_id=scan.tenant_id,
        incident_id=incident.id,
        cause_summary=(
            f"Scanner rule {finding.rule_id} matched in "
            f"{finding.file_path or 'unknown file'}"
            f"{f':{finding.line_start}' if finding.line_start else ''}: "
            f"{finding.title[:300]}"
        ),
        confidence=float(finding.confidence or 0.7),
    )
    db.add(rc)
    db.flush()
    db.add(
        Evidence(
            id=uuid.uuid4(),
            tenant_id=scan.tenant_id,
            root_cause_id=rc.id,
            type="repo_scan",
            reference=f"{finding.file_path or 'unknown'}@{finding.commit_sha or 'unknown'}",
            excerpt=snippet[:2000] or finding.description,
            commit_sha=finding.commit_sha,
            file_path=finding.file_path,
            line_start=finding.line_start,
            line_end=finding.line_end,
            fetched_at=_utcnow(),
        )
    )
    db.flush()
    write_audit_event(
        db,
        actor=_SCAN_ACTOR,
        tenant_id=scan.tenant_id,
        action="incident.created_by_repo_scan",
        after_state={
            "incident_id": str(incident.id),
            "project_id": str(project.id),
            "finding_id": str(finding.id),
            "fingerprint": finding.fingerprint,
        },
        incident_id=incident.id,
    )
    db.flush()
    return incident


def _comment_on_incident(db: Any, scan: Any, finding: Any, text: str) -> None:
    from db.models import Comment

    if not finding.incident_id:
        return
    try:
        db.add(
            Comment(
                tenant_id=scan.tenant_id,
                incident_id=finding.incident_id,
                user_id=None,
                text=f"[repo-scan {str(scan.id)[:8]}] {text}",
            )
        )
        db.flush()
    except Exception as exc:
        logger.debug("repo_scan_runner: comment write failed: %s", exc)
