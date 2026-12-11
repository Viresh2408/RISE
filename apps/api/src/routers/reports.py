"""Reports Router — Dynamic date-range telemetry calculations."""

from collections import defaultdict
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Dict, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import Approval, Incident, RemediationAction, Service
from schemas import AutonomyReportDTO, MttrReportDTO
from apps.api.src.deps import get_db, require_role, UserContext
from apps.api.src.middleware.envelope import build_response
from apps.api.src.services.incident_views import _parse_uuid

router = APIRouter(prefix="/reports", tags=["Reports & Analytics"])


def _parse_date(date_str: Optional[str], default_dt: datetime) -> datetime:
    if not date_str:
        return default_dt
    try:
        dt = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        try:
            dt = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            return dt
        except ValueError:
            return default_dt


def _to_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _resolved_with_durations(incidents: List[Incident]) -> List[tuple[Incident, float]]:
    """Return (incident, resolution_minutes) for genuinely resolved incidents.

    Only incidents that carry a resolved_at >= created_at participate; anything
    else is not evidence of a resolution and must not contribute to MTTR.
    """
    out: List[tuple[Incident, float]] = []
    for inc in incidents:
        if not inc.created_at or not inc.resolved_at:
            continue
        created = _to_utc(inc.created_at) or inc.created_at
        resolved = _to_utc(inc.resolved_at) or inc.resolved_at
        if resolved < created:
            continue
        out.append((inc, (resolved - created).total_seconds() / 60.0))
    return out


def _generate_mttr_trend(
    start_dt: datetime,
    end_dt: datetime,
    resolved: List[tuple[Incident, float]],
) -> List[Dict[str, Any]]:
    """Build up to 7 timeline points from real resolved incidents only.

    Buckets with no resolved incidents are omitted rather than filled with a
    simulated curve — an empty trend is an honest "no measurements" signal.
    """
    start_dt = _to_utc(start_dt) or start_dt
    end_dt = _to_utc(end_dt) or end_dt
    total_seconds = (end_dt - start_dt).total_seconds()
    if total_seconds <= 0:
        end_dt = datetime.now(timezone.utc)
        start_dt = end_dt - timedelta(days=30)
        total_seconds = 86400 * 30

    step_seconds = total_seconds / 6.0
    trend_points: List[Dict[str, Any]] = []

    for i in range(7):
        pt_dt = start_dt + timedelta(seconds=step_seconds * i)
        interval_start = pt_dt - timedelta(seconds=step_seconds / 2)
        interval_end = pt_dt + timedelta(seconds=step_seconds / 2)

        durations = [
            minutes
            for inc, minutes in resolved
            if inc.created_at
            and interval_start <= (_to_utc(inc.created_at) or inc.created_at) <= interval_end
        ]
        if not durations:
            continue
        avg_m = round(sum(durations) / len(durations), 1)
        trend_points.append(
            {"date": pt_dt.strftime("%Y-%m-%d"), "mttr_minutes": avg_m, "mttr": avg_m}
        )

    return trend_points


@router.get("/mttr")
async def get_mttr_report(
    from_date: Optional[str] = Query(None, alias="from"),
    to_date: Optional[str] = Query(None, alias="to"),
    service: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    user: UserContext = Depends(require_role("viewer")),
):
    now = datetime.now(timezone.utc)
    tenant_id = _parse_uuid(user.tenant_id)
    start_dt = _parse_date(from_date, now - timedelta(days=30))
    end_dt = _parse_date(to_date, now)

    # Query DB incidents matching date range
    try:
        stmt = select(Incident).where(Incident.tenant_id == tenant_id, Incident.created_at >= start_dt, Incident.created_at <= end_dt)
        incidents = list(db.scalars(stmt).all())
    except Exception:
        incidents = list(db.scalars(select(Incident).where(Incident.tenant_id == tenant_id)).all())
        incidents = [i for i in incidents if i.created_at and start_dt <= (_to_utc(i.created_at) or i.created_at) <= end_dt]

    if service:
        svc_stmt = select(Service).where(Service.tenant_id == tenant_id, Service.name.ilike(f"%{service}%"))
        matching_svc = db.scalars(svc_stmt).first()
        if matching_svc:
            incidents = [i for i in incidents if i.affected_service_id == matching_svc.id]
        else:
            incidents = []

    resolved = _resolved_with_durations(incidents)
    trend = _generate_mttr_trend(start_dt, end_dt, resolved)

    if resolved:
        overall_avg = round(sum(minutes for _, minutes in resolved) / len(resolved), 1)
    else:
        overall_avg = None

    reduction_pct = None
    if len(trend) >= 2:
        start_val = trend[0]["mttr_minutes"]
        end_val = trend[-1]["mttr_minutes"]
        if start_val > 0:
            reduction_pct = round(((start_val - end_val) / start_val) * 100.0, 1)

    # Per-service stats derived only from real resolved incidents.
    name_by_id: Dict[Any, str] = {}
    svc_ids = {inc.affected_service_id for inc, _ in resolved if inc.affected_service_id}
    if svc_ids:
        svc_rows = db.scalars(
            select(Service).where(Service.tenant_id == tenant_id, Service.id.in_(svc_ids))
        ).all()
        name_by_id = {s.id: s.name for s in svc_rows}
    by_service: Dict[str, List[float]] = defaultdict(list)
    for inc, minutes in resolved:
        name = name_by_id.get(inc.affected_service_id) if inc.affected_service_id else None
        by_service[name or "unattributed"].append(minutes)
    data_points = [
        {
            "service": service_name,
            "avg_minutes": round(sum(vals) / len(vals), 1),
            "incident_count": len(vals),
            "period": "selected_range",
        }
        for service_name, vals in sorted(by_service.items())
    ]

    mttr = MttrReportDTO(
        avg_mttr_minutes=overall_avg,
        overall_avg_minutes=overall_avg,
        reduction_pct=reduction_pct,
        trend=trend,
        data_points=data_points,
        has_data=bool(resolved),
    ).model_dump()
    return build_response(data=mttr)


