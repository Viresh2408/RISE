"""WS-1 — projects CRUD + wizard endpoints (tenant-scoped, audit-backed)."""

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
from db.models import Tenant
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


def _headers(tenant: uuid.UUID, roles=("engineer",)):
    token = jwt.encode({"sub": "dev-1", "roles": list(roles), "tenant_id": str(tenant),
                        "exp": int(time.mktime((2099, 1, 1, 0, 0, 0, 0, 0, 0)))},
                       _TEST_SECRET, algorithm="HS256")
    return {"Authorization": f"Bearer {token}"}


def _create(tenant=_TENANT_A, **kw):
    body = {"name": "shop", "environment": "production"}
    body.update(kw)
    r = client.post("/api/v1/projects", headers=_headers(tenant), json=body)
    assert r.status_code == 201, r.text
    return r.json()["data"]


def test_crud_roundtrip():
    p = _create()
    pid = p["id"]
    r = client.get(f"/api/v1/projects/{pid}", headers=_headers(_TENANT_A))
    assert r.status_code == 200 and r.json()["data"]["name"] == "shop"
    r = client.patch(f"/api/v1/projects/{pid}", headers=_headers(_TENANT_A),
                     json={"description": "payments"})
    assert r.status_code == 200 and r.json()["data"]["description"] == "payments"
    r = client.get("/api/v1/projects", headers=_headers(_TENANT_A))
    assert any(i["id"] == pid for i in r.json()["data"])
    r = client.delete(f"/api/v1/projects/{pid}", headers=_headers(_TENANT_A))
    assert r.status_code == 200
    r = client.get(f"/api/v1/projects/{pid}", headers=_headers(_TENANT_A))
    assert r.status_code == 404


def test_create_project_with_website_url_sets_health_config():
    p = _create(website_url="https://shop.example.com/health")
    assert p["health_config"]["url"] == "https://shop.example.com/health"


def test_create_project_rejects_invalid_website_url():
    r = client.post(
        "/api/v1/projects",
        headers=_headers(_TENANT_A),
        json={
            "name": "shop",
            "environment": "production",
            "website_url": "ftp://shop.example.com",
        },
    )
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_cross_tenant_isolation():
    p = _create()
    r = client.get(f"/api/v1/projects/{p['id']}", headers=_headers(_TENANT_B))
    assert r.status_code == 404
    r = client.get("/api/v1/projects", headers=_headers(_TENANT_B))
    assert all(i["id"] != p["id"] for i in r.json()["data"])


def test_wizard_flow_connect_analyze_finalize(monkeypatch):
    from apps.api.src.routers import projects as _pr

    async def _fake_analyze(repo_url, default_branch="main"):
        from apps.api.src.services.repo_analyzer import RepoAnalysis
        return RepoAnalysis(language="python", framework="fastapi",
                            detected=["python", "dockerfile"], has_dockerfile=True,
                            repo_url=repo_url, default_branch=default_branch)

    monkeypatch.setattr(_pr, "analyze_repo", _fake_analyze)

    async def _fake_validate(owner, repo, branch="main", **kw):
        return {"ok": True, "owner": owner, "repo": repo, "branch": branch,
                "commit_sha": "abc123def456abc123def456abc123def456abcd",
                "default_branch": "main", "private": False}

    import apps.api.src.services.repo_scanner as _scanner
    monkeypatch.setattr(_scanner, "validate_repo_access", _fake_validate)
    p = _create()
    pid = p["id"]
    r = client.post(f"/api/v1/projects/{pid}/connect-repo", headers=_headers(_TENANT_A),
                    json={"repo_url": "https://github.com/acme/shop", "default_branch": "main"})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["repo_url"] == "https://github.com/acme/shop"
    r = client.post(f"/api/v1/projects/{pid}/analyze", headers=_headers(_TENANT_A))
    assert r.status_code == 200 and r.json()["data"]["language"] == "python"
    for ep, key in (("deploy-config", "deploy_config"), ("runtime-config", "runtime_config"),
                    ("health-config", "health_config")):
        r = client.put(f"/api/v1/projects/{pid}/{ep}", headers=_headers(_TENANT_A),
                       json={"config": {"a": 1}})
        assert r.status_code == 200 and r.json()["data"][key] == {"a": 1}
    r = client.get(f"/api/v1/projects/{pid}/review", headers=_headers(_TENANT_A))
    assert r.status_code == 200 and r.json()["data"]["steps_complete"]["repo_connected"] is True
    r = client.post(f"/api/v1/projects/{pid}/finalize", headers=_headers(_TENANT_A))
    assert r.status_code == 200 and r.json()["data"]["status"] == "monitoring"


