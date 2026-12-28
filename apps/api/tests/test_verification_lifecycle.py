"""T1 — verification lifecycle: post-settle, measurement-gated resolution.

Regression coverage:
1. Pre-settle approval of a project incident produces a PENDING lifecycle row
   anchored to the fix (commit SHA + fix timestamp + settle deadline) and never
   resolves the incident at approval time.
2. A post-settle fresh successful telemetry read resolves the incident, with an
   audit event and the audit hash chain intact.
3. Unavailable / stale telemetry never counts as success; attempts are bounded
   and exhaustion routes to manual review (without resolution).
4. A genuinely measured post-settle failure marks the lifecycle ``failed`` —
   also without resolution.
5. Manual PATCH cannot bypass a pending verification lifecycle (409), but
   manual review is possible after the lifecycle reaches a terminal state.
6. The reverify endpoint is tenant/approver-authorized, refuses pre-deadline
   re-checks, and resolves only on a fresh passing verification.
7. Audit integrity (hash chain) across lifecycle writes.
"""

from __future__ import annotations

import os
import time
import uuid
from datetime import datetime, timedelta, timezone

os.environ.setdefault("SUPABASE_JWT_SECRET", "test-supabase-secret-rise-unit-tests")
os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("SLACK_SIGNING_SECRET", "test-slack-signing-secret")
os.environ.setdefault("GITHUB_WEBHOOK_SECRET", "test-github-secret")
os.environ.setdefault("ALERTMANAGER_WEBHOOK_SECRET", "test-alertmanager-secret")

import jwt
import pytest

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import db.models as models
from db.base import Base
from db.models import (
    Approval,
    Comment,
    Incident,
    Project,
    RemediationAction,
    Tenant,
    VerificationResult,
)
from apps.api.src.deps.db import get_db
from apps.api.src.deps.redis import get_redis_client

from fastapi.testclient import TestClient
from apps.api.src.main import app

_TEST_SECRET = "test-supabase-secret-rise-unit-tests"
_TENANT = uuid.UUID("bbbbbbbb-1111-2222-3333-444444444444")
_TENANT_B = uuid.UUID("bbbbbbbb-aaaa-2222-3333-444444444444")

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


_redis_mock = None


class _FakeRedis:
    """Minimal redis-like stub for the resource locks."""

    def get(self, key):
        return None

    def set(self, key, value, **kwargs):
        return True

    def setex(self, key, ttl, value):
        return True

    def delete(self, key):
        return True

    def exists(self, key):
        return False

    def ttl(self, key):
        return -2


def _override_redis():
    yield _FakeRedis()


@pytest.fixture(autouse=True)
def _inject_overrides():
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_redis_client] = _override_redis
    yield
    app.dependency_overrides.clear()


client = TestClient(app, raise_server_exceptions=True)


def _token(roles, tenant_id):
    return jwt.encode(
        {
            "sub": "lifecycle-tester",
            "roles": roles,
            "tenant_id": str(tenant_id),
            "exp": int(time.mktime((2099, 1, 1, 0, 0, 0, 0, 0, 0))),
        },
        _TEST_SECRET,
        algorithm="HS256",
    )


def _approver_headers(tenant_id=_TENANT):
    return {
        "Authorization": f"Bearer {_token(['approver'], tenant_id)}",
        "Idempotency-Key": str(uuid.uuid4()),
    }


def _viewer_headers(tenant_id=_TENANT):
    return {
        "Authorization": f"Bearer {_token(['viewer'], tenant_id)}",
        "Idempotency-Key": str(uuid.uuid4()),
    }


_REAL_PR_URL = "https://github.com/Viresh2408/RISE/pull/77"
_HOLD_SETTLE = (
    3600.0  # long settle window: an approval-time read can never be post-settle
)


@pytest.fixture(autouse=True)
def _long_settle_window(monkeypatch):
    """Force a long settle window so approval-time verification is provably
    pre-settle regardless of environment defaults."""
    monkeypatch.setattr(
        "apps.api.src.services.verification_lifecycle.get_settle_window_s",
        lambda: _HOLD_SETTLE,
    )


