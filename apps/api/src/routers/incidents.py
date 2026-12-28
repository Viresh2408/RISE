"""Incidents Router — real DB implementation.

Every state-changing endpoint (POST, PATCH, POST /comment) writes exactly
one audit_event row within the **same transaction** as the data mutation.
The pattern is:

  1. Start: session provided by Depends(get_db).
  2. Capture before_state if updating.
  3. Mutate ORM objects via db.add() / attribute assignment.
  4. db.flush() to assign server-generated IDs without committing.
  5. Call write_audit_event() — adds audit row to the open transaction.
  6. db.commit() — single commit covers data + audit atomically.
  7. db.refresh() to load server-side defaults (updated_at, etc.).

This guarantees: no code path mutates an incident without an audit row.
Grep test: every db.commit() call in this file is preceded by
write_audit_event() with no intervening exception handling that would
allow a commit to sneak through without an audit write.
"""

from __future__ import annotations

import base64
import difflib
import logging
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import (
    AgentRun,
    AgentStepResult,
    Comment,
    Evidence,
    ImpactAssessment,
    Incident,
    IncidentEvent,
    Project,
    RemediationAction,
    RootCause,
    Service,
    Tenant,
)
from schemas import (
    CommentCreateRequest,
    CommentDTO,
    EvidenceChainDTO,
    EvidenceDTO,
    IncidentCreateRequest,
    IncidentDetailDTO,
    IncidentDTO,
    IncidentUpdateRequest,
    ReinvestigateResponse,
)
from schemas.agent_state import compute_risk_score
from apps.api.src.deps import get_db, get_redis_client, require_role, UserContext
from apps.api.src.middleware.audit import write_audit_event
from apps.api.src.middleware.envelope import build_meta, build_response
from apps.api.src.services.ingestion.dlq import publish_event

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/incidents", tags=["Incidents"])

# ── Serialisation helpers ──────────────────────────────────────────────


def _build_github_fix_evidence(monitor_meta: dict) -> Optional[dict]:
    """Fetch the current (buggy) file from GitHub and compute the proposed fix diff.

    This is called when an incident was created by the GitHub monitor so that
    the incident detail page can show operators:
      1. The exact buggy code currently in GitHub  (before-state)
      2. The exact code change that will be applied on approval (unified diff)

    Nothing is written to GitHub — this is a pure read + compute operation.

    Returns a ``code_fix_snippet`` dict compatible with ``ActionPlanDTO`` or
    ``None`` if the file cannot be fetched.
    """
    file_path = monitor_meta.get("file_path", "")
    pattern_id = monitor_meta.get("pattern_id", "")
    if not file_path:
        return None

    github_token = os.getenv("GITHUB_TOKEN") or os.getenv("GITHUB_READ_TOKEN", "")
    github_repo = os.getenv("GITHUB_REPO", "Viresh2408/RISE")
    ref = os.getenv("GITHUB_MONITOR_REF", "main")
    owner_repo = github_repo.split("/", 1)
    owner = owner_repo[0] if len(owner_repo) == 2 else "Viresh2408"
    repo = owner_repo[1] if len(owner_repo) == 2 else "RISE"
    github_url = f"https://github.com/{owner}/{repo}/blob/{ref}/{file_path}"

    try:
        from apps.agents.src.nodes.github_file_fetcher import fetch_github_file_content
        file_result = fetch_github_file_content(
            file_path,
            repo=github_repo,
            ref=ref,
            github_token=github_token,
            timeout_s=8.0,
        )
    except Exception as exc:
        logger.debug("[get_incident] Could not fetch GitHub file %s: %s", file_path, exc)
        file_result = None

    current_content = file_result.content if file_result else monitor_meta.get("buggy_context", "")
    if not current_content:
        return None

    # Compute the proposed patch (what would be written on approval) using the
    # same logic as github_service.apply_patch_to_text — read-only, no writes.
    try:
        from apps.api.src.services.github_service import apply_patch_to_text
        incident_title = monitor_meta.get("title", file_path)
        proposed_content = apply_patch_to_text(current_content, file_path, incident_title)
    except Exception as exc:
        logger.debug("[get_incident] Could not compute proposed patch: %s", exc)
        proposed_content = current_content  # no diff available

    if proposed_content == current_content:
        # No change — pattern may already be fixed or patch logic had no match
        diff_text = "# No automated patch available for this pattern."
    else:
        # Generate a readable unified diff
        before_lines = current_content.splitlines(keepends=True)
        after_lines = proposed_content.splitlines(keepends=True)
        diff_lines = list(
            difflib.unified_diff(
                before_lines,
                after_lines,
                fromfile=f"a/{file_path}",
                tofile=f"b/{file_path}",
                lineterm="",
            )
        )
        diff_text = "\n".join(diff_lines) if diff_lines else "# Files are identical — no changes."

    # Determine approximate line range for the bug
    buggy_context = monitor_meta.get("buggy_context", "")
    lines_label = ""
    if buggy_context:
        first_line = buggy_context.splitlines()[0] if buggy_context.splitlines() else ""
        # Extract line number from "  42: code" format
        try:
            line_num = int(first_line.split(":")[0].strip())
            last_line_str = buggy_context.splitlines()[-1] if buggy_context.splitlines() else first_line
            last_num = int(last_line_str.split(":")[0].strip())
            lines_label = f"L{line_num}-L{last_num}"
        except (ValueError, IndexError):
            lines_label = "L1"

    return {
        "file": file_path,
        "github_url": f"{github_url}#{lines_label}" if lines_label else github_url,
        "lines": lines_label or "L1",
        "commit_id": file_result.sha[:10] if file_result and file_result.sha else "HEAD",
        "diff": diff_text,
        # Extra fields surfaced in the UI
        "is_monitor_detected": True,
        "pattern_id": pattern_id,
        "buggy_context": buggy_context,
        "current_sha": file_result.sha if file_result else None,
    }


