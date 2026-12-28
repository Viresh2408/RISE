"""Grounded, cached project insight narratives.

The narrative is prose *about stored evidence only*. The cache key is a hash of
the exact facts sent to the model, so a row generated from older telemetry is
flagged stale rather than silently presented as current. If no provider is
available the caller gets an explicit unavailable error — never a fabricated
narrative.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import (
    Alert,
    HealthSnapshot,
    Incident,
    Project,
    ProjectInsight,
    RepoFinding,
)

from llm_gateway.exceptions import AllProvidersFailedError, StructuredOutputError
from llm_gateway.gateway import LLMGateway, call_structured
from pydantic import BaseModel, Field


class NarrativeOutput(BaseModel):
    narrative: str = Field(min_length=1, max_length=4000)
    observations: list[str] = Field(default_factory=list, max_length=20)


class InsightUnavailableError(RuntimeError):
    """The narrative could not be generated from a live model."""


_PROMPT_HEADER = """\
You are an AIOps analyst writing a short operational narrative for one project.

Use ONLY the facts in the JSON below. Do not invent causes, impacts, numbers,
timestamps, services, or people. If a data source is missing or unavailable,
say that plainly. Do not claim any remediation happened. Prefer neutral,
evidence-bound statements and list each concrete observation separately.

Return a JSON object matching this schema:
{"narrative": "string", "observations": ["string", "..."]}

FACTS (JSON):
"""


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, datetime) else value


def _counts_by(rows: list[Any], attr: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for row in rows:
        key = str(getattr(row, attr) or "unknown")
        out[key] = out.get(key, 0) + 1
    return dict(sorted(out.items()))


def build_insight_payload(
    db: Session, project: Project, tenant_id: uuid.UUID
) -> dict[str, Any]:
    incidents = (
        db.execute(
            select(Incident)
            .where(
                Incident.tenant_id == tenant_id,
                Incident.project_id == project.id,
            )
            .order_by(Incident.created_at.desc())
            .limit(50)
        )
        .scalars()
        .all()
    )
    alerts = (
        db.execute(
            select(Alert).where(
                Alert.tenant_id == tenant_id,
                Alert.project_id == project.id,
            )
        )
        .scalars()
        .all()
    )
    # Real scan output lives in RepoFinding; SecurityFinding has no writer.
    findings = (
        db.execute(
            select(RepoFinding).where(
                RepoFinding.tenant_id == tenant_id,
                RepoFinding.project_id == project.id,
                RepoFinding.status != "resolved",
            )
        )
        .scalars()
        .all()
    )
    health = db.execute(
        select(HealthSnapshot)
        .where(
            HealthSnapshot.tenant_id == tenant_id,
            HealthSnapshot.project_id == project.id,
        )
        .order_by(HealthSnapshot.captured_at.desc())
        .limit(1)
    ).scalar_one_or_none()

    data_gaps: list[str] = []
    if health is None:
        data_gaps.append("No health snapshot has been recorded.")
    elif health.status == "unavailable":
        data_gaps.append("The telemetry source reported unavailable on the latest snapshot.")
    if not alerts:
        data_gaps.append("No alert records exist for this project.")
    if not incidents:
        data_gaps.append("No incidents exist for this project.")
    if not findings:
        data_gaps.append("No security finding records exist for this project.")

    return {
        "project": {
            "name": project.name,
            "environment": project.environment,
            "status": project.status,
            "repo_connected": bool(project.repo_url),
            "monitoring_enabled": bool(project.monitoring_enabled),
            "last_scan_status": project.last_scan_status,
        },
        "health": (
            {
                "status": health.status,
                "summary": health.summary or {},
                "captured_at": _iso(health.captured_at),
            }
            if health is not None
            else None
        ),
        "incidents": {
            "total": len(incidents),
            "by_status": _counts_by(incidents, "status"),
            "by_severity": _counts_by(incidents, "severity"),
            "recent_titles": [i.title for i in incidents[:5]],
        },
        "alerts": {
            "total": len(alerts),
            "by_state": _counts_by(alerts, "state"),
        },
        "security_findings": {
            "total": len(findings),
            "by_severity": _counts_by(findings, "severity"),
        },
        "data_gaps": data_gaps,
    }


def insight_input_hash(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def get_cached_insight(
    db: Session, tenant_id: uuid.UUID, project_id: uuid.UUID
) -> Optional[ProjectInsight]:
    return db.execute(
        select(ProjectInsight).where(
            ProjectInsight.tenant_id == tenant_id,
            ProjectInsight.project_id == project_id,
        )
    ).scalar_one_or_none()


def serialize_insight(row: ProjectInsight, *, stale: bool, status: str) -> dict[str, Any]:
    observations = row.observations or {}
    items = observations.get("items") if isinstance(observations, dict) else observations
    return {
        "status": status,
        "narrative": row.narrative,
        "observations": items if isinstance(items, list) else [],
        "input_hash": row.input_hash,
        "generated_at": _iso(row.generated_at),
        "stale": stale,
    }


async def generate_project_insight(
    db: Session,
    project: Project,
    tenant_id: uuid.UUID,
    *,
    gateway: Optional[LLMGateway] = None,
    force: bool = False,
) -> dict[str, Any]:
    payload = build_insight_payload(db, project, tenant_id)
    current_hash = insight_input_hash(payload)

    cached = get_cached_insight(db, tenant_id, project.id)
    if cached is not None and not force and cached.input_hash == current_hash:
        return serialize_insight(cached, stale=False, status="cached")

    prompt = _PROMPT_HEADER + json.dumps(payload, sort_keys=True, indent=2, default=str)
    try:
        if gateway is not None:
            result = await gateway.call_structured(prompt, NarrativeOutput, db=db)
        else:
            result = await call_structured(prompt, NarrativeOutput, db=db)
    except (AllProvidersFailedError, StructuredOutputError, RuntimeError) as exc:
        raise InsightUnavailableError(
            "No configured LLM provider could produce a grounded narrative."
        ) from exc

    narrative = result.narrative.strip()
    if not narrative:
        raise InsightUnavailableError("The model returned an empty narrative.")

    now = datetime.now(timezone.utc)
    if cached is None:
        cached = ProjectInsight(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            project_id=project.id,
            input_hash=current_hash,
            narrative=narrative,
            observations={"items": result.observations},
            generated_at=now,
        )
        db.add(cached)
    else:
        cached.input_hash = current_hash
        cached.narrative = narrative
        cached.observations = {"items": result.observations}
        cached.generated_at = now
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(cached)
    return serialize_insight(cached, stale=False, status="generated")
