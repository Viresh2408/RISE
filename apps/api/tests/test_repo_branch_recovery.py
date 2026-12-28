"""Regression: default-branch discovery, anonymous public access, recovery.

Covers the juice-shop onboarding failure where an explicit ``main`` guess
failed against a repository whose actual default branch (from provider
metadata) is ``master``:

- branch discovery comes from GitHub repo metadata, never a hardcoded guess
- public repos validate/scan with no credential (missing/placeholder ignored)
- an invalid server-side token falls back to anonymous for public repos
- connect-repo recovers from a wrong explicit branch to the discovered default
- a still-failing connection persists an actionable ``last_error``
- a successful connection queues the initial scan and enables monitoring
"""

from __future__ import annotations

import asyncio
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
_TENANT = uuid.UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")

_engine = create_engine(
    "sqlite:///:memory:",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
Base.metadata.create_all(bind=_engine)
_Session = sessionmaker(autocommit=False, autoflush=False, bind=_engine)


def _override_db():
    db = _Session()
    try:
        yield db
    finally:
        db.close()


def _override_redis():
    yield MagicMock()


@pytest.fixture(autouse=True)
def _inject(monkeypatch):
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_redis_client] = _override_redis
    with _Session() as db:
        if db.get(Tenant, _TENANT) is None:
            db.add(Tenant(id=_TENANT, name="A"))
        db.commit()
    import apps.api.src.routers.projects as _pr

    monkeypatch.setattr(_pr, "_launch_scan_task", lambda scan_id: None)
    import apps.api.src.services.repo_monitor as _mon

    monkeypatch.setattr(_mon, "_launch_scan", lambda scan_id: None)
    yield
    app.dependency_overrides.clear()


client = TestClient(app, raise_server_exceptions=True)


def _headers(roles=("engineer",)):
    token = jwt.encode(
        {
            "sub": "dev-1",
            "roles": list(roles),
            "tenant_id": str(_TENANT),
            "exp": int(time.mktime((2099, 1, 1, 0, 0, 0, 0, 0, 0))),
        },
        _TEST_SECRET,
        algorithm="HS256",
    )
    return {"Authorization": f"Bearer {token}"}