def _incident_to_dict(incident: Incident) -> Dict[str, Any]:
    """Convert an Incident ORM row to an audit-safe dict (no lazy loads)."""
    return {
        "id": str(incident.id),
        "title": incident.title,
        "description": incident.description,
        "status": incident.status,
        "severity": incident.severity,
        "affected_service_id": str(incident.affected_service_id) if incident.affected_service_id else None,
        "created_at": incident.created_at.isoformat() if incident.created_at else None,
        "updated_at": incident.updated_at.isoformat() if incident.updated_at else None,
        "resolved_at": incident.resolved_at.isoformat() if incident.resolved_at else None,
    }


def _incident_to_dto(incident: Incident, service_name: Optional[str] = None) -> Dict[str, Any]:
    """Serialise an Incident ORM row to the IncidentDTO wire format."""
    return IncidentDTO(
        id=str(incident.id),
        title=incident.title,
        description=incident.description or "",
        severity=incident.severity,
        status=incident.status,
        affected_service=service_name or "",
        created_at=incident.created_at.isoformat(),
        updated_at=incident.updated_at.isoformat() if incident.updated_at else incident.created_at.isoformat(),
        resolution_note=None,
    ).model_dump()


def _resolve_service(
    db: Session,
    tenant_id: uuid.UUID,
    service_name: str,
) -> Service:
    """Look up a Service by name; auto-create with is_auto_created=True if absent.

    The caller must flush/commit after this call to persist new rows.
    """
    stmt = (
        select(Service)
        .where(Service.tenant_id == tenant_id)
        .where(Service.name == service_name)
        .limit(1)
    )
    svc = db.execute(stmt).scalar_one_or_none()
    if svc is None:
        svc = Service(
            tenant_id=tenant_id,
            name=service_name,
            environment="unknown",  # admin can correct via service management API
            is_auto_created=True,
        )
        db.add(svc)
        db.flush()  # assigns svc.id without committing
    return svc


def _resolve_project_for_incident(
    db: Session,
    tenant_id: uuid.UUID,
    svc: Service,
) -> Optional[uuid.UUID]:
    """Bind a manually created incident to a project, honestly.

    Prefer the service's project; otherwise adopt the tenant's sole project.
    A tenant with several projects (or none) yields ``None`` rather than
    guessing — the incident stays project-less and downstream validation treats
    it as the documented pre-project contract.
    """
    if svc.project_id is not None:
        return svc.project_id
    rows = db.execute(
        select(Project).where(Project.tenant_id == tenant_id)
    ).scalars().all()
    if len(rows) == 1:
        return rows[0].id
    return None


# ── Cursor helpers (opaque base64-encoded ISO timestamp) ──────────────────────

def _encode_cursor(dt: datetime) -> str:
    return base64.urlsafe_b64encode(dt.isoformat().encode()).decode()


def _decode_cursor(cursor: str) -> datetime:
    try:
        return datetime.fromisoformat(base64.urlsafe_b64decode(cursor).decode())
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "VALIDATION_ERROR", "message": f"Invalid cursor: {exc}", "details": {}},
        ) from exc


# ── Endpoints ─────────────────────────────────────────────────────────────────