def test_finalize_without_repo_conflicts():
    p = _create()
    r = client.post(f"/api/v1/projects/{p['id']}/finalize", headers=_headers(_TENANT_A))
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "REPO_NOT_CONNECTED"


def test_finalize_website_only_project_enters_monitoring():
    p = _create(website_url="https://shop.example.com/health")
    r = client.post(f"/api/v1/projects/{p['id']}/finalize", headers=_headers(_TENANT_A))
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "monitoring"
    assert r.json()["data"]["monitoring_enabled"] is True


def test_health_config_ssrf_blocked_on_create_patch_and_put():
    for bad_url in (
        "http://127.0.0.1:8000/health",
        "http://169.254.169.254/latest/meta-data/",
        "http://localhost/health",
        "https://user:pass@shop.example.com/health",
    ):
        r = client.post(
            "/api/v1/projects",
            headers=_headers(_TENANT_A),
            json={"name": "ssrf", "environment": "production", "website_url": bad_url},
        )
        assert r.status_code == 422, f"{bad_url} -> {r.status_code}: {r.text}"

    p = _create()
    pid = p["id"]
    r = client.patch(
        f"/api/v1/projects/{pid}",
        headers=_headers(_TENANT_A),
        json={"health_config": {"url": "http://127.0.0.1:6379/"}},
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "WEBSITE_URL_SSRF_BLOCKED"

    r = client.put(
        f"/api/v1/projects/{pid}/health-config",
        headers=_headers(_TENANT_A),
        json={"config": {"url": "http://169.254.169.254/latest/meta-data/"}},
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "WEBSITE_URL_SSRF_BLOCKED"


def test_secret_reference_only():
    p = _create()
    pid = p["id"]
    r = client.post(f"/api/v1/projects/{pid}/secrets", headers=_headers(_TENANT_A),
                    json={"key": "DB_PASSWORD", "provider": "aws_secrets_manager",
                          "reference": "arn:aws:secretsmanager:us-east-1:123:secret:shop/db"})
    assert r.status_code == 201, r.text
    body = r.json()["data"]
    assert body["key"] == "DB_PASSWORD"
    assert "value" not in body and "ciphertext" not in body
    r = client.get(f"/api/v1/projects/{pid}/secrets", headers=_headers(_TENANT_A))
    assert r.status_code == 200
    assert r.json()["data"][0]["reference"].startswith("arn:aws")
    # Duplicate key rejected
    r = client.post(f"/api/v1/projects/{pid}/secrets", headers=_headers(_TENANT_A),
                    json={"key": "DB_PASSWORD", "provider": "env", "reference": "DB_PASSWORD"})
    assert r.status_code == 409


def test_secret_value_rejected_even_if_smuggled():
    p = _create()
    # Pydantic forbid + service-level guard: value-like keys never accepted.
    r = client.post(f"/api/v1/projects/{p['id']}/secrets", headers=_headers(_TENANT_A),
                    json={"key": "K", "provider": "env", "reference": "K", "value": "s3cr3t"})
    assert r.status_code in (422, 409)
    if r.status_code == 422:
        assert r.json()["error"]["code"] in ("VALIDATION_ERROR", "SECRET_VALUE_FORBIDDEN")