def _fake_pr_verify(monkeypatch):
    async def _verify(pr_identifier, **kwargs):
        return {
            "verified": True,
            "pr_number": 77,
            "state": "open",
            "html_url": _REAL_PR_URL,
            "title": "fix",
            "reason": "open",
        }

    monkeypatch.setattr(
        "apps.agents.src.nodes.verification.verify_github_pr_live", _verify
    )


def _fake_commit(monkeypatch):
    async def _commit(
        incident_id, incident_title, target_file, validated_diff=None, **kwargs
    ):
        return {
            "success": True,
            "commit_sha": "c" * 40,
            "commit_url": "https://github.com/x/y/commit/" + "c" * 40,
            "commit_message": "fix",
            "commit_timestamp": "2026-10-17T00:00:00+00:00",
            "file": target_file,
            "file_modified": target_file,
            "branch": "fix/lifecycle",
            "pr_url": _REAL_PR_URL,
            "pr_number": 77,
            "html_url": _REAL_PR_URL,
            "diff_source": "grounded",
        }

    monkeypatch.setattr(
        "apps.api.src.services.github_service.commit_remediation_to_github", _commit
    )


_DIFF = "@@ -1,2 +1,2 @@\n-old\n+new\n"


def _seed_project_incident(
    *,
    with_lifecycle: bool = False,
    deadline: datetime | None = None,
    lifecycle: str | None = "pending",
    attempts: int = 1,
):
    """Tenant + project (health-configured) + incident + pending-approval action.

    Returns (incident_id, action_id).
    """
    incident_id, action_id = uuid.uuid4(), uuid.uuid4()
    project_id = uuid.uuid4()
    with _Session() as db:
        if db.get(Tenant, _TENANT) is None:
            db.add(Tenant(id=_TENANT, name="lifecycle"))
            db.flush()
        db.add(
            Project(
                id=project_id,
                tenant_id=_TENANT,
                name="svc",
                environment="staging",
                health_config={
                    "error_query": "rate(http_errors_total[5m])",
                    "error_threshold": 1.0,
                },
            )
        )
        db.flush()
        db.add(
            Incident(
                id=incident_id,
                tenant_id=_TENANT,
                project_id=project_id,
                title="p99 breach",
                description="",
                status="investigating",
                severity="SEV2",
            )
        )
        db.flush()
        db.add(
            RemediationAction(
                id=action_id,
                tenant_id=_TENANT,
                incident_id=incident_id,
                action_type="code_fix_pr",
                action_plan={
                    "action_type": "code_fix_pr",
                    "action_steps": [
                        {
                            "tool": "code_fix_pr",
                            "params": {
                                "file": "apps/api/src/deps/redis.py",
                                "diff": _DIFF,
                            },
                        }
                    ],
                    "rollback_plan": [{"tool": "revert_pr", "params": {}}],
                    "plan_rationale": "lifecycle fix",
                },
                risk_tier="medium",
                status="pending_approval",
            )
        )
        if with_lifecycle:
            now = datetime.now(timezone.utc)
            dl = deadline if deadline is not None else now - timedelta(seconds=1)
            db.add(
                VerificationResult(
                    id=uuid.uuid4(),
                    tenant_id=_TENANT,
                    incident_id=incident_id,
                    status="failed",
                    checks=[
                        {
                            "name": "prometheus_recovery",
                            "result": "fail",
                            "value": "samples pre-date the settle window",
                            "threshold": "post_settle_live_recovery",
                        }
                    ],
                    checked_at=now - timedelta(seconds=_HOLD_SETTLE),
                    lifecycle_state=lifecycle if lifecycle else None,
                    fix_completed_at=now - timedelta(seconds=_HOLD_SETTLE),
                    settle_deadline=dl,
                    commit_sha="c" * 40,
                    attempts=attempts,
                )
            )
        db.commit()
    return incident_id, action_id


