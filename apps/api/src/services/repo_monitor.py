"""Continuous repository monitoring: poll HEAD SHAs, queue scans, recover jobs.

- Polling fallback: every cycle, for each project with monitoring enabled and
  a repo_url, resolve the branch HEAD SHA via the GitHub API. A changed SHA
  queues a new scan (idempotent — in-flight scans are reused).
- Webhook fast path: :func:`handle_push_event` processes push payloads
  idempotently (delivery ID + commit SHA dedup via RepoScan rows).
- Recovery: on boot, rows stuck in ``in_progress`` return to ``queued`` so a
  restart never silently loses scans.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
from datetime import datetime, timezone, timedelta
from typing import Any, Optional

logger = logging.getLogger(__name__)

_MONITOR_ACTOR = "system:repo_monitor"
_PROCESSED_DELIVERIES: set[str] = set()
_MAX_DELIVERY_CACHE = 2000


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    """Normalize sqlite-naive datetimes to aware UTC for comparisons."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def recover_interrupted_scans(db: Any) -> int:
    """Return stuck in_progress scans to queued. Returns count recovered."""
    from db.models import RepoScan

    rows = db.query(RepoScan).filter(RepoScan.status == "in_progress").all()
    for row in rows:
        row.status = "queued"
        row.error = None
    if rows:
        db.commit()
        logger.info("repo_monitor: recovered %d interrupted scans", len(rows))
    return len(rows)


def _delivery_seen(delivery_id: str) -> bool:
    return delivery_id in _PROCESSED_DELIVERIES


def _remember_delivery(delivery_id: str) -> None:
    _PROCESSED_DELIVERIES.add(delivery_id)
    while len(_PROCESSED_DELIVERIES) > _MAX_DELIVERY_CACHE:
        _PROCESSED_DELIVERIES.pop()


def handle_push_event(
    db: Any, payload: dict[str, Any], delivery_id: Optional[str] = None
) -> dict[str, Any]:
    """Handle a GitHub push payload idempotently; queue scans for matches.

    Matches payload ``repository.full_name`` against stored project repo URLs.
    Returns ``{"queued": [...], "deduped": bool}``.
    """
    from sqlalchemy import select
    from db.models import Project, RepoScan
    from apps.api.src.services.repo_urls import repo_matches_url

    if delivery_id and _delivery_seen(delivery_id):
        return {"queued": [], "deduped": True}
    repo = (payload or {}).get("repository") or {}
    full_name = str(repo.get("full_name") or "").strip()
    head = str((payload or {}).get("after") or "").strip()
    ref = str((payload or {}).get("ref") or "")
    branch = ref.removeprefix("refs/heads/") if ref else ""
    if not full_name or not head or head.startswith("0000000"):
        # deletion / malformed — record nothing, ack honestly
        if delivery_id:
            _remember_delivery(delivery_id)
        return {"queued": [], "deduped": True, "ignored": True}
    projects = (
        db.execute(select(Project).where(Project.repo_url.is_not(None))).scalars().all()
    )
    queued: list[str] = []
    for project in projects:
        if not project.monitoring_enabled:
            continue
        if not repo_matches_url(full_name, project.repo_url or ""):
            continue
        if branch and project.default_branch and branch != project.default_branch:
            continue
        # Idempotency: same commit already scanned or queued → skip.
        dup = (
            db.query(RepoScan)
            .filter(
                RepoScan.project_id == project.id,
                RepoScan.commit_sha == head,
                RepoScan.status.in_(["queued", "in_progress", "completed"]),
            )
            .first()
        )
        if dup is not None:
            continue
        from apps.api.src.services.repo_scan_runner import queue_scan

        scan = queue_scan(
            db,
            tenant_id=project.tenant_id,
            project=project,
            trigger="webhook",
            branch=branch or project.default_branch or "main",
        )
        scan.commit_sha = head  # pin the pushed SHA as the target
        db.commit()
        queued.append(str(scan.id))
        _launch_scan(str(scan.id))
    if delivery_id:
        _remember_delivery(delivery_id)
    return {"queued": queued, "deduped": False}


