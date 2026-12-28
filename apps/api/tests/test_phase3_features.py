"""Phase 3: tenant-scoped alert detail and cached, grounded insight narratives."""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from db.base import Base
from db.models import Alert, AlertRule, Project, RepoFinding, Tenant
from apps.api.src.deps import UserContext
from apps.api.src.routers.alerts import get_alert
from apps.api.src.routers.projects import get_project_narrative
from apps.api.src.services.project_insights import (
    InsightUnavailableError,
    NarrativeOutput,
    generate_project_insight,
)
from llm_gateway.exceptions import AllProvidersFailedError

TENANT = uuid.UUID("11111111-2222-3333-4444-555555555555")
OTHER = uuid.UUID("66666666-7777-8888-9999-aaaaaaaaaaaa")


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine)()
    session.add(Tenant(id=TENANT, name="t"))
    session.add(Tenant(id=OTHER, name="other"))
    session.commit()
    try:
        yield session
    finally:
        session.close()


def _project(db, tenant=TENANT, name="shop"):
    project = Project(
        id=uuid.uuid4(),
        tenant_id=tenant,
        name=name,
        environment="production",
        status="monitoring_active",
    )
    db.add(project)
    db.commit()
    return project


def _alert(db, project, tenant=TENANT, state="firing"):
    rule = AlertRule(
        id=uuid.uuid4(),
        tenant_id=tenant,
        project_id=project.id,
        metric="http_errors",
        comparator=">",
        threshold=5.0,
        duration_s=60,
        severity="SEV2",
        active=True,
    )
    alert = Alert(
        id=uuid.uuid4(),
        tenant_id=tenant,
        project_id=project.id,
        rule_id=rule.id,
        state=state,
    )
    db.add_all([rule, alert])
    db.commit()
    return alert, rule


def _body(response):
    return json.loads(response.body)


def _user(tenant=TENANT, roles=("engineer",)):
    return UserContext(user_id="user-1", roles=list(roles), tenant_id=str(tenant))


def test_alert_detail_is_tenant_scoped(db):
    project = _project(db)
    alert, rule = _alert(db, project)

    response = asyncio.run(get_alert(str(alert.id), _user(), db))
    data = _body(response)["data"]
    assert data["id"] == str(alert.id)
    assert data["project_name"] == "shop"
    assert data["rule"]["metric"] == "http_errors"
    assert data["rule"]["threshold"] == 5.0
    assert data["state"] == "firing"

    with pytest.raises(HTTPException) as exc:
        asyncio.run(get_alert(str(alert.id), _user(tenant=OTHER), db))
    assert exc.value.status_code == 404
    assert exc.value.detail["code"] == "NOT_FOUND"


def test_alert_detail_missing_is_404(db):
    with pytest.raises(HTTPException) as exc:
        asyncio.run(get_alert(str(uuid.uuid4()), _user(), db))
    assert exc.value.status_code == 404


class _Gateway:
    def __init__(self, narrative="One incident is open; no health snapshot exists."):
        self.narrative = narrative
        self.calls = 0

    async def call_structured(self, prompt, schema, db=None):
        self.calls += 1
        assert "FACTS (JSON)" in prompt
        return NarrativeOutput(
            narrative=self.narrative,
            observations=["One incident is open.", "No health snapshot exists."],
        )


class _FailingGateway:
    async def call_structured(self, prompt, schema, db=None):
        raise AllProvidersFailedError(["groq"])


def test_narrative_is_cached_by_input_hash(db):
    project = _project(db)
    gateway = _Gateway()

    first = asyncio.run(
        generate_project_insight(db, project, TENANT, gateway=gateway)
    )
    assert first["status"] == "generated"
    assert first["narrative"] == gateway.narrative
    assert first["observations"] == [
        "One incident is open.",
        "No health snapshot exists.",
    ]
    assert gateway.calls == 1

    second = asyncio.run(
        generate_project_insight(db, project, TENANT, gateway=gateway)
    )
    assert second["status"] == "cached"
    assert gateway.calls == 1

    third = asyncio.run(
        generate_project_insight(db, project, TENANT, gateway=gateway, force=True)
    )
    assert third["status"] == "generated"
    assert gateway.calls == 2


def test_narrative_history_makes_cached_row_stale(db):
    project = _project(db)
    asyncio.run(generate_project_insight(db, project, TENANT, gateway=_Gateway()))

    db.add(
        RepoFinding(
            id=uuid.uuid4(),
            tenant_id=TENANT,
            project_id=project.id,
            fingerprint="h" * 64,
            rule_id="osv:pypi/requests/CVE-2024-0001",
            category="dependency_vulnerability",
            severity="SEV2",
            title="CVE-2024-0001: requests 2.0.0",
            evidence={"scanner": "osv-scanner", "pkg": "requests",
                      "vuln_id": "CVE-2024-0001"},
            status="open",
        )
    )
    db.commit()

    response = asyncio.run(
        get_project_narrative(str(project.id), _user(roles=("viewer",)), db)
    )
    data = _body(response)["data"]
    assert data["status"] == "stale"
    assert data["stale"] is True
    assert data["narrative"] == "One incident is open; no health snapshot exists."


def test_no_narrative_returns_honest_none(db):
    project = _project(db)
    response = asyncio.run(
        get_project_narrative(str(project.id), _user(roles=("viewer",)), db)
    )
    data = _body(response)["data"]
    assert data == {
        "status": "none",
        "narrative": None,
        "observations": [],
        "input_hash": None,
        "generated_at": None,
        "stale": True,
    }


def test_llm_failure_raises_unavailable_and_writes_nothing(db):
    project = _project(db)
    with pytest.raises(InsightUnavailableError):
        asyncio.run(
            generate_project_insight(
                db, project, TENANT, gateway=_FailingGateway()
            )
        )
    response = asyncio.run(
        get_project_narrative(str(project.id), _user(roles=("viewer",)), db)
    )
    assert _body(response)["data"]["status"] == "none"