@router.get("")
async def list_incidents(
    status_param: Optional[str] = Query(None, alias="status"),
    severity: Optional[str] = Query(None),
    service: Optional[str] = Query(None),
    project_id: Optional[str] = Query(None),
    from_date: Optional[str] = Query(None, alias="from"),
    to_date: Optional[str] = Query(None, alias="to"),
    cursor: Optional[str] = Query(None),
    limit: int = Query(50, le=100),
    user: UserContext = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    tenant_id = _parse_uuid(user.tenant_id)
    stmt = (
        select(Incident)
        .where(Incident.tenant_id == tenant_id)
        .order_by(Incident.created_at.desc())
    )

    # Project scope (WS-5 live wiring): filter to one tenant-owned project.
    # Unknown/foreign project -> honest empty list, never another tenant's rows.
    if project_id:
        from db.models import Project as _Project
        try:
            pid = uuid.UUID(str(project_id))
        except (ValueError, TypeError):
            pid = None
        prow = None
        if pid is not None:
            prow = db.execute(select(_Project).where(
                _Project.id == pid, _Project.tenant_id == tenant_id)).scalar_one_or_none()
        if prow is None:
            meta = build_meta(next_cursor=None)
            return build_response(data=[], meta=meta)
        stmt = stmt.where(Incident.project_id == pid)

    if status_param:
        stmt = stmt.where(Incident.status == status_param)
    if severity:
        stmt = stmt.where(Incident.severity == severity)
    if from_date:
        stmt = stmt.where(Incident.created_at >= from_date)
    if to_date:
        stmt = stmt.where(Incident.created_at <= to_date)
    if cursor:
        cursor_dt = _decode_cursor(cursor)
        stmt = stmt.where(Incident.created_at < cursor_dt)

    # Service name filter: join via affected_service_id
    if service:
        svc_stmt = select(Service.id).where(
            Service.tenant_id == tenant_id,
            Service.name == service,
        )
        svc_row = db.execute(svc_stmt).scalar_one_or_none()
        if svc_row:
            stmt = stmt.where(Incident.affected_service_id == svc_row)
        else:
            # Unknown service name → return empty list
            meta = build_meta(next_cursor=None)
            return build_response(data=[], meta=meta)

    stmt = stmt.limit(limit + 1)
    rows = db.execute(stmt).scalars().all()

    has_more = len(rows) > limit
    rows = rows[:limit]

    # Bulk-resolve service names
    svc_ids = {r.affected_service_id for r in rows if r.affected_service_id}
    svc_map: Dict[uuid.UUID, str] = {}
    if svc_ids:
        svc_rows = db.execute(
            select(Service).where(Service.id.in_(svc_ids))
        ).scalars().all()
        svc_map = {s.id: s.name for s in svc_rows}

    data = [_incident_to_dto(inc, svc_map.get(inc.affected_service_id)) for inc in rows]
    next_cursor = _encode_cursor(rows[-1].created_at) if has_more and rows else None
    meta = build_meta(next_cursor=next_cursor)
    return build_response(data=data, meta=meta)


def _parse_uuid(id_str: str) -> uuid.UUID:
    try:
        return uuid.UUID(id_str)
    except ValueError:
        return uuid.uuid5(uuid.NAMESPACE_DNS, id_str)


def _compute_confidence(incident_title: str, incident_desc: str, severity: str) -> float:
    """
    Derive a realistic confidence score by analysing the actual error signals
    present in the incident title and description.

    Scoring rules (additive, capped at 0.97):
      • Base score starts at 0.45 – agent found the incident, can see the alert.
      • +0.20  keyword match: contains a concrete error type
                              (OOM, pool exhausted, timeout, 5xx, latency spike, etc.)
      • +0.12  has a numeric quantity in the description (counts / percentages)
      • +0.08  severity is SEV1 or SEV2  → high-signal alert, more evidence gathered
      • +0.07  description mentions a specific file, line, or stack trace indicator
      • +0.05  description has multiple distinct error signals (≥2 keywords)
      • -0.10  severity is SEV4             → low-signal / soft alert
      • -0.05  title/desc only 1 word / very short (< 20 chars) → low info
    """
    title_lower = incident_title.lower()
    desc_lower = (incident_desc or "").lower()
    combined = title_lower + " " + desc_lower

    # --- Error-type keyword sets ---
    critical_keywords = {
        "oom", "oomkilled", "out of memory", "memory leak", "heap dump",
        "pool exhausted", "connection pool", "pool_exhausted",
        "503", "500", "timeout", "timed out",
        "latency", "latency spike", "p99",
        "database", "postgres", "redis",
        "exception", "panic", "crash", "segfault",
        "circuit breaker", "retry storm", "thundering herd",
        "pod restart", "restart", "backoff",
    }

    file_indicators = {"index.js", ".py", ".ts", "l42", "line ", "#l", "middleware", "cache"}

    # Count how many distinct critical keywords appear
    matched = [kw for kw in critical_keywords if kw in combined]
    n_matches = len(matched)

    # --- Base ---
    score = 0.45

    # +0.20 for any concrete error keyword
    if n_matches >= 1:
        score += 0.20

    # +0.05 for multiple distinct error signals
    if n_matches >= 2:
        score += 0.05

    # +0.12 if description contains a numeric quantity (e.g. "50%", "12 times", "503")
    import re
    if re.search(r'\d', combined):
        score += 0.12

    # +0.08 for SEV1/SEV2 – richer telemetry context available
    if severity in ("SEV1", "SEV2"):
        score += 0.08
    elif severity == "SEV4":
        score -= 0.10

    # +0.07 if a file/line reference is visible → code-level evidence available
    if any(ind in combined for ind in file_indicators):
        score += 0.07

    # -0.05 if the combined text is very short → little diagnostic info
    if len(combined.strip()) < 20:
        score -= 0.05

    return round(min(0.97, max(0.20, score)), 2)



@router.get("/{incident_id}")
async def get_incident(
    incident_id: str,
    user: UserContext = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    tenant_id = _parse_uuid(user.tenant_id)
    inc_uuid = _parse_uuid(incident_id)

    incident = None
    try:
        incident = db.execute(
            select(Incident).where(
                Incident.id == inc_uuid,
                Incident.tenant_id == tenant_id,
            )
        ).scalar_one_or_none()
    except Exception as exc:
        logger.warning("Failed querying incident %s: %s", incident_id, exc)

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "NOT_FOUND", "message": f"Incident {incident_id} not found", "details": {}},
        )

    # Resolve service name
    service_name = ""
    if incident.affected_service_id:
        svc = db.execute(
            select(Service).where(Service.id == incident.affected_service_id)
        ).scalar_one_or_none()
        service_name = svc.name if svc else ""

    # Build timeline from comments
    comments = db.execute(
        select(Comment)
        .where(Comment.incident_id == incident.id)
        .order_by(Comment.created_at.asc())
    ).scalars().all()

    timeline = [
        {
            "timestamp": c.created_at.isoformat(),
            "event": "comment",
            "text": c.text,
            "author": str(c.user_id) if c.user_id else "system",
        }
        for c in comments
    ]

    # Fetch Root Cause & Evidence
    rc_row = db.execute(
        select(RootCause).where(
            RootCause.tenant_id == tenant_id,
            RootCause.incident_id == incident.id,
        ).order_by(RootCause.created_at.desc())
    ).scalars().first()

    root_cause_data = None
    if rc_row:
        evidence_rows = db.execute(
            select(Evidence).where(
                Evidence.tenant_id == tenant_id,
                Evidence.root_cause_id == rc_row.id,
            )
        ).scalars().all()
        root_cause_data = {
            "cause": rc_row.cause_summary,
            "confidence": rc_row.confidence,
            "explanation": f"Automated AI Diagnosis: {rc_row.cause_summary}",
            "evidence": [
                {
                    "id": str(ev.id),
                    "source": ev.type,
                    "type": ev.type,
                    "description": ev.excerpt or ev.reference,
                    "commit_sha": ev.commit_sha,
                    "file_path": ev.file_path,
                    "line_start": ev.line_start,
                    "line_end": ev.line_end,
                    "fetched_at": ev.fetched_at.isoformat() if ev.fetched_at else None,
                }
                for ev in evidence_rows
            ],
            "similar_incidents": [],
        }
    else:
        # Fallback to AgentStepResult for THIS incident only. AgentStepResult has
        # no incident_id, so join through AgentRun; without it we could surface
        # another incident's root cause within the same tenant.
        step = db.execute(
            select(AgentStepResult)
            .join(AgentRun, AgentStepResult.agent_run_id == AgentRun.id)
            .where(
                AgentStepResult.tenant_id == tenant_id,
                AgentRun.tenant_id == tenant_id,
                AgentRun.incident_id == incident.id,
                AgentStepResult.agent_name.in_(["root_cause", "node_root_cause"]),
            ).order_by(AgentStepResult.created_at.desc())
        ).scalars().first()
        if step and isinstance(step.output, dict):
            out = step.output
            # Prefer DB-stored confidence but override if it is the default 0.85 placeholder
            stored_conf = out.get("confidence", None)
            if stored_conf is None or stored_conf == 0.85:
                stored_conf = _compute_confidence(
                    incident.title, incident.description or "", incident.severity
                )
            root_cause_data = {
                "cause": out.get("cause_summary") or incident.title,
                "confidence": stored_conf,
                "explanation": out.get("confidence_rationale") or incident.description or "Automated AI RCA completed.",
                "evidence": out.get("evidence") or [],
                "similar_incidents": [],
            }
        else:
            # Honest empty: no RCA has run yet. Never fabricate log/metric evidence.
            root_cause_data = {
                "cause": None,
                "confidence": None,
                "explanation": ("No automated root-cause analysis has run for this incident yet. "
                                "Request investigation to generate one."),
                "evidence": [],
                "similar_incidents": [],
            }

    # Fetch Impact Assessment
    ia_row = db.execute(
        select(ImpactAssessment).where(
            ImpactAssessment.tenant_id == tenant_id,
            ImpactAssessment.incident_id == incident.id,
        )
    ).scalars().first()

    impact_data = None
    if ia_row:
        blast_radius = list(ia_row.blast_radius_services.keys()) if isinstance(ia_row.blast_radius_services, dict) else [service_name]
        impact_data = {
            "blast_radius": blast_radius,
            "severity": ia_row.severity,
            "estimated_users_affected": ia_row.estimated_users_affected,
            "business_impact_notes": ia_row.business_impact_notes or "",
            # Use DB-stored score if it was computed (>0), otherwise re-derive it.
            # Re-derivation handles rows created before migration 0005.
            "risk_score": ia_row.risk_score if getattr(ia_row, "risk_score", 0) > 0 else compute_risk_score(
                blast_radius_services=blast_radius,
                severity=ia_row.severity,
                estimated_users_affected=ia_row.estimated_users_affected,
                confidence=float((root_cause_data or {}).get("confidence") or 0.5),
                correlated_events_count=len((root_cause_data or {}).get("evidence", [])),
                topology_missing=False,
            ),
        }
    else:
        # Honest empty: no impact assessment has run. Never fabricate blast radius
        # or user counts; the detail page renders an explicit "not computed" state.
        impact_data = None

    # Fetch Remediation Actions
    action_rows = db.execute(
        select(RemediationAction).where(
            RemediationAction.tenant_id == tenant_id,
            RemediationAction.incident_id == incident.id,
        ).order_by(RemediationAction.created_at.desc())
    ).scalars().all()

    actions_list = [
        {
            "id": str(act.id),
            "incident_id": str(act.incident_id),
            "name": act.action_type,
            "risk_tier": act.risk_tier,
            "status": act.status,
        }
        for act in action_rows
    ]
    # No real RemediationAction rows means no approvable action exists yet. Do not
    # invent a placeholder with a non-UUID id — approve/reject would 404 on it.



    # Construct Decision Data from actual recorded ActionPlan if available
    svc_label = service_name or "the affected service"

    # Compute confidence from real incident error signals
    decision_confidence = _compute_confidence(
        incident.title, incident.description or "", incident.severity
    )
    # If root_cause_data already has a DB-backed confidence, defer to it
    if root_cause_data and root_cause_data.get("confidence") is not None:
        try:
            decision_confidence = float(root_cause_data["confidence"])
        except (TypeError, ValueError):
            pass

    recorded_plan = None
    if action_rows and action_rows[0].action_plan:
        recorded_plan = action_rows[0].action_plan

    if recorded_plan and isinstance(recorded_plan, dict):
        raw_steps = recorded_plan.get("action_steps") or recorded_plan.get("steps") or []
        plan_steps = []
        for s in raw_steps:
            if isinstance(s, dict):
                tool = s.get("tool", "action")
                params = s.get("params", {})
                plan_steps.append(f"{tool}: {params}" if params else tool)
            else:
                plan_steps.append(str(s))

        plan_desc = recorded_plan.get("plan_rationale") or recorded_plan.get("description") or f"Automated Remediation: {svc_label}"
        plan_rollback = str(recorded_plan.get("rollback_plan")) if recorded_plan.get("rollback_plan") else None

        # code_fix_snippet is only present when it was generated from REAL file content
        # (grounded via github_file_fetcher). Never synthesised from incident text.
        plan_code_fix = recorded_plan.get("code_fix_snippet") or None

        # If the plan was escalated (requires_manual_plan=True) include the reason
        plan_fix_unavailable = recorded_plan.get("fix_unavailable_reason") or (
            recorded_plan.get("plan_rationale") if recorded_plan.get("requires_manual_plan") else None
        )
    else:
        plan_steps = [f"Investigate and remediate {svc_label} — no automated plan available"]
        plan_desc = f"No verified automated plan available for {svc_label}. Human investigation required."
        plan_rollback = None
        plan_code_fix = None
        plan_fix_unavailable = (
            "No automated action plan has been generated by the agent pipeline for this incident. "
            "Manual investigation required."
        )

    # ── GitHub Monitor: fetch live buggy code + proposed diff ─────────────────
    # If this incident was created by the GitHub monitor, we can fetch the
    # current (still-buggy) file from GitHub and generate the proposed fix diff
    # RIGHT NOW — without applying any changes. This lets the operator see
    # exactly what's wrong and what will change BEFORE they click Approve.
    monitor_meta = None
    try:
        from apps.api.src.services.github_monitor import extract_monitor_meta
        monitor_meta = extract_monitor_meta(incident.description or "")
    except Exception:
        pass

    if monitor_meta and not plan_code_fix:
        try:
            github_fix_evidence = _build_github_fix_evidence(monitor_meta)
            if github_fix_evidence:
                plan_code_fix = github_fix_evidence
                # Override the generic "no plan" message with a monitor-specific one
                if plan_fix_unavailable and "not been generated" in plan_fix_unavailable:
                    plan_fix_unavailable = None
                # Update action steps with human-readable description from monitor meta
                if plan_steps == [f"Investigate and remediate {svc_label} — no automated plan available"]:
                    plan_steps = [
                        f"Review the detected bug pattern in {monitor_meta.get('file_path', svc_label)}",
                        "Inspect the proposed code fix diff below",
                        "Click 'Approve & Push Fix' to commit the automated patch to GitHub and open a PR",
                        "Alternatively, click 'Customize' to modify the fix before approving",
                    ]
                if plan_desc.startswith("No verified automated plan"):
                    plan_desc = (
                        f"GitHub Monitor detected a code anti-pattern in "
                        f"`{monitor_meta.get('file_path', svc_label)}`. "
                        f"An automated fix patch has been computed and is ready for your review. "
                        f"Approve to commit the patch to GitHub and open a Pull Request."
                    )
        except Exception as exc:
            logger.debug("[get_incident] GitHub fix evidence build failed: %s", exc)

    recommended_action_payload: Dict[str, Any] = {
        "id": f"plan-{str(incident.id)[:8]}",
        "description": plan_desc,
        "steps": plan_steps,
    }
    if plan_rollback:
        recommended_action_payload["rollback_plan"] = plan_rollback
    if plan_code_fix:
        recommended_action_payload["code_fix_snippet"] = plan_code_fix
    if plan_fix_unavailable:
        recommended_action_payload["fix_unavailable_reason"] = plan_fix_unavailable

    decision_data = {
        "risk_tier": "high" if incident.severity == "SEV1" else ("medium" if incident.severity == "SEV2" else "low"),
        "confidence": decision_confidence,
        "requires_approval": incident.status != "resolved",
        "recommended_action": recommended_action_payload,
    }

    detail = IncidentDetailDTO(
        id=str(incident.id),
        title=incident.title,
        description=incident.description or "",
        severity=incident.severity,
        status=incident.status,
        affected_service=service_name,
        created_at=incident.created_at.isoformat(),
        updated_at=incident.updated_at.isoformat() if incident.updated_at else incident.created_at.isoformat(),
        timeline=timeline,
        root_cause=root_cause_data,
        impact=impact_data,
        actions=actions_list,
        approvals=[],
        decision=decision_data,
    ).model_dump()
    return build_response(data=detail)


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_incident(
    req: IncidentCreateRequest,
    user: UserContext = Depends(require_role("engineer")),
    db: Session = Depends(get_db),
):
    tenant_id = _parse_uuid(user.tenant_id)
    actor = f"user:{user.user_id}"

    # Lock the tenant record FOR UPDATE on PostgreSQL to serialize concurrent requests
    # and prevent FK ShareLock deadlocks before child inserts.
    if db.bind and db.bind.dialect.name != "sqlite":
        db.execute(select(Tenant.id).where(Tenant.id == tenant_id).with_for_update())

    # Resolve or auto-create the service (is_auto_created=True if new)
    svc = _resolve_service(db, tenant_id, req.affected_service)
    project_id = _resolve_project_for_incident(db, tenant_id, svc)

    incident = Incident(
        tenant_id=tenant_id,
        project_id=project_id,
        title=req.title,
        description=req.description,
        status="open",
        severity=req.severity,
        affected_service_id=svc.id,
    )
    if project_id is not None and svc.project_id is None:
        svc.project_id = project_id
    db.add(incident)
    db.flush()  # populates incident.id, incident.created_at, incident.updated_at

    after_state = _incident_to_dict(incident)

    # Audit write — same transaction, locks tenant row FOR UPDATE
    write_audit_event(
        db=db,
        actor=actor,
        tenant_id=tenant_id,
        action="incident.created",
        before_state=None,
        after_state=after_state,
        incident_id=incident.id,
    )

    db.commit()          # ← single commit: service row + incident + audit event
    db.refresh(incident)

    return build_response(
        data=_incident_to_dto(incident, svc.name),
        status_code=201,
    )