def _launch_scan(scan_id: str) -> None:
    """Fire-and-forget background execution (never blocks the request)."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    from apps.api.src.services.repo_scan_runner import execute_scan

    loop.create_task(execute_scan(scan_id))


async def check_project_for_updates(db: Any, project: Any) -> Optional[Any]:
    """Poll one project's HEAD SHA; queue a scan when it changed."""
    from db.models import RepoScan
    from apps.api.src.services.repo_urls import parse_repo_url
    from apps.api.src.services.repo_scanner import validate_repo_access
    from apps.api.src.services.repo_scan_runner import queue_scan

    if not project.monitoring_enabled or not project.repo_url:
        return None
    try:
        parsed = parse_repo_url(project.repo_url)
    except Exception:
        return None
    branch = project.default_branch or "main"
    try:
        result = await validate_repo_access(parsed.owner, parsed.repo, branch)
    except Exception as exc:
        logger.debug("repo_monitor: HEAD check failed for %s: %s", project.id, exc)
        return None
    if not result.get("ok"):
        if result.get("code") in ("ACCESS_DENIED", "REPO_NOT_FOUND"):
            project.last_error = result.get("message", "")[:500]
            try:
                db.commit()
            except Exception:
                db.rollback()
        return None
    head = result.get("commit_sha")
    if not head or head == project.last_commit_sha:
        return None
    # Same SHA already queued/completed → skip (idempotent).
    dup = (
        db.query(RepoScan)
        .filter(
            RepoScan.project_id == project.id,
            RepoScan.commit_sha == head,
            RepoScan.status.in_(["queued", "in_progress", "completed"]),
        )
        .first()
    )
    if dup is not None:
        if project.last_commit_sha != head:
            project.last_commit_sha = head
            try:
                db.commit()
            except Exception:
                db.rollback()
        return None
    scan = queue_scan(
        db, tenant_id=project.tenant_id, project=project, trigger="poll", branch=branch
    )
    scan.commit_sha = head
    project.next_scan_at = _utcnow() + timedelta(
        seconds=int(os.getenv("REPO_MONITOR_INTERVAL_SECONDS", "300"))
    )
    db.commit()
    _launch_scan(str(scan.id))
    return scan


async def _run_repo_monitor_cycle() -> None:
    from sqlalchemy import select
    from db.models import Project
    from db.session import SessionLocal

    db = SessionLocal()
    try:
        try:
            recover_interrupted_scans(db)
        except Exception as exc:
            logger.debug("repo_monitor: recovery failed: %s", exc)
            try:
                db.rollback()
            except Exception:
                pass
        projects = (
            db.execute(
                select(Project).where(
                    Project.repo_url.is_not(None), Project.monitoring_enabled.is_(True)
                )
            )
            .scalars()
            .all()
        )
        # Concurrency cap: at most N HEAD checks at once.
        sem = asyncio.Semaphore(int(os.getenv("REPO_MONITOR_CONCURRENCY", "4")))
        backoff_until = _utcnow()

        async def _one(pid: Any) -> None:
            async with sem:
                pdb = SessionLocal()
                try:
                    prow = pdb.execute(
                        select(Project).where(Project.id == pid)
                    ).scalar_one_or_none()
                    if prow is None:
                        return
                    await check_project_for_updates(pdb, prow)
                except Exception as exc:
                    logger.debug("repo_monitor: project %s cycle failed: %s", pid, exc)
                finally:
                    pdb.close()

        # Stagger: skip projects whose next_scan_at is in the future. SQLite
        # stores datetimes naive while ``next_scan_at`` is intended aware UTC
        # (DateTime(timezone=True)); normalize before comparing.
        due = [
            p
            for p in projects
            if not p.next_scan_at
            or _as_utc(p.next_scan_at) <= backoff_until
        ]
        await asyncio.gather(*(_one(p.id) for p in due))
    finally:
        db.close()


async def run_repo_monitor_loop(interval_seconds: int = 300) -> None:
    """Long-running loop for the API lifespan (polling fallback)."""
    logger.info("[RepoMonitor] Starting (interval=%ds)", interval_seconds)
    await _run_repo_monitor_cycle()
    while True:
        try:
            await asyncio.sleep(interval_seconds)
            await _run_repo_monitor_cycle()
        except asyncio.CancelledError:
            logger.info("[RepoMonitor] Shutting down cleanly.")
            break
        except Exception as exc:
            logger.exception("[RepoMonitor] Unexpected error, will retry: %s", exc)


def delivery_fingerprint(payload_bytes: bytes) -> str:
    return hashlib.sha256(payload_bytes).hexdigest()[:32]
