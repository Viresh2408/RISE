"""ChatOps approval binding tests.

A Slack identity is bound to a RISE User and the button's action id + plan hash
are anchored to a persisted RemediationAction. Deployed decisions are delegated
to the same Approval path as the UI (ADR-005); unbound actors fail closed.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID


@compiles(JSONB, "sqlite")
def _jsonb_sqlite(element, compiler, **kw):
    return "JSON"


@compiles(PG_UUID, "sqlite")
def _uuid_sqlite(element, compiler, **kw):
    return "TEXT"


from db.base import Base
from db.models import (
    Approval,
    AuditEvent,
    Incident,
    IntegrationConfig,
    RemediationAction,
    Tenant,
    User,
)
from apps.api.src.deps.db import get_db
from apps.api.src.deps.redis import get_redis_client
from apps.api.src.services.ingestion.signature_verifier import (
    FakeVerifier,
    get_slack_verifier,
)
from apps.api.src.routers.webhooks import _delegate_slack_decision
from apps.agents.src.nodes.execution import coerce_action_plan
from apps.agents.src.services.slack_card import format_slack_approval_card
from apps.api.src.main import app
from mcp_client.hash import compute_action_plan_hash

engine = create_engine(
    "sqlite:///:memory:",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base.metadata.create_all(bind=engine)

TENANT_ID = uuid.UUID("11111111-2222-3333-4444-555555555555")
TEAM_ID = "T-RISE-TEST"
SLACK_USER_ID = "U-RISE-APPROVER"


class _RedisStub:
    def __init__(self) -> None:
        self._store: Dict[str, Any] = {}

    def get(self, key: str) -> Any:
        return self._store.get(key)

    def set(self, key: str, value: Any, *args: Any, **kwargs: Any) -> bool:
        self._store[key] = value
        return True

    def delete(self, *keys: str) -> int:
        removed = 0
        for key in keys:
            if key in self._store:
                del self._store[key]
                removed += 1
        return removed

    def setex(self, key: str, _ttl: int, value: Any) -> bool:
        self._store[key] = value
        return True

    def eval(self, *args: Any, **kwargs: Any) -> Any:
        return 1


redis_stub = _RedisStub()


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


def override_get_redis():
    yield redis_stub


@pytest.fixture(autouse=True)
def _overrides():
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_redis_client] = override_get_redis
    app.dependency_overrides[get_slack_verifier] = lambda: FakeVerifier()
    yield
    app.dependency_overrides.clear()


client = TestClient(app, raise_server_exceptions=False)


def _cleanup() -> None:
    with TestingSessionLocal() as db:
        db.query(Approval).delete()
        db.query(AuditEvent).delete()
        db.query(RemediationAction).delete()
        db.query(Incident).delete()
        db.query(IntegrationConfig).delete()
        db.query(User).delete()
        db.query(Tenant).delete()
        db.commit()


@pytest.fixture(autouse=True)
def _clean_db():
    _cleanup()
    yield
    _cleanup()


def _seed(
    *,
    role: str = "approver",
    with_user: bool = True,
    action_plan: Dict[str, Any] | None = None,
):
    plan = action_plan or {
        "action_type": "restart_pod",
        "action_steps": [{"tool": "restart_pod", "params": {"service": "auth"}}],
        "rollback_plan": [{"tool": "rollback", "params": {"service": "auth"}}],
        "plan_rationale": "Restart the failing service",
    }
    incident_id = uuid.uuid4()
    action_id = uuid.uuid4()
    user_id = uuid.uuid4()
    with TestingSessionLocal() as db:
        db.add(Tenant(id=TENANT_ID, name="RISE Test"))
        db.add(
            IntegrationConfig(
                tenant_id=TENANT_ID,
                type="slack",
                status="active",
                credential_ref=TEAM_ID,
                scopes={},
            )
        )
        if with_user:
            db.add(
                User(
                    id=user_id,
                    tenant_id=TENANT_ID,
                    email="slack-approver",
                    role=role,
                    slack_team_id=TEAM_ID,
                    slack_user_id=SLACK_USER_ID,
                )
            )
        db.add(
            Incident(
                id=incident_id,
                tenant_id=TENANT_ID,
                title="Auth latency",
                description="p99 latency spike",
                status="open",
                severity="SEV2",
            )
        )
        db.add(
            RemediationAction(
                id=action_id,
                tenant_id=TENANT_ID,
                incident_id=incident_id,
                action_type=plan.get("action_type", "restart_pod"),
                action_plan=plan,
                risk_tier="medium",
                status="pending_approval",
            )
        )
        db.commit()
    plan_hash = compute_action_plan_hash(coerce_action_plan(plan))
    return incident_id, action_id, user_id, plan_hash


def _payload(incident_id: uuid.UUID, action_id: uuid.UUID, plan_hash: str, decision: str):
    return {
        "type": "block_actions",
        "team": {"id": TEAM_ID},
        "user": {"id": SLACK_USER_ID},
        "actions": [
            {
                "action_id": f"{decision}_action",
                "value": f"{decision}:{incident_id}:{action_id}:{plan_hash}",
            }
        ],
    }


def test_bound_slack_reject_delegates_to_persisted_approval(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "staging")
    incident_id, action_id, user_id, plan_hash = _seed()

    resp = client.post(
        "/api/v1/webhooks/slack",
        json=_payload(incident_id, action_id, plan_hash, "reject"),
    )

    assert resp.status_code == 200
    assert resp.json()["data"]["status"] == "rejected"
    with TestingSessionLocal() as db:
        action = db.get(RemediationAction, action_id)
        approval = db.execute(
            select(Approval).where(Approval.action_id == action_id)
        ).scalar_one()
        assert action.status == "rejected"
        assert approval.decision == "rejected"
        assert approval.user_id == user_id
        assert approval.plan_hash == compute_action_plan_hash(action.action_plan)


def test_unbound_slack_actor_fails_closed_in_deployed_mode(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "staging")
    incident_id, action_id, _user_id, plan_hash = _seed(with_user=False)

    resp = client.post(
        "/api/v1/webhooks/slack",
        json=_payload(incident_id, action_id, plan_hash, "reject"),
    )

    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "CHATOPS_APPROVAL_UNAVAILABLE"
    with TestingSessionLocal() as db:
        assert db.get(RemediationAction, action_id).status == "pending_approval"


def test_bound_actor_without_approver_role_is_forbidden(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "staging")
    incident_id, action_id, _user_id, plan_hash = _seed(role="viewer")

    resp = client.post(
        "/api/v1/webhooks/slack",
        json=_payload(incident_id, action_id, plan_hash, "reject"),
    )

    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "FORBIDDEN"
    with TestingSessionLocal() as db:
        assert db.get(RemediationAction, action_id).status == "pending_approval"


def test_stale_plan_hash_is_rejected_before_delegation(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "staging")
    incident_id, action_id, _user_id, _plan_hash = _seed()
    stale_hash = "0" * 64
    payload = _payload(incident_id, action_id, stale_hash, "approve")

    with TestingSessionLocal() as db:
        with pytest.raises(Exception) as excinfo:
            asyncio.run(
                _delegate_slack_decision(
                    db=db,
                    redis_client=redis_stub,
                    payload=payload,
                    decision="approve",
                    incident_id=str(incident_id),
                    action_id_value=str(action_id),
                    plan_hash=stale_hash,
                )
            )

    assert getattr(excinfo.value, "status_code", None) == 409
    assert excinfo.value.detail["code"] == "ACTION_PLAN_CHANGED"


def test_card_embeds_action_and_plan_anchor():
    state = {
        "incident_id": "inc-123",
        "action_id": "act-456",
        "approved_plan_hash": "a" * 64,
        "action_plan": {
            "action_type": "code_fix_pr",
            "action_steps": [{"tool": "code_fix_pr", "params": {"file": "auth.py"}}],
            "rollback_plan": [{"tool": "revert_pr", "params": {}}],
        },
    }

    card = format_slack_approval_card(state)

    buttons = card["blocks"][4]["elements"]
    values = {b["action_id"]: b["value"] for b in buttons}
    expected = f"approve:inc-123:act-456:{'a' * 64}"
    assert values["approve_action"] == expected
    assert values["reject_action"] == expected.replace("approve:", "reject:", 1)
    assert card["action_id"] == "act-456"
    assert card["plan_hash"] == "a" * 64


def test_card_without_anchor_keeps_legacy_value():
    card = format_slack_approval_card(
        {
            "incident_id": "inc-123",
            "action_plan": {
                "action_type": "restart_pod",
                "action_steps": [],
                "rollback_plan": [],
            },
        }
    )

    buttons = card["blocks"][4]["elements"]
    assert buttons[0]["value"] == "approve:inc-123"
