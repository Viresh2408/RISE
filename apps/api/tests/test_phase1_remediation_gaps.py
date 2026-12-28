"""Phase 1 remediation-gap tests:
1. POST /incidents/{id}/reinvestigate persists IncidentEvent + AgentRun + AuditEvent and publishes to stream:events.
2. /integrations persists per-tenant state in IntegrationConfig with audit events, OAuth redirect, secret-prefix rejection, and deployed fail-closed behavior.
3. send_secondary_channel_escalation dispatches to webhook / PagerDuty when configured and degrades gracefully on transport errors.
"""

from __future__ import annotations

import os
import time
import uuid
from unittest.mock import MagicMock, patch

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

@compiles(JSONB, "sqlite")
def _visit_jsonb(element, compiler, **kw):
    return "JSON"


@compiles(PG_UUID, "sqlite")
def _visit_uuid(element, compiler, **kw):
    return "TEXT"


TEST_JWT_SECRET = "test-supabase-secret-rise-unit-tests"
os.environ["SUPABASE_JWT_SECRET"] = TEST_JWT_SECRET
os.environ["RISE_TEST_MODE"] = "0"
os.environ["ENVIRONMENT"] = "test"

from db.base import Base
from db.models import AgentRun, AuditEvent, Incident, IncidentEvent, IntegrationConfig, Service, Tenant, User
from apps.api.src.deps.db import get_db
from apps.api.src.deps.redis import get_redis_client
from apps.api.src.main import app


engine = create_engine(
    "sqlite:///:memory:",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

TENANT_A = uuid.UUID("11111111-1111-1111-1111-111111111111")
TENANT_B = uuid.UUID("22222222-2222-2222-2222-222222222222")
USER_A = uuid.UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
USER_B = uuid.UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")


def _token(role: str, tenant_id: uuid.UUID, user_id: uuid.UUID) -> str:
    return jwt.encode(
        {
            "sub": str(user_id),
            "roles": [role],
            "tenant_id": str(tenant_id),
            "exp": int(time.mktime((2099, 1, 1, 0, 0, 0, 0, 0, 0))),
        },
        TEST_JWT_SECRET,
        algorithm="HS256",
    )


@pytest.fixture()
def phase1_client():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = TestingSessionLocal()
    db.add_all([
        Tenant(id=TENANT_A, name="Tenant A"),
        Tenant(id=TENANT_B, name="Tenant B"),
        User(id=USER_A, tenant_id=TENANT_A, email="a@test.local", role="admin"),
        User(id=USER_B, tenant_id=TENANT_B, email="b@test.local", role="admin"),
    ])
    db.commit()
    db.close()

    redis_mock = MagicMock()
    redis_mock.get.return_value = None
    redis_mock.set.return_value = True
    redis_mock.xadd.return_value = b"1-0"

    def _override_db():
        s = TestingSessionLocal()
        try:
            yield s
        finally:
            s.close()

    def _override_redis():
        yield redis_mock

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_redis_client] = _override_redis
    client = TestClient(app, raise_server_exceptions=True)
    yield client, redis_mock
    app.dependency_overrides.clear()


def test_reinvestigate_persists_run_event_audit_and_publishes_stream(phase1_client):
    client, redis_mock = phase1_client
    db = TestingSessionLocal()
    svc = Service(id=uuid.uuid4(), tenant_id=TENANT_A, name="payments-api", environment="production")
    inc = Incident(
        id=uuid.uuid4(),
        tenant_id=TENANT_A,
        title="High 5xx",
        description="5xx spike",
        severity="SEV1",
        status="open",
        affected_service_id=svc.id,
    )
    db.add_all([svc, inc])
    db.commit()
    inc_id = str(inc.id)
    db.close()

    headers = {"Authorization": f"Bearer {_token('engineer', TENANT_A, USER_A)}"}
    resp = client.post(f"/api/v1/incidents/{inc_id}/reinvestigate", headers=headers)
    assert resp.status_code == 202
    data = resp.json()["data"]
    assert data["status"] == "queued"
    run_id = uuid.UUID(data["agent_run_id"])

    db = TestingSessionLocal()
    run_row = db.execute(select(AgentRun).where(AgentRun.id == run_id)).scalar_one()
    assert run_row.trigger_type == "manual_reinvestigate"
    assert run_row.status == "queued"

    event_row = db.execute(select(IncidentEvent).where(IncidentEvent.incident_id == inc.id)).scalar_one()
    assert event_row.source == "manual"
    assert event_row.raw_payload["trigger"] == "reinvestigate"

    audit_row = db.execute(
        select(AuditEvent).where(
            AuditEvent.incident_id == inc.id,
            AuditEvent.action == "incident.reinvestigate_queued",
        )
    ).scalar_one()
    assert audit_row.after_state["agent_run_id"] == str(run_id)
    db.close()

    assert redis_mock.xadd.called
    stream_name, entry = redis_mock.xadd.call_args[0]
    assert stream_name == "stream:events"
    assert entry["incident_id"] == inc_id
    assert entry["event_id"] == str(event_row.id)
    assert entry["agent_run_id"] == str(run_id)
    assert entry["resource_id"] == "payments-api"

    # Cross-tenant isolation: Tenant B cannot reinvestigate Tenant A's incident
    other_headers = {"Authorization": f"Bearer {_token('engineer', TENANT_B, USER_B)}"}
    resp_other = client.post(f"/api/v1/incidents/{inc_id}/reinvestigate", headers=other_headers)
    assert resp_other.status_code == 404