@router.post("/{incident_id}/reinvestigate", status_code=status.HTTP_202_ACCEPTED)
async def reinvestigate_incident(
    incident_id: str,
    user: UserContext = Depends(require_role("engineer")),
    db: Session = Depends(get_db),
    redis_client: Any = Depends(get_redis_client),
):
    tenant_id = _parse_uuid(user.tenant_id)
    inc_uuid = _parse_uuid(incident_id)
    actor = f"user:{user.user_id}"

    incident = db.execute(
        select(Incident).where(
            Incident.tenant_id == tenant_id,
            Incident.id == inc_uuid,
        )
    ).scalar_one_or_none()

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "NOT_FOUND", "message": f"Incident {incident_id} not found", "details": {}},
        )

    svc_name = ""
    if incident.affected_service_id:
        svc = db.execute(
            select(Service).where(
                Service.id == incident.affected_service_id,
                Service.tenant_id == tenant_id,
            )
        ).scalar_one_or_none()
        if svc is not None:
            svc_name = svc.name

    now = datetime.now(timezone.utc)
    event_id = uuid.uuid4()
    run_id = uuid.uuid4()

    event_row = IncidentEvent(
        id=event_id,
        tenant_id=tenant_id,
        incident_id=inc_uuid,
        source="manual",
        raw_payload={
            "trigger": "reinvestigate",
            "requested_by": user.user_id,
            "incident_id": str(inc_uuid),
        },
        occurred_at=now,
    )
    agent_run = AgentRun(
        id=run_id,
        tenant_id=tenant_id,
        incident_id=inc_uuid,
        trigger_type="manual_reinvestigate",
        status="queued",
        started_at=now,
    )
    db.add(event_row)
    db.add(agent_run)
    db.flush()

    write_audit_event(
        db,
        actor=actor,
        tenant_id=tenant_id,
        action="incident.reinvestigate_queued",
        incident_id=inc_uuid,
        after_state={
            "agent_run_id": str(run_id),
            "event_id": str(event_id),
            "trigger_type": "manual_reinvestigate",
            "status": "queued",
        },
    )
    db.commit()

    if redis_client is not None:
        publish_event(
            redis_client,
            event_id=str(event_id),
            incident_id=str(inc_uuid),
            tenant_id=str(tenant_id),
            project_id=str(incident.project_id) if incident.project_id else None,
            source="manual",
            event_type="reinvestigate",
            resource_id=svc_name or str(inc_uuid),
            severity_hint=incident.severity or "SEV2",
            agent_run_id=str(run_id),
        )

    res = ReinvestigateResponse(
        agent_run_id=str(run_id),
        status="queued",
    ).model_dump()
    return build_response(data=res, status_code=202)