class _FakeResp:
    def __init__(self, status_code, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload or {}
        self.text = text or ""

    def json(self):
        return self._payload


class _FakeClient:
    """Minimal async GitHub stub routing on URL + Authorization header."""

    def __init__(self, repo_payload, refs, token_rejected=False):
        self.repo_payload = repo_payload
        self.refs = refs  # {branch: sha or None}
        self.token_rejected = token_rejected
        self.calls = []

    async def get(self, url, headers=None, params=None):
        auth = (headers or {}).get("Authorization", "")
        self.calls.append((url, auth))
        if auth and self.token_rejected and "invalid" in auth:
            return _FakeResp(401, {}, "Bad credentials")
        if url.endswith("/juice-shop") or "/repos/acme/" in url and "/git/ref/" not in url and "/repos/" in url and "juice" not in url:
            pass
        if "/repos/" in url and "/git/ref/heads/" not in url:
            return _FakeResp(200, dict(self.repo_payload))
        for branch, sha in self.refs.items():
            if url.endswith(f"/heads/{branch}"):
                if sha is None:
                    return _FakeResp(404, {}, "Not Found")
                return _FakeResp(200, {"object": {"sha": sha}})
        return _FakeResp(404, {}, "Not Found")


def _run(coro):
    return asyncio.get_event_loop().run_until_complete(coro) if False else asyncio.run(coro)


def test_default_branch_discovered_from_metadata_not_hardcoded():
    from apps.api.src.services.repo_scanner import validate_repo_access

    repo = {"default_branch": "master", "private": False}
    fake = _FakeClient(repo, {"master": "a" * 40, "main": None})
    out = _run(
        validate_repo_access("juice-shop", "juice-shop", "", client=fake)  # type: ignore[arg-type]
    )
    assert out["ok"] is True
    assert out["branch"] == "master"
    assert out["default_branch"] == "master"

    # An explicit wrong branch reports the discovered default for recovery.
    out2 = _run(
        validate_repo_access("juice-shop", "juice-shop", "main", client=fake)  # type: ignore[arg-type]
    )
    assert out2["ok"] is False
    assert out2["code"] == "BRANCH_NOT_FOUND"
    assert out2["default_branch"] == "master"
    assert "master" in out2["message"]


def test_anonymous_public_access_with_no_credential(monkeypatch):
    from apps.api.src.services import repo_scanner as _scanner

    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_READ_TOKEN", raising=False)
    assert _scanner._effective_token("") == ""
    assert "Authorization" not in _scanner._github_headers("")

    repo = {"default_branch": "master", "private": False}
    fake = _FakeClient(repo, {"master": "b" * 40})
    out = _run(
        _scanner.validate_repo_access("juice-shop", "juice-shop", "", client=fake)  # type: ignore[arg-type]
    )
    assert out["ok"] is True and out["branch"] == "master"
    # No Authorization header was sent on any call.
    assert all(auth == "" for _, auth in fake.calls)


def test_placeholder_token_ignored(monkeypatch):
    from apps.api.src.services import repo_scanner as _scanner

    monkeypatch.setenv("GITHUB_TOKEN", "your_github_personal_access_token_here")
    assert _scanner._effective_token("") == ""
    assert "Authorization" not in _scanner._github_headers("")


def test_invalid_server_token_falls_back_to_anonymous_for_public_repo(monkeypatch):
    from apps.api.src.services import repo_scanner as _scanner

    monkeypatch.setenv("GITHUB_TOKEN", "ghp_invalid_token_1234567890")
    repo = {"default_branch": "master", "private": False}
    fake = _FakeClient(repo, {"master": "c" * 40}, token_rejected=True)
    out = _run(
        _scanner.validate_repo_access("juice-shop", "juice-shop", "", client=fake)  # type: ignore[arg-type]
    )
    assert out["ok"] is True
    assert out["branch"] == "master"


def _create_project(name=None):
    body = {"name": name or f"proj-{uuid.uuid4().hex[:6]}", "environment": "production"}
    r = client.post("/api/v1/projects", headers=_headers(), json=body)
    assert r.status_code == 201, r.text
    return r.json()["data"]


def test_failed_connection_recovery_queues_initial_scan(monkeypatch):
    """Explicit 'main' against a 'master'-default repo recovers and scans."""
    import apps.api.src.services.repo_scanner as _scanner

    real = _scanner.validate_repo_access

    async def _fake(owner, repo, branch="", **kw):
        if (branch or "").strip() == "main":
            return {
                "ok": False,
                "code": "BRANCH_NOT_FOUND",
                "message": "Branch 'main' was not found in acme/shop. "
                "The repository's default branch is 'master'.",
                "default_branch": "master",
                "private": False,
            }
        return {
            "ok": True,
            "owner": owner,
            "repo": repo,
            "branch": "master",
            "commit_sha": "d" * 40,
            "default_branch": "master",
            "private": False,
        }

    monkeypatch.setattr(_scanner, "validate_repo_access", _fake)
    p = _create_project()
    r = client.post(
        f"/api/v1/projects/{p['id']}/connect-repo",
        headers=_headers(),
        json={"repo_url": "https://github.com/acme/shop", "default_branch": "main"},
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["repo_url"] == "https://github.com/acme/shop"
    assert data["default_branch"] == "master"
    assert data.get("branch_fallback")
    assert data.get("initial_scan_id")

    r = client.get(f"/api/v1/projects/{p['id']}/scans", headers=_headers())
    scans = r.json()["data"]
    assert len(scans) == 1 and scans[0]["trigger"] == "initial"
    assert scans[0]["branch"] == "master"

    r = client.get(f"/api/v1/projects/{p['id']}/monitoring", headers=_headers())
    assert r.json()["data"]["monitoring_enabled"] is True
    assert r.json()["data"]["repo_url"] == "https://github.com/acme/shop"
    monkeypatch.setattr(_scanner, "validate_repo_access", real)


def test_failed_connection_persists_actionable_error(monkeypatch):
    import apps.api.src.services.repo_scanner as _scanner

    async def _fake_missing(owner, repo, branch="", **kw):
        return {
            "ok": False,
            "code": "REPO_NOT_FOUND",
            "message": f"Repository {owner}/{repo} was not found or is not visible.",
        }

    monkeypatch.setattr(_scanner, "validate_repo_access", _fake_missing)
    p = _create_project()
    r = client.post(
        f"/api/v1/projects/{p['id']}/connect-repo",
        headers=_headers(),
        json={"repo_url": "https://github.com/acme/does-not-exist-xyz"},
    )
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "REPO_NOT_FOUND"

    r = client.get(f"/api/v1/projects/{p['id']}", headers=_headers())
    assert r.status_code == 200
    assert r.json()["data"]["repo_url"] is None
    assert r.json()["data"]["last_error"] is not None
    assert "REPO_NOT_FOUND" in r.json()["data"]["last_error"]

    r = client.get(f"/api/v1/projects/{p['id']}/monitoring", headers=_headers())
    assert r.json()["data"]["state"] == "not_configured"
    assert r.json()["data"]["last_error"] is not None