def test_integrations_db_persisted_and_tenant_scoped(phase1_client):
    client, _ = phase1_client
    headers_a = {"Authorization": f"Bearer {_token('admin', TENANT_A, USER_A)}"}
    headers_b = {"Authorization": f"Bearer {_token('admin', TENANT_B, USER_B)}"}

    # Starts disconnected for both tenants (no hardcoded in-memory state)
    r_init = client.get("/api/v1/integrations", headers=headers_a)
    assert r_init.status_code == 200
    items_a = {item["type"]: item for item in r_init.json()["data"]}
    assert items_a["github"]["status"] == "disconnected"

    # Raw secret tokens are rejected as credential_ref
    r_bad = client.post(
        "/api/v1/integrations/github/connect",
        headers=headers_a,
        json={"credential_ref": "ghp_secret_should_never_be_stored"},
    )
    assert r_bad.status_code == 422

    # Connect github for Tenant A with explicit org identifier
    r_conn = client.post(
        "/api/v1/integrations/github/connect",
        headers=headers_a,
        json={"credential_ref": "acme-org"},
    )
    assert r_conn.status_code == 200
    assert r_conn.json()["data"]["success"] is True

    # Persisted in DB and visible to Tenant A, still disconnected for Tenant B
    r_a = client.get("/api/v1/integrations", headers=headers_a)
    assert {i["type"]: i for i in r_a.json()["data"]}["github"]["status"] == "connected"

    r_b = client.get("/api/v1/integrations", headers=headers_b)
    assert {i["type"]: i for i in r_b.json()["data"]}["github"]["status"] == "disconnected"

    db = TestingSessionLocal()
    row = db.execute(
        select(IntegrationConfig).where(
            IntegrationConfig.tenant_id == TENANT_A,
            IntegrationConfig.type == "github",
        )
    ).scalar_one()
    assert row.credential_ref == "acme-org"
    assert row.status == "connected"
    db.close()

    # Disconnect persists and writes audit event
    r_del = client.delete("/api/v1/integrations/github", headers=headers_a)
    assert r_del.status_code == 200
    r_after = client.get("/api/v1/integrations", headers=headers_a)
    assert {i["type"]: i for i in r_after.json()["data"]}["github"]["status"] == "disconnected"

    db = TestingSessionLocal()
    actions = [
        a.action
        for a in db.execute(select(AuditEvent).where(AuditEvent.tenant_id == TENANT_A)).scalars().all()
    ]
    assert "integration.connected" in actions
    assert "integration.disconnected" in actions
    db.close()


def test_integrations_oauth_redirect_and_prod_fail_closed(phase1_client, monkeypatch):
    client, _ = phase1_client
    headers_a = {"Authorization": f"Bearer {_token('admin', TENANT_A, USER_A)}"}

    # OAuth configured -> returns redirect_url without prematurely marking connected
    monkeypatch.setenv("GITHUB_OAUTH_CLIENT_ID", "gh-client-123")
    r_oauth = client.post("/api/v1/integrations/github/connect", headers=headers_a)
    assert r_oauth.status_code == 200
    data = r_oauth.json()["data"]
    assert data["redirect_url"].startswith("https://github.com/login/oauth/authorize?")
    r_list = client.get("/api/v1/integrations", headers=headers_a)
    assert {i["type"]: i for i in r_list.json()["data"]}["github"]["status"] == "disconnected"

    # Production without OAuth or env credentials -> fails honestly (success=False)
    monkeypatch.delenv("GITHUB_OAUTH_CLIENT_ID", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("SLACK_BOT_TOKEN", raising=False)
    monkeypatch.delenv("SLACK_SIGNING_SECRET", raising=False)
    r_prod = client.post("/api/v1/integrations/slack/connect", headers=headers_a)
    assert r_prod.status_code == 200
    assert r_prod.json()["data"]["success"] is False
    r_list_prod = client.get("/api/v1/integrations", headers=headers_a)
    assert {i["type"]: i for i in r_list_prod.json()["data"]}["slack"]["status"] == "disconnected"


def test_secondary_channel_escalation_dispatches_and_handles_errors(monkeypatch):
    from apps.agents.src.services.slack_card import send_secondary_channel_escalation

    calls = []

    class _Resp:
        def raise_for_status(self):
            return None

    def _fake_post(url, **kwargs):
        calls.append((url, kwargs))
        return _Resp()

    monkeypatch.setenv("ESCALATION_WEBHOOK_URL", "https://hooks.example.test/sla")
    monkeypatch.setenv("PAGERDUTY_ROUTING_KEY", "pd-routing-key-123")
    monkeypatch.delenv("TWILIO_ACCOUNT_SID", raising=False)

    with patch("httpx.post", side_effect=_fake_post):
        send_secondary_channel_escalation({"incident_id": "inc-999", "severity": "SEV1"}, "SLA expired")

    assert len(calls) == 2
    assert calls[0][0] == "https://hooks.example.test/sla"
    assert calls[0][1]["json"]["event"] == "sla_breach_escalation"
    assert calls[1][0] == "https://events.pagerduty.com/v2/enqueue"
    assert calls[1][1]["json"]["routing_key"] == "pd-routing-key-123"

    # Network failure does not raise uncaught exceptions
    with patch("httpx.post", side_effect=RuntimeError("network down")):
        send_secondary_channel_escalation({"incident_id": "inc-999"}, "SLA expired")