@router.post("/{incident_id}/comment", status_code=status.HTTP_201_CREATED)
async def add_comment(
    incident_id: str,
    req: CommentCreateRequest,
    user: UserContext = Depends(require_role("engineer")),
    db: Session = Depends(get_db),
):
    tenant_id = _parse_uuid(user.tenant_id)
    actor = f"user:{user.user_id}"
    inc_uuid = _parse_uuid(incident_id)

    incident = db.execute(
        select(Incident).where(
            Incident.tenant_id == tenant_id,
            Incident.id == inc_uuid,
        )
    ).scalar_one_or_none()

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "NOT_FOUND", "message": f"Incident {incident_id} not found", "details": {}},
        )

    user_uuid = _parse_uuid(user.user_id)

    comment = Comment(
        tenant_id=tenant_id,
        incident_id=incident.id,
        user_id=user_uuid,
        text=req.text,
    )
    db.add(comment)
    db.flush()  # populates comment.id and comment.created_at

    write_audit_event(
        db=db,
        actor=actor,
        tenant_id=tenant_id,
        action="incident.comment_added",
        before_state=None,
        after_state={
            "comment_id": str(comment.id),
            "incident_id": str(incident.id),
            "text": comment.text,
        },
        incident_id=incident.id,
    )

    db.commit()
    db.refresh(comment)

    comment_dto = CommentDTO(
        id=str(comment.id),
        incident_id=str(comment.incident_id),
        text=comment.text,
        created_at=comment.created_at.isoformat(),
        author=user.user_id,
    ).model_dump()
    return build_response(data=comment_dto, status_code=201)