def _row(db, incident_id):
    return (
        db.execute(
            select(VerificationResult)
            .where(VerificationResult.incident_id == incident_id)
            .order_by(VerificationResult.checked_at.desc())
        )
        .scalars()
        .first()
    )


def _approve(incident_id, action_id, headers=None):
    return client.post(
        f"/api/v1/incidents/{incident_id}/actions/{action_id}/approve",
        headers=headers or _approver_headers(),
        json={"note": "approve lifecycle"},
    )


# ── 1. Approval-time verification of a project incident is pre-settle → pending


def test_pre_settle_approval_persists_pending_anchor_and_does_not_resolve(monkeypatch):
    _fake_pr_verify(monkeypatch)
    _fake_commit(monkeypatch)
    incident_id, action_id = _seed_project_incident()

    resp = _approve(incident_id, action_id)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["verification_state"] == "pending_settlement"
    assert data["status"] == "requires_human"
    assert data["reverify_after"] is not None

    with _Session() as db:
        inc = db.get(Incident, incident_id)
        assert inc.status == "investigating"  # NOT resolved pre-settle
        row = _row(db, incident_id)
        assert row is not None
        assert row.lifecycle_state == "pending"
        assert row.commit_sha == "c" * 40  # fix anchor persisted
        assert row.fix_completed_at is not None
        assert row.settle_deadline is not None
        assert row.attempts == 1
        # The durable decision still records its approval anchor.
        approval = (
            db.execute(select(Approval).where(Approval.action_id == action_id))
            .scalars()
            .first()
        )
        assert approval is not None and approval.decision == "approved"


# ── 2. Outcome classification (pure) — PR-failure detection never
#      string-matches the check value (which varies per failure reason).


def test_classifier_detects_github_failure_by_check_result_field():
    from apps.api.src.services.verification_lifecycle import classify_approval_outcome

    failed_check = {
        "status": "failed",
        "checks": [
            {
                "name": "github_pr_verification",
                "result": "fail",
                "value": "PR #5 re-fetched from GitHub has state 'closed' (expected 'open')",
            },
        ],
    }
    assert classify_approval_outcome(failed_check, deadline_passed=False) == "failed"
    assert classify_approval_outcome(failed_check, deadline_passed=True) == "failed"

    inconclusive = {
        "status": "inconclusive",
        "checks": [
            {
                "name": "github_pr_verification",
                "result": "pass",
                "value": "PR #6 verified open on GitHub",
            },
            {"name": "metric_completeness", "result": "fail", "value": "missing_data"},
        ],
    }
    assert classify_approval_outcome(inconclusive, deadline_passed=False) == "pending"

    measured_failure = {
        "status": "failed",
        "checks": [
            {
                "name": "github_pr_verification",
                "result": "pass",
                "value": "PR #7 verified open on GitHub",
            },
            {
                "name": "prometheus_recovery",
                "result": "fail",
                "value": "live error signal 4.2 above threshold 1.0, post-settle",
            },
        ],
    }
    assert classify_approval_outcome(measured_failure, deadline_passed=True) == "failed"


def test_non_project_pr_verified_resolves_with_lifecycle_row(monkeypatch):
    _fake_pr_verify(monkeypatch)
    _fake_commit(monkeypatch)
    incident_id = uuid.uuid4()
    action_id = uuid.uuid4()
    with _Session() as db:
        if db.get(Tenant, _TENANT) is None:
            db.add(Tenant(id=_TENANT, name="lifecycle"))
        db.add(
            Incident(
                id=incident_id,
                tenant_id=_TENANT,
                title="mystery",
                status="investigating",
                severity="SEV3",
            )
        )
        db.flush()
        db.add(
            RemediationAction(
                id=action_id,
                tenant_id=_TENANT,
                incident_id=incident_id,
                action_type="code_fix_pr",
                action_plan={
                    "action_type": "code_fix_pr",
                    "action_steps": [
                        {
                            "tool": "code_fix_pr",
                            "params": {"file": "x.py", "diff": _DIFF},
                        }
                    ],
                    "rollback_plan": [{"tool": "revert_pr", "params": {}}],
                    "plan_rationale": "plain fix",
                },
                risk_tier="medium",
                status="pending_approval",
            )
        )
        db.commit()

    resp = _approve(incident_id, action_id)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["status"] == "approved"
    assert data["execution_status"] == "verified_success"
    assert data["verification_state"] == "resolved"

    with _Session() as db:
        inc = db.get(Incident, incident_id)
        assert inc.status == "resolved" and inc.resolved_at is not None
        row = _row(db, incident_id)
        assert row.lifecycle_state == "resolved" and row.status in ("passed", "pass")


