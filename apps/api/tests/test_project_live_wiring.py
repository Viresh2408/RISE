"""WS-5 live wiring: project-scoped incidents filter + health endpoint."""

from __future__ import annotations

import os
import time
import uuid
from datetime import datetime, timezone

os.environ.setdefault("SUPABASE_JWT_SECRET", "test-supabase-secret-rise-unit-tests")
os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("SLACK_SIGNING_SECRET", "test-slack-signing-secret")
os.environ.setdefault("GITHUB_WEBHOOK_SECRET", "test-github-secret")
os.environ.setdefault("ALERTMANAGER_WEBHOOK_SECRET", "test-alertmanager-secret")

import jwt
import pytest
from unittest.mock import MagicMock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from db.base import Base
from db.models import HealthSnapshot, Incident, Project, Tenant
from apps.api.src.deps.db import get_db
from apps.api.src.deps.redis import get_redis_client

from fastapi.testclient import TestClient
from apps.api.src.main import app

_TEST_SECRET = "test-supabase-secret-rise-unit-tests"
_TENANT_A = uuid.UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
_TENANT_B = uuid.UUID("bbbbbbbb-cccc-dddd-eeee-ffffffffffff")

_engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False},
                         poolclass=StaticPool)
_Session = sessionmaker(autocommit=False, autoflush=False, bind=_engine)
Base.metadata.create_all(bind=_engine)


def _override_db():
    db = _Session()
    try:
        yield db
    finally:
        db.close()


def _override_redis():
    yield MagicMock()


@pytest.fixture(autouse=True)
def _inject():
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_redis_client] = _override_redis
    with _Session() as db:
        for t, name in ((_TENANT_A, "A"), (_TENANT_B, "B")):
            if db.get(Tenant, t) is None:
                db.add(Tenant(id=t, name=name))
        db.commit()
    yield
    app.dependency_overrides.clear()


client = TestClient(app, raise_server_exceptions=True)


def _headers(tenant: uuid.UUID):
    token = jwt.encode({"sub": "u", "roles": ["viewer"], "tenant_id": str(tenant),
                        "exp": int(time.mktime((2099, 1, 1, 0, 0, 0, 0, 0, 0)))},
                       _TEST_SECRET, algorithm="HS256")
    return {"Authorization": f"Bearer {token}"}


def _seed():
    pa, pb = uuid.uuid4(), uuid.uuid4()
    with _Session() as db:
        db.add(Project(id=pa, tenant_id=_TENANT_A, name="shop",
                       environment="production", status="monitoring"))
        db.add(Project(id=pb, tenant_id=_TENANT_A, name="blog",
                       environment="staging", status="monitoring"))
        db.flush()
        db.add(Incident(id=uuid.uuid4(), tenant_id=_TENANT_A, project_id=pa,
                        title="shop outage", status="open", severity="SEV2"))
        db.add(Incident(id=uuid.uuid4(), tenant_id=_TENANT_A, project_id=pb,
                        title="blog slow", status="open", severity="SEV3"))
        db.add(Incident(id=uuid.uuid4(), tenant_id=_TENANT_A, project_id=None,
                        title="legacy", status="open", severity="SEV4"))
        db.add(HealthSnapshot(id=uuid.uuid4(), tenant_id=_TENANT_A, project_id=pa,
                              status="degraded", summary={"series_count": 3}))
        db.commit()
    return pa, pb


def test_incidents_filter_by_project():
    pa, _pb = _seed()
    r = client.get(f"/api/v1/incidents?project_id={pa}", headers=_headers(_TENANT_A))
    assert r.status_code == 200, r.text
    titles = [i["title"] for i in r.json()["data"]]
    assert titles == ["shop outage"]


def test_incidents_unknown_project_returns_honest_empty():
    _seed()
    r = client.get(f"/api/v1/incidents?project_id={uuid.uuid4()}",
                   headers=_headers(_TENANT_A))
    assert r.status_code == 200 and r.json()["data"] == []


def test_incidents_cross_tenant_project_returns_empty():
    pa, _pb = _seed()
    r = client.get(f"/api/v1/incidents?project_id={pa}", headers=_headers(_TENANT_B))
    assert r.status_code == 200 and r.json()["data"] == []


def test_project_health_returns_latest_snapshot():
    pa, _pb = _seed()
    r = client.get(f"/api/v1/projects/{pa}/health", headers=_headers(_TENANT_A))
    assert r.status_code == 200, r.text
    snap = r.json()["data"]["snapshot"]
    assert snap["status"] == "degraded" and snap["summary"] == {"series_count": 3}


def test_project_health_empty_when_no_telemetry():
    _pa, pb = _seed()
    r = client.get(f"/api/v1/projects/{pb}/health", headers=_headers(_TENANT_A))
    assert r.status_code == 200
    assert r.json()["data"] == {"snapshot": None}


def test_zero_data_project_honest_empty_states():
    """Review Focus: zero incidents/services -> honest empties, never demo data."""
    with _Session() as db:
        pid = uuid.uuid4()
        db.add(Project(id=pid, tenant_id=_TENANT_A, name="fresh",
                       environment="production", status="monitoring"))
        db.commit()
    r = client.get(f"/api/v1/incidents?project_id={pid}", headers=_headers(_TENANT_A))
    assert r.status_code == 200 and r.json()["data"] == []
    r = client.get(f"/api/v1/projects/{pid}/health", headers=_headers(_TENANT_A))
    assert r.json()["data"] == {"snapshot": None}
