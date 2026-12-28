"""Breadth endpoints: project-scoped lists, rules, logs proxy, teams."""

from __future__ import annotations

import os
import time
import uuid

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
from db.models import Deployment, Project, RepoFinding, Service, Tenant, User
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


def _headers(tenant: uuid.UUID, roles=("viewer",)):
    token = jwt.encode({"sub": "u", "roles": list(roles), "tenant_id": str(tenant),
                        "exp": int(time.mktime((2099, 1, 1, 0, 0, 0, 0, 0, 0)))},
                       _TEST_SECRET, algorithm="HS256")
    return {"Authorization": f"Bearer {token}"}


def _seed():
    pa = uuid.uuid4()
    with _Session() as db:
        db.add(Project(id=pa, tenant_id=_TENANT_A, name="shop",
                       environment="production", status="monitoring"))
        db.flush()
        db.add(Service(id=uuid.uuid4(), tenant_id=_TENANT_A, project_id=pa,
                       name="api", environment="production"))
        db.add(Deployment(id=uuid.uuid4(), tenant_id=_TENANT_A, project_id=pa,
                          version="v12", status="success", changed_files=["a.py"]))
        # Real scan output lands in RepoFinding (repo_scan_runner._finish_scan);
        # evidence carries the scanner's pkg/vuln_id, as osv/trivy adapters emit.
        db.add(RepoFinding(id=uuid.uuid4(), tenant_id=_TENANT_A, project_id=pa,
                           fingerprint="f" * 64, rule_id="osv:pypi/urllib3/CVE-2024-1",
                           category="dependency_vulnerability", severity="SEV2",
                           title="CVE-2024-1: urllib3 2.0.0",
                           file_path="requirements.txt",
                           evidence={"scanner": "osv-scanner", "pkg": "urllib3",
                                     "vuln_id": "CVE-2024-1"},
                           status="open"))
        db.add(RepoFinding(id=uuid.uuid4(), tenant_id=_TENANT_A, project_id=pa,
                           fingerprint="g" * 64, rule_id="osv:pypi/urllib3/CVE-2023-9",
                           category="dependency_vulnerability", severity="SEV3",
                           title="CVE-2023-9: urllib3 1.0.0 (fixed)",
                           evidence={"pkg": "urllib3", "vuln_id": "CVE-2023-9"},
                           status="resolved"))
        db.commit()
    return pa


def _eng():
    return _headers(_TENANT_A, ("engineer",))


def test_services_deployments_findings_scoped_and_honest():
    pa = _seed()
    for ep, key in ((f"/api/v1/projects/{pa}/services", None),
                    (f"/api/v1/projects/{pa}/deployments", None),
                    (f"/api/v1/projects/{pa}/security-findings", None),
                    (f"/api/v1/projects/{pa}/resources", "compute"),
                    (f"/api/v1/projects/{pa}/alerts", None),
                    (f"/api/v1/projects/{pa}/health-history", None)):
        r = client.get(ep, headers=_headers(_TENANT_A))
        assert r.status_code == 200, (ep, r.text)
    assert client.get(f"/api/v1/projects/{pa}/services",
                      headers=_headers(_TENANT_A)).json()["data"][0]["name"] == "api"
    deps = client.get(f"/api/v1/projects/{pa}/deployments",
                      headers=_headers(_TENANT_A)).json()["data"]
    assert deps[0]["version"] == "v12"
    res = client.get(f"/api/v1/projects/{pa}/resources",
                     headers=_headers(_TENANT_A)).json()["data"]
    assert res == {"compute": [], "kubernetes": []}  # honest empty
    assert client.get(f"/api/v1/projects/{pa}/alerts",
                      headers=_headers(_TENANT_A)).json()["data"] == []
    # Security findings come from real RepoFinding scan rows: the open CVE is
    # mapped (package/cve from evidence), the resolved one is excluded, and
    # runtime_impact stays honestly null (no runtime evidence recorded).
    sec = client.get(f"/api/v1/projects/{pa}/security-findings",
                     headers=_headers(_TENANT_A)).json()["data"]
    assert len(sec) == 1
    assert sec[0]["cve"] == "CVE-2024-1"
    assert sec[0]["package"] == "urllib3"
    assert sec[0]["title"] == "CVE-2024-1: urllib3 2.0.0"
    assert sec[0]["severity"] == "SEV2"
    assert sec[0]["runtime_impact"] is None
    # Cross-tenant -> 404 (project invisible), never foreign rows.
    r = client.get(f"/api/v1/projects/{pa}/services", headers=_headers(_TENANT_B))
    assert r.status_code == 404


