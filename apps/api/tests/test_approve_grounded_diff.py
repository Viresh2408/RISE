"""WS-4a — grounded-diff routing on the canonical GitHub path.

Asserts:
1. The committed file equals the validated (grounded) diff applied to the real
   fetched bytes — never a canned templated replacement.
2. target_file is resolved from root-cause evidence / the grounded plan, not a
   hardcoded default.
3. No resolvable target file -> 409 MANUAL_PLAN_REQUIRED with NO PR call.
4. A stale plan_hash on the new path still raises 409 ACTION_PLAN_CHANGED
   before any GitHub write.
"""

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
from unittest.mock import AsyncMock, MagicMock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from db.base import Base
from db.models import Evidence, Incident, Project, RemediationAction, RootCause, Tenant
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
_Session = sessionmaker(autocommit=False, autoflush=False, bind=_engine)
Base.metadata.create_all(bind=_engine)


def _override_db():
    db = _Session()
    try:
        yield db
    finally:
        db.close()


_redis_mock = MagicMock()
_redis_mock.get.return_value = None
_redis_mock.set.return_value = True
_redis_mock.setex.return_value = True
_redis_mock.delete.return_value = True
_redis_mock.exists.return_value = False


def _override_redis():
    yield _redis_mock


@pytest.fixture(autouse=True)
def _inject_overrides():
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_redis_client] = _override_redis
    yield
    app.dependency_overrides.clear()


client = TestClient(app, raise_server_exceptions=True)


