"""Repository onboarding + scanning + monitoring (Features A-E, J).

Covers: URL validation/SSRF rejection, duplicate registration, validate-access,
scan scheduling + finding normalization + incident creation + dedup +
pending_verification, webhook idempotency, pause/resume, disconnect.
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

_engine = create_engine(
    "sqlite:///:memory:",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
_Base = Base
_Base.metadata.create_all(bind=_engine)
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
        for t, name in ((_TENANT_A, "A"), (_TENANT_B, "B")):
            if db.get(Tenant, t) is None:
                db.add(Tenant(id=t, name=name))
        db.commit()

    async def _fake_validate(owner, repo, branch="main", **kw):
        return {
            "ok": True,
            "owner": owner,
            "repo": repo,
            "branch": branch,
            "commit_sha": "abc123def456abc123def456abc123def456abcd",
            "default_branch": "main",
            "private": False,
        }

    import apps.api.src.services.repo_scanner as _scanner

    monkeypatch.setattr(_scanner, "validate_repo_access", _fake_validate)
    # Silence background scan launches (no running loop in TestClient).
    import apps.api.src.routers.projects as _pr

    monkeypatch.setattr(_pr, "_launch_scan_task", lambda scan_id: None)
    import apps.api.src.services.repo_monitor as _mon

    monkeypatch.setattr(_mon, "_launch_scan", lambda scan_id: None)
    yield
    app.dependency_overrides.clear()


client = TestClient(app, raise_server_exceptions=True)


def _headers(tenant, roles=("engineer",)):
    token = jwt.encode(
        {
            "sub": "dev-1",
            "roles": list(roles),
            "tenant_id": str(tenant),
            "exp": int(time.mktime((2099, 1, 1, 0, 0, 0, 0, 0, 0))),
        },
        _TEST_SECRET,
        algorithm="HS256",
    )
    return {"Authorization": f"Bearer {token}"}


def _create_project(tenant=_TENANT_A, name=None, **kw):
    body = {"name": name or f"proj-{uuid.uuid4().hex[:6]}", "environment": "production"}
    body.update(kw)
    r = client.post("/api/v1/projects", headers=_headers(tenant), json=body)
    assert r.status_code == 201, r.text
    return r.json()["data"]


def _unique_repo():
    return f"https://github.com/acme/shop-{uuid.uuid4().hex[:8]}"


def _connect(pid, tenant=_TENANT_A, url=None):
    return client.post(
        f"/api/v1/projects/{pid}/connect-repo",
        headers=_headers(tenant),
        json={"repo_url": url or _unique_repo(), "default_branch": "main"},
    )


def _run_scan(scan_id, files, commit="c" * 40):
    import asyncio
    from apps.api.src.services.repo_scan_runner import execute_scan

    # execute_scan opens its own SessionLocal (prod DB) — redirect it to test engine.
    import db.session as _sess

    real = _sess.SessionLocal
    _sess.SessionLocal = _Session
    try:
        return asyncio.run(
            execute_scan(scan_id, files_override=files, commit_override=commit)
        )
    finally:
        _sess.SessionLocal = real


# ── URL validation / SSRF ──


def test_invalid_urls_rejected():
    p = _create_project()
    for bad in [
        "ftp://github.com/acme/shop",
        "https://gitlab.com/acme/shop",
        "https://127.0.0.1/acme/shop",
        "https://localhost/acme/shop",
        "git@github.com:acme/shop.git",
        "https://user:token@github.com/acme/shop",
        "not a repo!!!",
        "https://github.com:8080/acme/shop",
    ]:
        r = client.post(
            f"/api/v1/projects/{p['id']}/connect-repo",
            headers=_headers(_TENANT_A),
            json={"repo_url": bad, "default_branch": "main"},
        )
        assert r.status_code == 422, (bad, r.text)


def test_owner_slash_repo_shorthand_accepted():
    p = _create_project()
    short = f"acme/shop-{uuid.uuid4().hex[:8]}"
    r = _connect(p["id"], url=short)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["repo_url"] == f"https://github.com/{short}"


def test_duplicate_registration_rejected():
    shared = _unique_repo()
    p1 = _create_project(name="one")
    assert _connect(p1["id"], url=shared).status_code == 200
    # Same repo on another project in the same tenant → 409
    p2 = _create_project(name="two")
    r = _connect(p2["id"], url=shared + ".git")
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "REPO_ALREADY_REGISTERED"
    # Cross-tenant registration of the same URL is allowed
    p3 = _create_project(tenant=_TENANT_B, name="three")
    r = _connect(p3["id"], tenant=_TENANT_B, url=shared)
    assert r.status_code == 200, r.text


def test_reconnect_same_url_idempotent_no_duplicate_scan():
    p = _create_project()
    r1 = _connect(p["id"])
    assert r1.status_code == 200, r1.text
    r2 = _connect(p["id"])
    assert r2.status_code == 200, r2.text
    r = client.get(f"/api/v1/projects/{p['id']}/scans", headers=_headers(_TENANT_A))
    assert r.status_code == 200
    # At most one in-flight scan (idempotent queueing)
    in_flight = [
        s for s in r.json()["data"] if s["status"] in ("queued", "in_progress")
    ]
    assert len(in_flight) <= 1


def test_validate_access_endpoint():
    p = _create_project()
    r = client.post(
        f"/api/v1/projects/{p['id']}/validate-access",
        headers=_headers(_TENANT_A),
        json={"repo_url": "https://github.com/acme/shop", "default_branch": "main"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["ok"] is True
    r = client.post(
        f"/api/v1/projects/{p['id']}/validate-access",
        headers=_headers(_TENANT_A),
        json={"repo_url": "https://evil.internal/x", "default_branch": "main"},
    )
    assert r.status_code == 422


def test_cross_tenant_project_access_denied():
    p = _create_project()
    r = client.get(f"/api/v1/projects/{p['id']}/scans", headers=_headers(_TENANT_B))
    assert r.status_code == 404


# ── Scanning → findings → incidents ──

VULN_FILES = {
    "app.py": "import pickle\ndata = pickle.loads(user_input)\n",
    "config.py": 'password = "' + "super" + 'secret123"\n',
    "deploy.yaml": "securityContext:\n  privileged: true\n",
}

CLEAN_FILES = {
    "app.py": "def add(a, b):\n    return a + b\n",
    "README.md": "# hello\n",
}


def test_initial_scan_creates_findings_and_incidents():
    p = _create_project()
    assert _connect(p["id"]).status_code == 200
    r = client.get(f"/api/v1/projects/{p['id']}/scans", headers=_headers(_TENANT_A))
    scans = r.json()["data"]
    assert len(scans) == 1 and scans[0]["trigger"] == "initial"
    result = _run_scan(scans[0]["id"], VULN_FILES, commit="a" * 40)
    assert result["ok"] is True and result["findings"] >= 3
    # Findings persisted with fingerprints
    r = client.get(f"/api/v1/projects/{p['id']}/findings", headers=_headers(_TENANT_A))
    assert r.status_code == 200
    findings = r.json()["data"]
    assert len(findings) == result["findings"]
    assert all(f["fingerprint"] for f in findings)
    assert all(f["incident_id"] for f in findings)
    # Incidents visible globally and per-project
    r = client.get(
        f"/api/v1/incidents?project_id={p['id']}", headers=_headers(_TENANT_A)
    )
    assert r.status_code == 200
    assert len(r.json()["data"]) == len(findings)
    # Scan detail reflects counts
    r = client.get(
        f"/api/v1/projects/{p['id']}/scans/{scans[0]['id']}",
        headers=_headers(_TENANT_A),
    )
    assert r.json()["data"]["status"] == "completed"


def test_rescan_deduplicates_recurring_findings():
    p = _create_project()
    assert _connect(p["id"]).status_code == 200
    scan1 = client.get(
        f"/api/v1/projects/{p['id']}/scans", headers=_headers(_TENANT_A)
    ).json()["data"][0]["id"]
    _run_scan(scan1, VULN_FILES, commit="a" * 40)
    n1 = len(
        client.get(
            f"/api/v1/projects/{p['id']}/findings", headers=_headers(_TENANT_A)
        ).json()["data"]
    )
    inc1 = len(
        client.get(
            f"/api/v1/incidents?project_id={p['id']}", headers=_headers(_TENANT_A)
        ).json()["data"]
    )
    r = client.post(f"/api/v1/projects/{p['id']}/rescan", headers=_headers(_TENANT_A))
    assert r.status_code in (200, 201), r.text
    scan2 = r.json()["data"]["id"]
    result = _run_scan(scan2, VULN_FILES, commit="b" * 40)
    assert result["new_findings"] == 0
    n2 = len(
        client.get(
            f"/api/v1/projects/{p['id']}/findings", headers=_headers(_TENANT_A)
        ).json()["data"]
    )
    inc2 = len(
        client.get(
            f"/api/v1/incidents?project_id={p['id']}", headers=_headers(_TENANT_A)
        ).json()["data"]
    )
    assert n2 == n1 and inc2 == inc1  # no duplicates


def test_fixed_finding_goes_pending_verification_not_resolved():
    p = _create_project()
    assert _connect(p["id"]).status_code == 200
    scan1 = client.get(
        f"/api/v1/projects/{p['id']}/scans", headers=_headers(_TENANT_A)
    ).json()["data"][0]["id"]
    _run_scan(scan1, VULN_FILES, commit="a" * 40)
    before = client.get(
        f"/api/v1/projects/{p['id']}/findings", headers=_headers(_TENANT_A)
    ).json()["data"]
    assert all(f["status"] == "open" for f in before)
    incident_id = before[0]["incident_id"]
    r = client.post(f"/api/v1/projects/{p['id']}/rescan", headers=_headers(_TENANT_A))
    scan2 = r.json()["data"]["id"]
    _run_scan(scan2, CLEAN_FILES, commit="c" * 40)
    after = client.get(
        f"/api/v1/projects/{p['id']}/findings", headers=_headers(_TENANT_A)
    ).json()["data"]
    assert all(f["status"] == "pending_verification" for f in after)
    # Incident itself is NOT auto-resolved — verification workflow owns that.
    r = client.get(f"/api/v1/incidents/{incident_id}", headers=_headers(_TENANT_A))
    assert r.json()["data"]["status"] != "resolved"


def test_scan_history_and_monitoring_status():
    p = _create_project()
    r = client.get(
        f"/api/v1/projects/{p['id']}/monitoring", headers=_headers(_TENANT_A)
    )
    assert r.json()["data"]["state"] == "not_configured"
    assert _connect(p["id"]).status_code == 200
    r = client.get(
        f"/api/v1/projects/{p['id']}/monitoring", headers=_headers(_TENANT_A)
    )
    assert r.json()["data"]["state"] in ("queued_for_scan", "scan_in_progress")
    scan = client.get(
        f"/api/v1/projects/{p['id']}/scans", headers=_headers(_TENANT_A)
    ).json()["data"][0]["id"]
    _run_scan(scan, CLEAN_FILES, commit="d" * 40)
    r = client.get(
        f"/api/v1/projects/{p['id']}/monitoring", headers=_headers(_TENANT_A)
    )
    body = r.json()["data"]
    assert body["state"] == "monitoring_active"
    assert body["last_commit_sha"] == "d" * 40


def test_pause_resume_and_rescan_guard():
    p = _create_project()
    assert _connect(p["id"]).status_code == 200
    r = client.post(f"/api/v1/projects/{p['id']}/pause", headers=_headers(_TENANT_A))
    assert r.status_code == 200 and r.json()["data"]["monitoring_enabled"] is False
    r = client.post(f"/api/v1/projects/{p['id']}/rescan", headers=_headers(_TENANT_A))
    assert r.status_code == 409 and r.json()["error"]["code"] == "MONITORING_PAUSED"
    r = client.post(f"/api/v1/projects/{p['id']}/resume", headers=_headers(_TENANT_A))
    assert r.status_code == 200 and r.json()["data"]["monitoring_enabled"] is True
    r = client.post(f"/api/v1/projects/{p['id']}/rescan", headers=_headers(_TENANT_A))
    assert r.status_code in (200, 201)


def test_disconnect_keeps_history():
    p = _create_project()
    assert _connect(p["id"]).status_code == 200
    scan = client.get(
        f"/api/v1/projects/{p['id']}/scans", headers=_headers(_TENANT_A)
    ).json()["data"][0]["id"]
    _run_scan(scan, VULN_FILES, commit="e" * 40)
    r = client.post(
        f"/api/v1/projects/{p['id']}/disconnect", headers=_headers(_TENANT_A)
    )
    assert r.status_code == 200
    assert r.json()["data"]["repo_url"] is None
    # History preserved for audit
    r = client.get(f"/api/v1/projects/{p['id']}/scans", headers=_headers(_TENANT_A))
    assert len(r.json()["data"]) == 1


def test_webhook_push_idempotent():
    from apps.api.src.services.repo_monitor import handle_push_event
    from apps.api.src.services.repo_urls import parse_repo_url

    p = _create_project()
    r = _connect(p["id"])
    assert r.status_code == 200, r.text
    canonical = r.json()["data"]["repo_url"]
    full_name = f"{parse_repo_url(canonical).owner}/{parse_repo_url(canonical).repo}"
    payload = {
        "repository": {"full_name": full_name},
        "ref": "refs/heads/main",
        "after": "f" * 40,
    }
    with _Session() as db:
        from db.models import Project

        proj = (
            db.query(Project)
            .filter(Project.tenant_id == _TENANT_A)
            .order_by(Project.created_at.desc())
            .first()
        )
        tid, pid = proj.tenant_id, proj.id
    # Call via fresh sessions bound to the test engine
    import db.session as _sess

    real = _sess.SessionLocal
    _sess.SessionLocal = _Session
    try:
        with _Session() as db:
            r1 = handle_push_event(db, payload, delivery_id="del-1")
        with _Session() as db:
            r2 = handle_push_event(db, payload, delivery_id="del-1")  # replay
        assert r2["deduped"] is True
        with _Session() as db:
            r3 = handle_push_event(db, payload, delivery_id="del-2")  # same SHA
        assert r3["queued"] == []
    finally:
        _sess.SessionLocal = real
    assert len(r1["queued"]) == 1


def test_scanner_unit_rules():
    from apps.api.src.services.repo_scanner import scan_local_files

    findings = scan_local_files(
        {
            "a.py": "import pickle\npickle.loads(x)\n",
            "k.yaml": "privileged: true\n",
            "requirements.txt": "flask\nrequests==2.31.0\n",
        }
    )
    rule_ids = {f.rule_id for f in findings}
    assert "sast-python-pickle" in rule_ids
    assert "iac-k8s-privileged" in rule_ids
    assert "deps-unpinned-requirement" in rule_ids
    assert scan_local_files({"ok.py": "def f():\n    return 1\n"}) == []