# ── 3. Post-settle recovery resolves; chain intact


def _recovered_probe(recovered: bool, reason: str):
    def _probe(*args, **kwargs):
        return {"recovered": recovered, "reason": reason, "samples": []}

    return _probe


def test_post_settle_recovery_resolves_and_keeps_audit_chain_intact(monkeypatch):
    import asyncio

    incident_id, _action = _seed_project_incident(
        with_lifecycle=True, deadline=datetime.now(timezone.utc) - timedelta(seconds=5)
    )
    monkeypatch.setattr(
        "apps.api.src.services.verification_lifecycle.verify_recovery_live",
        _recovered_probe(
            True, "live error signal 0.0 within threshold 1.0, post-settle"
        ),
    )

    from apps.api.src.services.verification_lifecycle import drain_due_verifications

    with _Session() as db:
        outcomes = asyncio.run(drain_due_verifications(db))
        assert outcomes and outcomes[0]["outcome"] == "passed"

        inc = db.get(Incident, incident_id)
        assert inc.status == "resolved" and inc.resolved_at is not None
        row = _row(db, incident_id)
        assert row.lifecycle_state == "resolved" and row.status in ("passed", "pass")
        assert (
            db.execute(select(Comment).where(Comment.incident_id == incident_id))
            .scalars()
            .first()
            is not None
        )

        ok, _event, _msg = models.verify_hash_chain(db, _TENANT)
        assert ok, "audit chain must remain intact after automated resolution"


# ── 4. Unavailable telemetry: never success, bounded attempts, manual handoff


def test_unavailable_telemetry_never_resolves_and_exhausts_attempts(monkeypatch):
    import asyncio

    incident_id, _action = _seed_project_incident(
        with_lifecycle=True, deadline=datetime.now(timezone.utc) - timedelta(seconds=5)
    )
    monkeypatch.setattr(
        "apps.api.src.services.verification_lifecycle.verify_recovery_live",
        _recovered_probe(
            False, "source unavailable: connection refused for async_client.get"
        ),
    )

    from apps.api.src.services.verification_lifecycle import (
        recheck_pending_verification,
    )

    with _Session() as db:
        row = _row(db, incident_id)
        r1 = asyncio.run(
            recheck_pending_verification(db, verification_id=row.id, tenant_id=_TENANT)
        )
        assert r1["outcome"] == "pending"
        r2 = asyncio.run(
            recheck_pending_verification(db, verification_id=row.id, tenant_id=_TENANT)
        )
        assert r2["outcome"] == "exhausted"

        db.expire_all()
        inc = db.get(Incident, incident_id)
        assert inc.status == "investigating"  # never resolved on missing evidence
        refreshed = db.get(VerificationResult, row.id)
        assert refreshed.lifecycle_state == "exhausted"
        assert refreshed.status in ("inconclusive",)
        assert refreshed.attempts == 3
        ok, _e, _m = models.verify_hash_chain(db, _TENANT)
        assert ok


