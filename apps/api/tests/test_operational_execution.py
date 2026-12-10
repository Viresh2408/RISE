"""Approval-bearing execution of operational (non-code, non-simulated) actions.

Covers the canonical deployed execution path added for P0: a human-approved
operational action (e.g. ``restart_pod``) must execute through the Execution
Agent with a persisted approval anchor, a plan-hash re-verification, and honest
verification — never by fabricating a plan, and never by silently no-op'ing.

Fully offline: the Execution Agent dispatch and the Verification Agent are
stubbed, so no Redis, MCP server, or LLM is required.
"""

from datetime import datetime, timezone
import time
import uuid
from unittest.mock import AsyncMock

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from db.base import Base
from db.models import Approval, Incident, RemediationAction, Tenant, User
from mcp_client.hash import compute_action_plan_hash
from apps.agents.src.nodes.execution import coerce_action_plan
from apps.api.src.deps.db import get_db
from apps.api.src.deps.redis import get_redis_client
from apps.api.src.main import app

SECRET = "test-supabase-secret-rise-unit-tests"
ACTOR_ID = uuid.uuid5(uuid.NAMESPACE_URL, "operational-approver")


def _operational_plan(pod: str = "auth-1") -> dict:
    return {
        "action_type": "restart_pod",
        "action_steps": [{"tool": "restart_pod", "params": {"namespace": "staging", "pod_name": pod}}],
        "rollback_plan": [{"tool": "rollback_deployment", "params": {"deployment_name": "auth"}}],
        "plan_rationale": "Restart the unstable pod",
    }


def _canonical_hash(plan: dict) -> str:
    return compute_action_plan_hash(coerce_action_plan(plan))


@pytest.fixture
def store():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    tenant = uuid.uuid4()
    incident_id, action_id = uuid.uuid4(), uuid.uuid4()
    with sessions() as db:
        db.add(Tenant(id=tenant, name="owner"))
        db.flush()
        db.add(User(id=ACTOR_ID, tenant_id=tenant, email="ops@example.test", role="admin"))
        db.add(Incident(id=incident_id, tenant_id=tenant, title="Pod crashloop", status="investigating", severity="SEV2"))
        db.flush()
        db.add(RemediationAction(
            id=action_id, tenant_id=tenant, incident_id=incident_id,
            action_type="restart_pod", action_plan=_operational_plan(),
            risk_tier="high", status="pending_approval",
        ))
        db.commit()

    def database():
        with sessions() as db:
            yield db

    def redis():
        yield None

    previous = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = database
    app.dependency_overrides[get_redis_client] = redis
    yield sessions, tenant, incident_id, action_id
    app.dependency_overrides.clear()
    app.dependency_overrides.update(previous)
    engine.dispose()


def headers(tenant_id):
    token = jwt.encode({
        "sub": str(ACTOR_ID), "roles": ["admin"], "tenant_id": str(tenant_id),
        "exp": int(time.time()) + 300,
    }, SECRET, algorithm="HS256")
    return {"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid.uuid4())}


def _stub_execution(monkeypatch, *, captured=None, log_status="success"):
    async def fake_exec(state, *, db_session=None, **kwargs):
        if captured is not None:
            captured.update(state)
        total = len((state.get("action_plan") or {}).get("action_steps") or [])
        return {
            "execution_log": {"status": log_status, "steps_completed": total, "steps_total": total, "result": "ok"},
            "post_action_metrics": {"health_status": "200 OK", "error_rate": 0.0},
        }

    monkeypatch.setattr("apps.api.src.routers.actions.run_execution_agent", fake_exec)


def _stub_verification(monkeypatch, *, status="passed"):
    async def fake_verify(state, db=None, **kwargs):
        return {"verification_result": {"status": status, "checks": [], "recommendation": "close"}}

    monkeypatch.setattr("apps.agents.src.nodes.verification.run_verification_agent", fake_verify)


def test_approved_operational_action_executes_with_anchor(store, monkeypatch):
    sessions, owner, incident_id, action_id = store
    captured: dict = {}
    _stub_execution(monkeypatch, captured=captured)
    _stub_verification(monkeypatch)

    response = TestClient(app).post(
        f"/api/v1/incidents/{incident_id}/actions/{action_id}/approve", headers=headers(owner), json={}
    )

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["execution_status"] == "verified_success"
    assert data["action_type"] == "restart_pod"

    expected_hash = _canonical_hash(_operational_plan())
    assert captured["approved_plan_hash"] == expected_hash
    assert captured["require_approved_hash"] is True
    assert captured["human_approval"] == "approved"
    assert captured["environment"]

    with sessions() as db:
        anchor = db.execute(select(Approval).where(Approval.action_id == action_id)).scalars().one()
        assert anchor.plan_hash == expected_hash
        assert anchor.user_id == ACTOR_ID
        assert db.get(RemediationAction, action_id).status == "executed"
        inc = db.get(Incident, incident_id)
        assert inc.status == "resolved"
        assert inc.resolved_at is not None


def test_failed_verification_does_not_claim_success(store, monkeypatch):
    sessions, owner, incident_id, action_id = store
    _stub_execution(monkeypatch)
    _stub_verification(monkeypatch, status="inconclusive")

    response = TestClient(app).post(
        f"/api/v1/incidents/{incident_id}/actions/{action_id}/approve", headers=headers(owner), json={}
    )

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["execution_status"] == "failed"
    assert data["status"] == "requires_human"
    with sessions() as db:
        assert db.get(Incident, incident_id).status == "investigating"


def test_missing_action_plan_requires_manual_plan(store, monkeypatch):
    sessions, owner, incident_id, action_id = store
    with sessions() as db:
        db.get(RemediationAction, action_id).action_plan = {"action_type": "restart_pod", "action_steps": []}
        db.commit()
    execute = AsyncMock(side_effect=AssertionError("must not execute without a plan"))
    monkeypatch.setattr("apps.api.src.routers.actions.run_execution_agent", execute)

    response = TestClient(app).post(
        f"/api/v1/incidents/{incident_id}/actions/{action_id}/approve", headers=headers(owner), json={}
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "MANUAL_PLAN_REQUIRED"
    execute.assert_not_called()


def test_drifted_persisted_anchor_blocks_execution(store, monkeypatch):
    sessions, owner, incident_id, action_id = store
    with sessions() as db:
        db.add(Approval(
            tenant_id=owner, action_id=action_id, user_id=ACTOR_ID,
            decision="approved", plan_hash="deadbeefdeadbeef",
            idempotency_key="earlier-approval", request_hash="x",
            decided_at=datetime.now(timezone.utc),
        ))
        db.commit()
    execute = AsyncMock(side_effect=AssertionError("must not execute on anchor drift"))
    monkeypatch.setattr("apps.api.src.routers.actions.run_execution_agent", execute)

    response = TestClient(app).post(
        f"/api/v1/incidents/{incident_id}/actions/{action_id}/approve", headers=headers(owner), json={}
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "ACTION_PLAN_CHANGED"
    execute.assert_not_called()