@router.get("/autonomy")
async def get_autonomy_report(
    from_date: Optional[str] = Query(None, alias="from"),
    to_date: Optional[str] = Query(None, alias="to"),
    db: Session = Depends(get_db),
    user: UserContext = Depends(require_role("viewer")),
):
    now = datetime.now(timezone.utc)
    tenant_id = _parse_uuid(user.tenant_id)
    start_dt = _parse_date(from_date, now - timedelta(days=30))
    end_dt = _parse_date(to_date, now)

    # Query DB incidents matching date range
    try:
        stmt = select(Incident).where(Incident.tenant_id == tenant_id, Incident.created_at >= start_dt, Incident.created_at <= end_dt)
        incidents = list(db.scalars(stmt).all())
    except Exception:
        incidents = list(db.scalars(select(Incident).where(Incident.tenant_id == tenant_id)).all())
        incidents = [i for i in incidents if i.created_at and start_dt <= (_to_utc(i.created_at) or i.created_at) <= end_dt]

    total_count = len(incidents)
    sev_counts = {"SEV1": 0, "SEV2": 0, "SEV3": 0, "SEV4": 0}
    for inc in incidents:
        sev = (inc.severity or "SEV3").upper()
        if sev in sev_counts:
            sev_counts[sev] += 1
        else:
            sev_counts["SEV3"] += 1

    # Autonomy is measured from real remediation decisions, never invented:
    #  - human_approved: incident has an Approval decision == "approved"
    #  - human_rejected: incident has an Approval decision == "rejected"
    #  - auto_resolved: resolved/closed incident whose actions exist and carry
    #    no human decision at all (pure automated path)
    actions: List[RemediationAction] = []
    approvals: List[Approval] = []
    if incidents:
        incident_ids = [i.id for i in incidents]
        actions = list(db.scalars(
            select(RemediationAction).where(
                RemediationAction.tenant_id == tenant_id,
                RemediationAction.incident_id.in_(incident_ids),
            )
        ).all())
        action_ids = [a.id for a in actions]
        if action_ids:
            approvals = list(db.scalars(
                select(Approval)
                .where(Approval.tenant_id == tenant_id, Approval.action_id.in_(action_ids))
                .order_by(Approval.decided_at.asc())
            ).all())

    decision_by_action: Dict[Any, str] = {}
    for ap in approvals:
        decision_by_action[ap.action_id] = ap.decision
    incident_for_action = {a.id: a.incident_id for a in actions}
    actions_by_incident: Dict[Any, List[Any]] = defaultdict(list)
    for a in actions:
        actions_by_incident[a.incident_id].append(a.id)

    approved_ids: set = set()
    rejected_ids: set = set()
    for action_id, decision in decision_by_action.items():
        inc_id = incident_for_action.get(action_id)
        if inc_id is None:
            continue
        if decision == "approved":
            approved_ids.add(inc_id)
        elif decision == "rejected":
            rejected_ids.add(inc_id)

    auto_ids: set = set()
    for inc in incidents:
        if inc.status not in ("resolved", "closed"):
            continue
        action_ids_for_inc = actions_by_incident.get(inc.id, [])
        if not action_ids_for_inc:
            continue
        decisions = {decision_by_action.get(a) for a in action_ids_for_inc}
        if any(d in ("approved", "rejected", "modified") for d in decisions):
            continue
        auto_ids.add(inc.id)

    if total_count == 0 or not actions:
        # No incidents / no remediation history: report an explicit absence
        # instead of a plausible-looking breakdown.
        auto_resolved_pct = None
        human_approved_pct = None
        rejected_pct = None
        has_data = False
    else:
        auto_resolved_pct = round(len(auto_ids) / total_count * 100.0, 1)
        human_approved_pct = round(len(approved_ids) / total_count * 100.0, 1)
        rejected_pct = round(len(rejected_ids) / total_count * 100.0, 1)
        has_data = True

    autonomy = AutonomyReportDTO(
        auto_resolved_pct=auto_resolved_pct,
        human_approved_pct=human_approved_pct,
        rejected_pct=rejected_pct,
        human_rejected_pct=rejected_pct,
        total_incidents=total_count,
        by_severity=sev_counts,
        has_data=has_data,
    ).model_dump()
    return build_response(data=autonomy)