def test_measured_not_recovered_marks_failed_without_resolution(monkeypatch):
    import asyncio

    incident_id, _action = _seed_project_incident(
        with_lifecycle=True, deadline=datetime.now(timezone.utc) - timedelta(seconds=5)
    )
    monkeypatch.setattr(
        "apps.api.src.services.verification_lifecycle.verify_recovery_live",
        _recovered_probe(
            False, "live error signal 4.2 above threshold 1.0, post-settle"
        ),
    )

    from apps.api.src.services.verification_lifecycle import (
        recheck_pending_verification,
    )

    with _Session() as db:
        row = _row(db, incident_id)
        result = asyncio.run(
            recheck_pending_verification(db, verification_id=row.id, tenant_id=_TENANT)
        )
        assert result["outcome"] == "failed"

        db.expire_all()
        inc = db.get(Incident, incident_id)
        assert inc.status == "investigating"
        assert db.get(VerificationResult, row.id).lifecycle_state == "failed"
        assert db.get(VerificationResult, row.id).status == "failed"


# ── 5. Settle window fidelity + manual-bypass guard


def test_drain_ignores_not_due_rows(monkeypatch):
    import asyncio

    future = datetime.now(timezone.utc) + timedelta(seconds=900)
    incident_id, _a = _seed_project_incident(with_lifecycle=True, deadline=future)
    monkeypatch.setattr(
        "apps.api.src.services.verification_lifecycle.verify_recovery_live",
        _recovered_probe(True, "should not be consulted before the deadline"),
    )
    from apps.api.src.services.verification_lifecycle import drain_due_verifications

    with _Session() as db:
        outcomes = asyncio.run(drain_due_verifications(db))
        assert all(o["outcome"] == "not_due" for o in outcomes)
    with _Session() as db2:
        assert db2.get(Incident, incident_id).status == "investigating"


