"""GitHub file monitor — lifecycle no-bypass guard.

ADR-008: an incident whose verification lifecycle has a pending row may only be
resolved by the lifecycle drain/reverify on fresh post-settle telemetry. The
monitor's static ``is_fixed(content)`` match must skip such incidents (leaving
them to the lifecycle), while monitor-created incidents without a pending row
keep the historical auto-resolution behavior.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

os.environ.setdefault("SUPABASE_JWT_SECRET", "test-supabase-secret-rise-unit-tests")
os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("SLACK_SIGNING_SECRET", "test-slack-signing-secret")
os.environ.setdefault("GITHUB_WEBHOOK_SECRET", "test-github-secret")
os.environ.setdefault("ALERTMANAGER_WEBHOOK_SECRET", "test-alertmanager-secret")

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from db.base import Base
from db.models import AuditEvent, Incident, Tenant, VerificationResult

from apps.api.src.services.github_monitor import (
    FilePattern,
    _embed_sig_in_description,
    _make_source_sig,
    _run_monitor_cycle,
)

_TENANT = uuid.UUID("cccccccc-1111-2222-3333-444444444444")

_engine = create_engine(
    "sqlite:///:memory:",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
_Session = sessionmaker(autocommit=False, autoflush=False, bind=_engine)
Base.metadata.create_all(bind=_engine)

_FIXED_CONTENT = "pool = ConnectionPool(max_size=50)\n_REDIS_POOL = pool"


def _make_pattern(pattern_id: str) -> FilePattern:
    """A fixed-content pattern; distinct ids give distinct signatures so tests
    cannot shadow each other's incidents."""
    return FilePattern(
        pattern_id=pattern_id,
        file_path="apps/api/src/deps/redis.py",
        title="redis storm",
        description="d",
        severity="SEV1",
        affected_service="api-gateway",
        detect=lambda c: False,
        is_fixed=lambda c: "_REDIS_POOL" in c and "ConnectionPool" in c,
    )


@pytest.fixture(autouse=True)
def _monitor_env(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    # _run_monitor_cycle imports SessionLocal from db.session at call time;
    # redirect the source module to the in-memory test session factory.
    monkeypatch.setattr("db.session.SessionLocal", _Session)
    monkeypatch.setattr(
        "apps.api.src.services.github_monitor._get_or_create_monitor_tenant",
        lambda db: _TENANT,
    )

    def _fake_fetch(file_path, **kwargs):
        return SimpleNamespace(content=_FIXED_CONTENT, sha="abc123")

    monkeypatch.setattr(
        "apps.agents.src.nodes.github_file_fetcher.fetch_github_file_content",
        _fake_fetch,
    )


def _seed(pattern_id: str, *, with_pending: bool):
    """Tenant + monitor-managed open incident (+ optional pending lifecycle row)."""
    pattern = _make_pattern(pattern_id)
    incident_id = uuid.uuid4()
    sig = _make_source_sig(pattern.file_path, pattern.pattern_id)
    with _Session() as db:
        if db.get(Tenant, _TENANT) is None:
            db.add(Tenant(id=_TENANT, name="monitor-guard"))
            db.flush()
        db.add(
            Incident(
                id=incident_id,
                tenant_id=_TENANT,
                title="redis storm",
                description=_embed_sig_in_description("monitor-managed", sig),
                status="open",
                severity="SEV1",
            )
        )
        db.flush()
        if with_pending:
            now = datetime.now(timezone.utc)
            db.add(
                VerificationResult(
                    id=uuid.uuid4(),
                    tenant_id=_TENANT,
                    incident_id=incident_id,
                    status="failed",
                    checks=[],
                    checked_at=now,
                    lifecycle_state="pending",
                    fix_completed_at=now,
                    settle_deadline=now + timedelta(seconds=3600),
                    commit_sha="c" * 40,
                    attempts=1,
                )
            )
        db.commit()
    return incident_id


def _auto_resolve_events(db, incident_id):
    return (
        db.execute(
            select(AuditEvent).where(
                AuditEvent.incident_id == incident_id,
                AuditEvent.action == "incident.auto_resolved_by_monitor",
            )
        )
        .scalars()
        .all()
    )


def test_monitor_skips_resolution_while_lifecycle_pending():
    pattern = _make_pattern("guard_pending")
    incident_id = _seed("guard_pending", with_pending=True)

    asyncio.run(_run_monitor_cycle([pattern]))

    with _Session() as db:
        inc = db.get(Incident, incident_id)
        assert inc.status == "open", "monitor must not bypass pending lifecycle"
        assert _auto_resolve_events(db, incident_id) == []
        row = (
            db.execute(
                select(VerificationResult).where(
                    VerificationResult.incident_id == incident_id
                )
            )
            .scalars()
            .first()
        )
        assert row.lifecycle_state == "pending"


def test_monitor_still_auto_resolves_without_pending_row():
    pattern = _make_pattern("guard_open")
    incident_id = _seed("guard_open", with_pending=False)

    asyncio.run(_run_monitor_cycle([pattern]))

    with _Session() as db:
        inc = db.get(Incident, incident_id)
        assert inc.status == "resolved" and inc.resolved_at is not None
        events = _auto_resolve_events(db, incident_id)
        assert len(events) == 1