@router.patch("/{incident_id}")
async def patch_incident(
    incident_id: str,
    req: IncidentUpdateRequest,
    user: UserContext = Depends(require_role("approver")),
    db: Session = Depends(get_db),
):
    tenant_id = _parse_uuid(user.tenant_id)
    actor = f"user:{user.user_id}"
    inc_uuid = _parse_uuid(incident_id)

    incident = db.execute(
        select(Incident).where(
            Incident.tenant_id == tenant_id,
            Incident.id == inc_uuid,
        )
    ).scalar_one_or_none()

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "NOT_FOUND", "message": f"Incident {incident_id} not found", "details": {}},
        )

    before_state = _incident_to_dict(incident)

    # T1 guard: a manual status change must not bypass the verification
    # lifecycle. While a post-settle verification is pending the incident can
    # NOT be manually resolved (the lifecycle resolves it on a passing fresh
    # read, or routes it to manual review on exhaustion/failure — at which
    # point no pending row exists and this guard no longer applies). Audit
    # requirements are satisfied by the incident.updated event below.
    if req.status == "resolved":
        from apps.api.src.services.verification_lifecycle import pending_state_for_incident
        pending = pending_state_for_incident(db, incident)
        if pending is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "VERIFICATION_REQUIRED",
                    "message": "Manual resolution is blocked while post-settle "
                               "verification is pending for this incident; use "
                               "POST /verification/reverify or wait for the drain",
                    "details": {
                        "settle_deadline": (pending.settle_deadline.isoformat()
                                            if pending.settle_deadline else None),
                        "attempts": pending.attempts,
                    },
                },
            )

    # Apply permitted mutations
    if req.status:
        incident.status = req.status
        if req.status == "resolved":
            incident.resolved_at = datetime.now(timezone.utc)

    db.flush()  # trigger updated_at refresh via DB trigger; not yet committed

    after_state = _incident_to_dict(incident)

    write_audit_event(
        db=db,
        actor=actor,
        tenant_id=tenant_id,
        action="incident.updated",
        before_state=before_state,
        after_state=after_state,
        incident_id=incident.id,
    )

    db.commit()
    db.refresh(incident)

    # Resolve service name for DTO
    service_name = ""
    if incident.affected_service_id:
        svc = db.execute(
            select(Service).where(Service.id == incident.affected_service_id)
        ).scalar_one_or_none()
        service_name = svc.name if svc else ""

    updated = _incident_to_dto(incident, service_name)
    # Attach resolution_note from request body (not stored on Incident model)
    updated["resolution_note"] = req.resolution_note
    return build_response(data=updated)