def test_alert_rule_crud_lite():
    pa = _seed()
    r = client.post(f"/api/v1/projects/{pa}/alert-rules", headers=_eng(),
                    json={"metric": "http_errors", "comparator": ">",
                          "threshold": 5.0, "duration_s": 30, "severity": "SEV2"})
    assert r.status_code == 201, r.text
    rules = client.get(f"/api/v1/projects/{pa}/alert-rules",
                       headers=_headers(_TENANT_A)).json()["data"]
    assert len(rules) == 1 and rules[0]["metric"] == "http_errors"
    r = client.post(f"/api/v1/projects/{pa}/alert-rules", headers=_eng(),
                    json={"metric": "x", "comparator": "~", "threshold": 1})
    assert r.status_code == 422


def test_notification_rules_and_teams():
    pa = _seed()
    r = client.post(f"/api/v1/projects/{pa}/notification-rules", headers=_eng(),
                    json={"condition": "SEV1", "channel": "slack", "target": "#ops"})
    assert r.status_code == 201, r.text
    rules = client.get(f"/api/v1/projects/{pa}/notification-rules",
                       headers=_headers(_TENANT_A)).json()["data"]
    assert rules[0]["channel"] == "slack"
    r = client.post("/api/v1/teams", headers=_eng(), json={"name": "backend"})
    assert r.status_code == 201, r.text
    tid = r.json()["data"]["id"]
    assert client.get("/api/v1/teams", headers=_headers(_TENANT_A)).json()["data"][0]["name"] == "backend"
    # Members must exist and belong to the caller's tenant.
    uid_a = uuid.uuid4()
    uid_b = uuid.uuid4()
    with _Session() as db:
        db.add(User(id=uid_a, tenant_id=_TENANT_A, email="user@example.com", role="developer"))
        db.add(User(id=uid_b, tenant_id=_TENANT_B, email="user@example.com", role="developer"))
        db.commit()
    r = client.post(f"/api/v1/teams/{tid}/members", headers=_eng(),
                    json={"user_id": str(uid_b), "role": "developer"})
    assert r.status_code == 404  # cross-tenant user is invisible
    r = client.post(f"/api/v1/teams/{tid}/members", headers=_eng(),
                    json={"user_id": str(uid_a), "role": "developer"})
    assert r.status_code == 201, r.text
    members = client.get(f"/api/v1/teams/{tid}/members",
                         headers=_headers(_TENANT_A)).json()["data"]
    assert members[0]["user_id"] == str(uid_a)
    r = client.post(f"/api/v1/teams/{tid}/members", headers=_eng(),
                    json={"user_id": str(uid_a), "role": "root"})
    assert r.status_code == 422


def test_github_file_preview_is_tenant_scoped_and_never_uses_global_repo():
    pa = _seed()  # tenant A project with no repo_url configured
    # A project belonging to another tenant must be invisible (404), not fetched.
    r = client.get(f"/api/v1/github/file-preview?file_path=app.py&project_id={pa}",
                   headers=_headers(_TENANT_B))
    assert r.status_code == 404
    # Same-tenant project without a repo returns an honest error and no URL.
    r = client.get(f"/api/v1/github/file-preview?file_path=app.py&project_id={pa}",
                   headers=_headers(_TENANT_A))
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    assert body["error"] == "project_repository_not_configured"
    assert body["github_url"] is None


def test_logs_proxy_unavailable_is_honest(monkeypatch):
    import httpx
    pa = _seed()

    class _Down:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): raise httpx.ConnectError("down")
        async def __aexit__(self, *a): return False

    monkeypatch.setattr("httpx.AsyncClient", _Down)
    r = client.get(f"/api/v1/projects/{pa}/logs?query={{job=\"x\"}}",
                   headers=_headers(_TENANT_A))
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    assert body["entries"] == [] and "source unavailable" in body["unavailable"]