def test_manual_patch_cannot_bypass_pending_verification(monkeypatch):
    import asyncio

    past = datetime.now(timezone.utc) - timedelta(seconds=5)
    incident_id, _a = _seed_project_incident(with_lifecycle=True, deadline=past)

    resp = client.patch(
        f"/api/v1/incidents/{incident_id}",
        headers=_approver_headers(),
        json={"status": "resolved", "resolution_note": "manual review after lifecycle"},
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["error"]["code"] == "VERIFICATION_REQUIRED"

    # After the lifecycle reaches a terminal (exhausted) state, manual review
    # resolution is the escape hatch.
    from apps.api.src.services.verification_lifecycle import (
        recheck_pending_verification,
    )

    monkeypatch.setattr(
        "apps.api.src.services.verification_lifecycle.verify_recovery_live",
        _recovered_probe(False, "source unavailable: probe unavailable"),
    )
    with _Session() as db:
        row = _row(db, incident_id)
        asyncio.run(
            recheck_pending_verification(db, verification_id=row.id, tenant_id=_TENANT)
        )
        asyncio.run(
            recheck_pending_verification(db, verification_id=row.id, tenant_id=_TENANT)
        )

    resp = client.patch(
        f"/api/v1/incidents/{incident_id}",
        headers=_approver_headers(),
        json={"status": "resolved", "resolution_note": "manual review after lifecycle"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["status"] == "resolved"


# ── 6. Reverify endpoint authz + settle-window fidelity


def test_recheck_awaits_async_recovery_probe():
    """Production probe (verify_recovery_live) is async — recheck must await it."""
    import asyncio

    incident_id, _a = _seed_project_incident(
        with_lifecycle=True, deadline=datetime.now(timezone.utc) - timedelta(seconds=5)
    )
    from apps.api.src.services.verification_lifecycle import (
        recheck_pending_verification,
    )

    async def async_probe(*args, **kwargs):
        return {"recovered": True, "reason": "async probe recovered", "samples": []}

    with _Session() as db:
        row = _row(db, incident_id)
        result = asyncio.run(
            recheck_pending_verification(
                db,
                verification_id=row.id,
                tenant_id=_TENANT,
                recovery_probe=async_probe,
            )
        )
    assert result["outcome"] == "passed", result
    with _Session() as db:
        inc = db.get(Incident, incident_id)
        assert inc.status == "resolved" and inc.resolved_at is not None


def test_reverify_endpoint_refuses_pre_deadline_check(monkeypatch):
    future = datetime.now(timezone.utc) + timedelta(seconds=900)
    incident_id, _a = _seed_project_incident(with_lifecycle=True, deadline=future)
    monkeypatch.setattr(
        "apps.api.src.services.verification_lifecycle.verify_recovery_live",
        _recovered_probe(True, "must not run pre-deadline"),
    )
    resp = client.post(
        f"/api/v1/incidents/{incident_id}/verification/reverify",
        headers=_approver_headers(),
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["error"]["code"] == "SETTLE_WINDOW_NOT_ELAPSED"


def test_reverify_endpoint_requires_approver_and_tenant(monkeypatch):
    dead = datetime.now(timezone.utc) - timedelta(seconds=5)
    incident_id, _a = _seed_project_incident(with_lifecycle=True, deadline=dead)

    # Viewer role -> forbidden
    viewer = client.post(
        f"/api/v1/incidents/{incident_id}/verification/reverify",
        headers=_viewer_headers(),
    )
    assert viewer.status_code == 403

    monkeypatch.setattr(
        "apps.api.src.services.verification_lifecycle.verify_recovery_live",
        _recovered_probe(
            True, "live error signal 0.0 within threshold 1.0, post-settle"
        ),
    )

    # Foreign tenant approver -> not found
    foreign = client.post(
        f"/api/v1/incidents/{incident_id}/verification/reverify",
        headers=_approver_headers(tenant_id=_TENANT_B),
    )
    assert foreign.status_code == 404

    # Same-tenant approver without pending row -> 409 NO_PENDING_VERIFICATION
    other_incident = uuid.uuid4()
    with _Session() as db:
        if db.get(Tenant, _TENANT) is not None:
            db.add(
                Incident(
                    id=other_incident,
                    tenant_id=_TENANT,
                    title="no pending",
                    status="open",
                    severity="SEV3",
                )
            )
            db.commit()
    missing = client.post(
        f"/api/v1/incidents/{other_incident}/verification/reverify",
        headers=_approver_headers(),
    )
    assert missing.status_code == 409
    assert missing.json()["error"]["code"] == "NO_PENDING_VERIFICATION"

    # Authorized + past-deadline re-check resolves on a fresh passing read.
    ok = client.post(
        f"/api/v1/incidents/{incident_id}/verification/reverify",
        headers=_approver_headers(),
    )
    assert ok.status_code == 200, ok.text
    body = ok.json()["data"]
    assert body["outcome"] == "passed"
    assert body["lifecycle"]["verification_state"] == "resolved"
    with _Session() as db:
        assert db.get(Incident, incident_id).status == "resolved"


# ── 7. Drain is wired into the detection cycle and is outage-safe


def test_detect_loop_cycle_calls_drain_without_breaking(monkeypatch):
    """The cycle must invoke the drain and keep detecting when it fails."""
    from apps.api.src.services.detection import monitor_loop

    called = {"n": 0}

    def _boom(db=None, **kwargs):
        called["n"] += 1
        raise RuntimeError("simulated drain outage")

    monkeypatch.setenv("DETECTION_LOOP_INTERVAL_SECONDS", "1")
    monkeypatch.setattr(
        "apps.api.src.services.verification_lifecycle.drain_due_verifications", _boom
    )
    # _run_detection_cycle imports SessionLocal from db.session at call time,
    # so redirect the source module to the in-memory test session factory.
    monkeypatch.setattr("db.session.SessionLocal", _Session)

    import asyncio

    asyncio.run(monitor_loop._run_detection_cycle())
    assert called["n"] == 1


# ── 8. The GitHub file monitor cannot bypass a pending lifecycle row


def test_github_monitor_cannot_resolve_incident_with_pending_lifecycle(monkeypatch):
    """ADR-008 no-bypass: a static file-content fix match must never resolve an
    incident whose verification lifecycle is pending — only fresh post-settle
    telemetry measured by the lifecycle drain/reverify may resolve it."""
    import asyncio
    from types import SimpleNamespace

    from db.models import AuditEvent

    from apps.api.src.services.github_monitor import (
        FilePattern,
        _embed_sig_in_description,
        _make_source_sig,
        _run_monitor_cycle,
    )

    # 1. Approve a project incident fix → pending lifecycle row (pre-settle).
    _fake_pr_verify(monkeypatch)
    _fake_commit(monkeypatch)
    incident_id, _action = _seed_project_incident(with_lifecycle=False)
    response = _approve(incident_id, _action)
    assert response.status_code == 200, response.text
    assert response.json()["data"]["verification_state"] == "pending_settlement"
    with _Session() as db:
        assert db.get(Incident, incident_id).status == "investigating"

    # 2. Make the incident look managed by the monitor for a pattern whose file
    #    now contains the fix.
    sig = _make_source_sig("apps/api/src/deps/redis.py", "redis_no_pool")
    with _Session() as db:
        inc = db.get(Incident, incident_id)
        inc.description = _embed_sig_in_description("monitor-managed", sig)
        db.commit()

    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    # _run_monitor_cycle imports SessionLocal from db.session at call time;
    # redirect the source module to the in-memory test session factory.
    monkeypatch.setattr("db.session.SessionLocal", _Session)
    monkeypatch.setattr(
        "apps.api.src.services.github_monitor._get_or_create_monitor_tenant",
        lambda db: _TENANT,
    )

    def _fake_fetch(file_path, **kwargs):
        return SimpleNamespace(
            content="pool = ConnectionPool(max_size=50)\n_REDIS_POOL = pool",
            sha="abc123",
        )

    monkeypatch.setattr(
        "apps.agents.src.nodes.github_file_fetcher.fetch_github_file_content",
        _fake_fetch,
    )

    pattern = FilePattern(
        pattern_id="redis_no_pool",
        file_path="apps/api/src/deps/redis.py",
        title="t",
        description="d",
        severity="SEV1",
        affected_service="api-gateway",
        detect=lambda c: False,
        is_fixed=lambda c: "_REDIS_POOL" in c and "ConnectionPool" in c,
    )
    asyncio.run(_run_monitor_cycle([pattern]))

    # 3. The monitor must NOT have resolved the incident.
    with _Session() as db:
        inc = db.get(Incident, incident_id)
        assert (
            inc.status == "investigating"
        ), "monitor must not bypass pending lifecycle"
        row = _row(db, incident_id)
        assert row.lifecycle_state == "pending"
        auto_resolved = (
            db.execute(
                select(AuditEvent).where(
                    AuditEvent.incident_id == incident_id,
                    AuditEvent.action == "incident.auto_resolved_by_monitor",
                )
            )
            .scalars()
            .all()
        )
        assert auto_resolved == []
        ok, _event, _msg = models.verify_hash_chain(db, _TENANT)
        assert ok

    # 4. The lifecycle still owns resolution: post-settle fresh success resolves.
    monkeypatch.setattr(
        "apps.api.src.services.verification_lifecycle.verify_recovery_live",
        _recovered_probe(
            True, "live error signal 0.0 within threshold 1.0, post-settle"
        ),
    )
    with _Session() as db:
        row = _row(db, incident_id)
        row.settle_deadline = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()

    from apps.api.src.services.verification_lifecycle import drain_due_verifications

    with _Session() as db:
        outcomes = asyncio.run(drain_due_verifications(db))
        assert outcomes and outcomes[0]["outcome"] == "passed"
        inc = db.get(Incident, incident_id)
        assert inc.status == "resolved" and inc.resolved_at is not None
        resolved_events = (
            db.execute(
                select(AuditEvent).where(
                    AuditEvent.incident_id == incident_id,
                    AuditEvent.action == "incident.verification_resolved",
                )
            )
            .scalars()
            .all()
        )
        assert len(resolved_events) == 1
        ok, _event, _msg = models.verify_hash_chain(db, _TENANT)
        assert ok