@router.delete("/{incident_id}", status_code=status.HTTP_200_OK)
async def delete_incident(
    incident_id: str,
    user: UserContext = Depends(require_role("approver")),
    db: Session = Depends(get_db),
):
    tenant_id = _parse_uuid(user.tenant_id)
    actor = f"user:{user.user_id}"
    inc_uuid = _parse_uuid(incident_id)

    incident = db.execute(
        select(Incident).where(
            Incident.tenant_id == tenant_id,
            Incident.id == inc_uuid,
        )
    ).scalar_one_or_none()

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "NOT_FOUND", "message": f"Incident {incident_id} not found", "details": {}},
        )

    before_state = _incident_to_dict(incident)
    write_audit_event(
        db=db,
        actor=actor,
        tenant_id=tenant_id,
        action="incident.deleted",
        before_state=before_state,
        after_state=None,
        incident_id=incident.id,
    )
    db.delete(incident)
    db.commit()

    return build_response(data={"deleted": True, "incident_id": incident_id})


@router.get("/{incident_id}/evidence-chain")
async def get_evidence_chain(
    incident_id: str,
    user: UserContext = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    """Retrieve full, queryable evidence chain for an incident action plan.

    Gives frontend and auditing callers full provenance for:
      - Line-level file references with commit SHAs and fetch timestamps
      - Context Builder raw evidence record
      - Fix verification state (verified vs unavailable with reason)
    """
    tenant_id = _parse_uuid(user.tenant_id)
    inc_uuid = _parse_uuid(incident_id)

    incident = db.execute(
        select(Incident).where(
            Incident.tenant_id == tenant_id,
            Incident.id == inc_uuid,
        )
    ).scalar_one_or_none()

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "NOT_FOUND", "message": f"Incident {incident_id} not found", "details": {}},
        )

    # 1. Fetch Root Cause & Evidence
    rc_row = db.execute(
        select(RootCause).where(
            RootCause.tenant_id == tenant_id,
            RootCause.incident_id == incident.id,
        ).order_by(RootCause.created_at.desc())
    ).scalars().first()

    evidence_items = []
    if rc_row:
        ev_rows = db.execute(
            select(Evidence).where(
                Evidence.tenant_id == tenant_id,
                Evidence.root_cause_id == rc_row.id,
            )
        ).scalars().all()
        for ev in ev_rows:
            evidence_items.append(
                EvidenceDTO(
                    id=str(ev.id),
                    type=ev.type,
                    description=ev.excerpt or ev.reference,
                    source=ev.type,
                    commit_sha=ev.commit_sha,
                    file_path=ev.file_path,
                    line_start=ev.line_start,
                    line_end=ev.line_end,
                    fetched_at=ev.fetched_at.isoformat() if ev.fetched_at else None,
                )
            )

    # 2. Fetch this incident's Context Builder step & raw evidence record.
    # Join through AgentRun because AgentStepResult carries no incident_id.
    context_step = db.execute(
        select(AgentStepResult)
        .join(AgentRun, AgentStepResult.agent_run_id == AgentRun.id)
        .where(
            AgentStepResult.tenant_id == tenant_id,
            AgentRun.tenant_id == tenant_id,
            AgentRun.incident_id == incident.id,
            AgentStepResult.agent_name.in_(["context_builder", "node_context_builder"]),
        ).order_by(AgentStepResult.created_at.desc())
    ).scalars().first()

    raw_evidence_summary = None
    files_fetched = []
    slack_threads = []

    if context_step:
        if context_step.raw_evidence_record:
            raw_evidence_summary = context_step.raw_evidence_record
            sources = context_step.raw_evidence_record.get("sources", {})
            slack_info = sources.get("slack", {})
            slack_threads = slack_info.get("threads", [])
            gh_info = sources.get("github", {})
            file_contents = gh_info.get("file_contents", {})
            for p, fc in file_contents.items():
                if fc:
                    files_fetched.append({
                        "path": p,
                        "commit_sha": fc.get("commit_sha"),
                        "line_count": fc.get("line_count"),
                    })

    # 3. Check Remediation Actions for fix verification
    action_row = db.execute(
        select(RemediationAction).where(
            RemediationAction.tenant_id == tenant_id,
            RemediationAction.incident_id == incident.id,
        ).order_by(RemediationAction.created_at.desc())
    ).scalars().first()

    fix_verified = False
    fix_unavailable_reason = None
    if action_row and action_row.action_plan:
        plan = action_row.action_plan
        if plan.get("code_fix_snippet") and not plan.get("requires_manual_plan"):
            fix_verified = True
        else:
            fix_unavailable_reason = plan.get("fix_unavailable_reason") or plan.get("plan_rationale")
    else:
        fix_unavailable_reason = "No automated action plan generated for this incident."

    chain = EvidenceChainDTO(
        incident_id=incident_id,
        root_cause_summary=rc_row.cause_summary if rc_row else None,
        confidence=rc_row.confidence if rc_row else None,
        evidence_items=evidence_items,
        raw_evidence_summary=raw_evidence_summary,
        files_fetched=files_fetched,
        slack_threads=slack_threads,
        fix_verified=fix_verified,
        fix_unavailable_reason=fix_unavailable_reason,
    )
    return build_response(data=chain.model_dump())