def _approver_headers():
    token = jwt.encode(
        {
            "sub": "mock-approver",
            "roles": ["approver"],
            "tenant_id": str(_TENANT),
            "exp": int(time.mktime((2099, 1, 1, 0, 0, 0, 0, 0, 0))),
        },
        _TEST_SECRET,
        algorithm="HS256",
    )
    return {"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid.uuid4())}


_REAL_PR_URL = "https://github.com/Viresh2408/RISE/pull/99"

_GROUNDED_DIFF = """@@ -1,3 +1,3 @@
 line one
-old line
+new line
 line three
"""

_FETCHED_CONTENT = "line one\nold line\nline three"


def _seed_grounded():
    incident_id, action_id = uuid.uuid4(), uuid.uuid4()
    with _Session() as db:
        if db.get(Tenant, _TENANT) is None:
            db.add(Tenant(id=_TENANT, name="grounded"))
            db.flush()
        db.add(Incident(id=incident_id, tenant_id=_TENANT, title="pool exhausted",
                        status="investigating", severity="SEV2"))
        db.flush()
        rc = RootCause(id=uuid.uuid4(), tenant_id=_TENANT, incident_id=incident_id,
                       cause_summary="pool bug", confidence=0.9)
        db.add(rc)
        db.flush()
        db.add(Evidence(id=uuid.uuid4(), tenant_id=_TENANT, root_cause_id=rc.id,
                        type="code_file", reference="see file",
                        file_path="apps/api/src/deps/redis.py"))
        db.add(RemediationAction(
            id=action_id, tenant_id=_TENANT, incident_id=incident_id,
            action_type="code_fix_pr",
            action_plan={
                "action_type": "code_fix_pr",
                "action_steps": [{"tool": "code_fix_pr",
                                 "params": {"file": "apps/api/src/deps/redis.py",
                                            "diff": _GROUNDED_DIFF}}],
                "rollback_plan": [{"tool": "revert_pr", "params": {}}],
                "plan_rationale": "grounded fix",
            },
            risk_tier="medium", status="pending_approval"))
        db.commit()
    return incident_id, action_id


def _seed_no_target():
    incident_id, action_id = uuid.uuid4(), uuid.uuid4()
    with _Session() as db:
        if db.get(Tenant, _TENANT) is None:
            db.add(Tenant(id=_TENANT, name="grounded"))
            db.flush()
        db.add(Incident(id=incident_id, tenant_id=_TENANT, title="mystery fault",
                        status="investigating", severity="SEV3"))
        db.flush()
        db.add(RemediationAction(
            id=action_id, tenant_id=_TENANT, incident_id=incident_id,
            action_type="code_fix_pr",
            action_plan={"action_type": "code_fix_pr",
                         "action_steps": [{"tool": "code_fix_pr", "params": {}}],
                         "rollback_plan": [{"tool": "revert_pr", "params": {}}],
                         "plan_rationale": "no file"},
            risk_tier="medium", status="pending_approval"))
        db.commit()
    return incident_id, action_id


def _seed_target_without_diff():
    incident_id, action_id = uuid.uuid4(), uuid.uuid4()
    with _Session() as db:
        if db.get(Tenant, _TENANT) is None:
            db.add(Tenant(id=_TENANT, name="grounded"))
            db.flush()
        db.add(Incident(id=incident_id, tenant_id=_TENANT, title="missing diff",
                        status="investigating", severity="SEV3"))
        db.flush()
        db.add(RemediationAction(
            id=action_id, tenant_id=_TENANT, incident_id=incident_id,
            action_type="code_fix_pr",
            action_plan={
                "action_type": "code_fix_pr",
                "action_steps": [{"tool": "code_fix_pr",
                                  "params": {"file": "apps/api/src/deps/redis.py"}}],
                "rollback_plan": [{"tool": "revert_pr", "params": {}}],
                "plan_rationale": "missing grounded diff",
            },
            risk_tier="medium", status="pending_approval"))
        db.commit()
    return incident_id, action_id


async def _fake_verify_live(pr_identifier, **kwargs):
    return {"verified": True, "pr_number": 99, "state": "open",
            "html_url": _REAL_PR_URL, "title": "fix", "reason": "open"}


def test_grounded_diff_routed_and_target_resolved(monkeypatch):
    """Committed target + diff come from the grounded plan/evidence, not defaults."""
    captured = {}

    async def _capture_commit(incident_id, incident_title, target_file,
                              branch=None, validated_diff=None, **kwargs):
        captured["target_file"] = target_file
        captured["validated_diff"] = validated_diff
        return {"success": True, "commit_sha": "abc1234def5678",
                "commit_url": "https://github.com/x/y/commit/abc1234def5678",
                "commit_message": "fix", "commit_timestamp": "2026-10-12T00:00:00+00:00",
                "file": target_file, "file_modified": target_file,
                "branch": "fix/x", "pr_url": _REAL_PR_URL, "pr_number": 99,
                "html_url": _REAL_PR_URL, "diff_source": "grounded"}

    monkeypatch.setattr(
        "apps.api.src.services.github_service.commit_remediation_to_github", _capture_commit)
    monkeypatch.setattr(
        "apps.agents.src.nodes.verification.verify_github_pr_live", _fake_verify_live)
    monkeypatch.setattr(
        "apps.agents.src.nodes.verification.call_structured",
        AsyncMock(side_effect=Exception("no LLM")))

    incident_id, action_id = _seed_grounded()
    resp = client.post(
        f"/api/v1/incidents/{incident_id}/actions/{action_id}/approve",
        headers=_approver_headers(), json={"note": "approve grounded"})
    assert resp.status_code == 200, resp.text
    assert captured["target_file"] == "apps/api/src/deps/redis.py"
    assert captured["validated_diff"] == _GROUNDED_DIFF
    data = resp.json()["data"]
    assert data["execution_status"] == "verified_success"


def _seed_grounded_with_project():
    """Grounded incident attached to a project with a connected repo."""
    incident_id, action_id = uuid.uuid4(), uuid.uuid4()
    with _Session() as db:
        if db.get(Tenant, _TENANT) is None:
            db.add(Tenant(id=_TENANT, name="grounded"))
            db.flush()
        project_id = uuid.uuid4()
        db.add(Project(id=project_id, tenant_id=_TENANT, name="shop",
                       environment="production", status="monitoring",
                       repo_url="https://github.com/acme/shop",
                       default_branch="develop"))
        db.flush()
        db.add(Incident(id=incident_id, tenant_id=_TENANT, project_id=project_id,
                        title="pool exhausted", status="investigating", severity="SEV2"))
        db.flush()
        db.add(RemediationAction(
            id=action_id, tenant_id=_TENANT, incident_id=incident_id,
            action_type="code_fix_pr",
            action_plan={
                "action_type": "code_fix_pr",
                "action_steps": [{"tool": "code_fix_pr",
                                  "params": {"file": "apps/api/src/deps/redis.py",
                                             "diff": _GROUNDED_DIFF}}],
                "rollback_plan": [{"tool": "revert_pr", "params": {}}],
                "plan_rationale": "grounded fix",
            },
            risk_tier="medium", status="pending_approval"))
        db.commit()
    return incident_id, action_id


def test_grounded_approve_targets_connected_project_repo(monkeypatch):
    """The canonical write AND its independent PR verification must target the
    incident project's connected repo and default branch — not the
    env-configured GITHUB_OWNER/GITHUB_REPO."""
    captured = {}
    verify_captured = {}

    async def _capture_commit(*args, **kwargs):
        captured.update(kwargs)
        target_file = kwargs.get("target_file") or (args[2] if len(args) > 2 else None)
        return {"success": True, "commit_sha": "abc1234def5678",
                "commit_url": "https://github.com/acme/shop/commit/abc1234def5678",
                "commit_message": "fix", "commit_timestamp": "2026-10-12T00:00:00+00:00",
                "file": target_file, "file_modified": target_file,
                "branch": "fix/x", "pr_url": "https://github.com/acme/shop/pull/7",
                "pr_number": 7, "html_url": "https://github.com/acme/shop/pull/7",
                "diff_source": "grounded"}

    async def _capture_verify(*args, **kwargs):
        verify_captured.update(kwargs)
        return await _fake_verify_live(*args, **kwargs)

    monkeypatch.setattr(
        "apps.api.src.services.github_service.commit_remediation_to_github", _capture_commit)
    monkeypatch.setattr(
        "apps.agents.src.nodes.verification.verify_github_pr_live", _capture_verify)
    monkeypatch.setattr(
        "apps.agents.src.nodes.verification.call_structured",
        AsyncMock(side_effect=Exception("no LLM")))

    incident_id, action_id = _seed_grounded_with_project()
    resp = client.post(
        f"/api/v1/incidents/{incident_id}/actions/{action_id}/approve",
        headers=_approver_headers(), json={"note": "approve grounded"})
    assert resp.status_code == 200, resp.text
    assert captured.get("repo_owner") == "acme"
    assert captured.get("repo_name") == "shop"
    assert captured.get("base_branch") == "develop"
    assert verify_captured.get("owner") == "acme"
    assert verify_captured.get("repo") == "shop"


def test_invalid_project_repo_url_fails_closed(monkeypatch):
    """If a project has an unparseable repo_url, approve must fail closed with
    409 instead of silently targeting GITHUB_OWNER/GITHUB_REPO."""
    called = {"n": 0}

    async def _should_not_run(*a, **k):
        called["n"] += 1
        raise AssertionError("github write must not fall back to env repo")

    monkeypatch.setattr(
        "apps.api.src.services.github_service.commit_remediation_to_github", _should_not_run)

    incident_id, action_id = uuid.uuid4(), uuid.uuid4()
    with _Session() as db:
        if db.get(Tenant, _TENANT) is None:
            db.add(Tenant(id=_TENANT, name="grounded"))
            db.flush()
        project_id = uuid.uuid4()
        db.add(Project(id=project_id, tenant_id=_TENANT, name="bad-repo",
                       environment="production", status="monitoring",
                       repo_url="ssh://not-github.example.com/org/repo.git"))
        db.flush()
        db.add(Incident(id=incident_id, tenant_id=_TENANT, project_id=project_id,
                        title="bad repo url", status="investigating", severity="SEV2"))
        db.flush()
        db.add(RemediationAction(
            id=action_id, tenant_id=_TENANT, incident_id=incident_id,
            action_type="code_fix_pr",
            action_plan={
                "action_type": "code_fix_pr",
                "action_steps": [{"tool": "code_fix_pr",
                                  "params": {"file": "apps/api/src/deps/redis.py",
                                             "diff": _GROUNDED_DIFF}}],
                "rollback_plan": [{"tool": "revert_pr", "params": {}}],
                "plan_rationale": "grounded fix",
            },
            risk_tier="medium", status="pending_approval"))
        db.commit()

    resp = client.post(
        f"/api/v1/incidents/{incident_id}/actions/{action_id}/approve",
        headers=_approver_headers(), json={"note": "approve"})
    assert resp.status_code == 409, resp.text
    assert resp.json()["error"]["code"] == "INVALID_PROJECT_REPO_URL"
    assert called["n"] == 0


def test_verify_github_pr_live_parses_owner_repo_from_url():
    """When owner/repo are omitted, verify_github_pr_live derives them from
    a full GitHub PR URL rather than checking the env fallback repo."""
    import asyncio
    from apps.agents.src.nodes.verification import verify_github_pr_live

    requested_urls = []

    class _FakeResp:
        status_code = 200

        def json(self):
            return {"state": "open", "html_url": "https://github.com/acme/shop/pull/42", "title": "fix"}

    class _FakeClient:
        async def get(self, url, headers=None, params=None):
            requested_urls.append(url)
            return _FakeResp()

    res = asyncio.run(
        verify_github_pr_live("https://github.com/acme/shop/pull/42", client=_FakeClient())
    )
    assert res["verified"] is True
    assert requested_urls == ["https://api.github.com/repos/acme/shop/pulls/42"]


def test_no_resolvable_target_requires_manual_plan_with_no_pr(monkeypatch):
    """Unresolvable target file -> MANUAL_PLAN_REQUIRED, github never called."""
    called = {"n": 0}

    async def _should_not_run(*a, **k):
        called["n"] += 1
        raise AssertionError("github write must not run without a target file")

    monkeypatch.setattr(
        "apps.api.src.services.github_service.commit_remediation_to_github", _should_not_run)
    incident_id, action_id = _seed_no_target()
    resp = client.post(
        f"/api/v1/incidents/{incident_id}/actions/{action_id}/approve",
        headers=_approver_headers(), json={"note": "approve"})
    assert resp.status_code == 409, resp.text
    assert resp.json()["error"]["code"] == "MANUAL_PLAN_REQUIRED"
    assert called["n"] == 0


def test_missing_grounded_diff_requires_manual_plan_with_no_github_call(monkeypatch):
    """A target alone cannot authorize the templated patch fallback."""
    commit = AsyncMock(side_effect=AssertionError("GitHub must not run without a grounded diff"))
    monkeypatch.setattr(
        "apps.api.src.services.github_service.commit_remediation_to_github", commit)
    incident_id, action_id = _seed_target_without_diff()

    resp = client.post(
        f"/api/v1/incidents/{incident_id}/actions/{action_id}/approve",
        headers=_approver_headers(), json={"note": "approve"})

    assert resp.status_code == 409, resp.text
    assert resp.json()["error"]["code"] == "MANUAL_PLAN_REQUIRED"
    commit.assert_not_awaited()


def test_stale_plan_hash_still_rejected_on_grounded_path(monkeypatch):
    """Upstream plan change between plan and execute -> 409 before any write."""
    async def _should_not_run(*a, **k):
        raise AssertionError("stale plan must halt before github write")

    monkeypatch.setattr(
        "apps.api.src.services.github_service.commit_remediation_to_github", _should_not_run)
    incident_id, action_id = _seed_grounded()
    resp = client.post(
        f"/api/v1/incidents/{incident_id}/actions/{action_id}/approve",
        headers=_approver_headers(),
        json={"note": "approve", "plan_hash": "0" * 64})
    assert resp.status_code == 409, resp.text
    assert resp.json()["error"]["code"] == "ACTION_PLAN_CHANGED"


def test_grounded_diff_applies_to_real_bytes_not_template():
    """github_service applies the validated diff to fetched bytes (unit-level)."""
    import base64
    from unittest.mock import patch as _patch
    from apps.api.src.services import github_service as _gs

    get_resp = MagicMock()
    get_resp.status_code = 200
    get_resp.json.return_value = {"sha": "blobsha",
                                  "content": base64.b64encode(_FETCHED_CONTENT.encode()).decode()}
    main_resp = MagicMock()
    main_resp.status_code = 200
    main_resp.json.return_value = {"object": {"sha": "basesha"}}
    post_resp = MagicMock()
    post_resp.status_code = 201
    put_resp = MagicMock()
    put_resp.status_code = 201
    put_resp.json.return_value = {"commit": {"sha": "c" * 40,
                                             "html_url": "https://github.com/x/y/commit/ccc"}}
    pr_resp = MagicMock()
    pr_resp.status_code = 201
    pr_resp.json.return_value = {"html_url": _REAL_PR_URL, "number": 99}
    verify_resp = MagicMock()
    verify_resp.status_code = 200
    verify_resp.json.return_value = {"state": "open",
                                     "base": {"repo": {"full_name": "Viresh2408/RISE"}}}

    captured_put = {}

    class _FakeClient:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, url, headers=None, params=None):
            if "git/ref" in url:
                return main_resp
            if "/pulls/99" in url:
                return verify_resp
            return get_resp
        async def post(self, url, headers=None, json=None):
            if "git/refs" in url:
                return post_resp
            return pr_resp
        async def put(self, url, headers=None, json=None):
            captured_put.update(json)
            return put_resp

    import asyncio as _aio
    async def _run():
        with _patch.dict("os.environ", {"GITHUB_TOKEN": "t"}), \
             _patch("httpx.AsyncClient", return_value=_FakeClient()):
            return await _gs.commit_remediation_to_github(
                incident_id="inc-1", incident_title="t",
                target_file="apps/api/src/deps/redis.py",
                validated_diff=_GROUNDED_DIFF)
    res = _aio.run(_run())
    assert res["success"] is True
    assert res["diff_source"] == "grounded"
    committed = base64.b64decode(captured_put["content"]).decode()
    assert committed == "line one\nnew line\nline three"
    assert "RISE Autonomous Patch" not in committed


def test_github_service_missing_diff_fails_before_http(monkeypatch):
    """The canonical writer itself also refuses a missing grounded diff."""
    import asyncio
    from unittest.mock import patch as _patch
    from apps.api.src.services import github_service as _gs

    async def _unexpected_client(*args, **kwargs):
        raise AssertionError("missing diff must not create an HTTP client")

    with _patch.dict("os.environ", {"GITHUB_TOKEN": "t"}), \
         _patch("httpx.AsyncClient", side_effect=_unexpected_client):
        result = asyncio.run(_gs.commit_remediation_to_github(
            incident_id="inc-1", incident_title="t", target_file="app.py"))

    assert result["success"] is False
    assert result["error_code"] == "MANUAL_PLAN_REQUIRED"