@router.get("/{incident_id}/report")
async def get_incident_report(
    incident_id: str,
    format: str = Query("pdf", description="Report format: pdf, md, markdown, or json"),
    user: UserContext = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    """Generate and download an incident report deterministically from stored DB records.

    Zero LLM re-derivation at display time — guarantees 100% audit accuracy to the real record.
    Supports PDF (?format=pdf), Markdown (?format=md or ?format=markdown), and JSON (?format=json).
    """
    from apps.api.src.services.report_generator import (
        build_incident_report_data,
        generate_markdown_report,
        generate_pdf_report,
    )

    tenant_id = _parse_uuid(user.tenant_id)
    inc_uuid = _parse_uuid(incident_id)

    report_data = build_incident_report_data(
        db=db,
        tenant_id=tenant_id,
        incident_uuid=inc_uuid,
    )

    if not report_data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "NOT_FOUND", "message": f"Incident {incident_id} not found", "details": {}},
        )

    fmt = format.lower().strip()
    safe_title = incident_id

    if fmt in ("md", "markdown"):
        md_content = generate_markdown_report(report_data)
        return Response(
            content=md_content,
            media_type="text/markdown",
            headers={
                "Content-Disposition": f'attachment; filename="incident-report-{safe_title}.md"',
            },
        )
    elif fmt == "json":
        return build_response(data=report_data)
    else:
        # Default: PDF
        pdf_bytes = generate_pdf_report(report_data)
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="incident-report-{safe_title}.pdf"',
            },
        )


