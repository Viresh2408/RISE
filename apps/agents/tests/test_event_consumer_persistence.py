"""Persisted-reference validation for the stream:events consumer (P0.4).

Covers the guard that ``_consume_events_once`` now enables in production: an
event may only start a graph run when its persisted ``IncidentEvent`` and
``Incident`` belong to the asserted tenant.  A pre-project incident (no
``project_id`` on either side) is accepted — ``publish_event`` documents an
empty ``project_id`` as the legacy contract — while an asserted-but-wrong
project is rejected.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from db.base import Base
from db.models import Incident, IncidentEvent, Project, Tenant
from apps.agents.src.workers.event_consumer import (
    _validate_persisted_references,
    _validate_references_in_tenant_scope,
)


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _seed(db, *, project_row=True, incident_project=True):
    tid = uuid.uuid4()
    db.add(Tenant(id=tid, name=f"tenant-{tid}"))
    pid = uuid.uuid4() if (project_row or incident_project) else None
    if project_row and pid is not None:
        db.add(Project(id=pid, tenant_id=tid, name="p", environment="production"))
    iid = uuid.uuid4()
    db.add(
        Incident(
            id=iid,
            tenant_id=tid,
            project_id=pid if incident_project else None,
            title="incident",
            description="d",
            status="open",
            severity="SEV2",
        )
    )
    eid = uuid.uuid4()
    db.add(
        IncidentEvent(
            id=eid,
            tenant_id=tid,
            incident_id=iid,
            source="test",
            raw_payload={},
        )
    )
    db.flush()
    return tid, pid, iid, eid


def test_validation_accepts_fully_matching_envelope(db):
    tid, pid, iid, eid = _seed(db)
    _validate_persisted_references(
        db, tenant_id=tid, incident_id=iid, event_id=eid, project_id=pid
    )


def test_validation_accepts_pre_project_envelope(db):
    tid, _pid, iid, eid = _seed(db, project_row=False, incident_project=False)
    _validate_persisted_references(
        db, tenant_id=tid, incident_id=iid, event_id=eid, project_id=None
    )


def test_validation_rejects_event_for_other_tenant(db):
    _tid, _pid, iid, eid = _seed(db)
    with pytest.raises(ValueError, match="persisted incident event not found"):
        _validate_persisted_references(
            db,
            tenant_id=uuid.uuid4(),
            incident_id=iid,
            event_id=eid,
            project_id=None,
        )


def test_validation_rejects_project_mismatch(db):
    tid, _pid, iid, eid = _seed(db)
    with pytest.raises(ValueError, match="does not match incident project"):
        _validate_persisted_references(
            db,
            tenant_id=tid,
            incident_id=iid,
            event_id=eid,
            project_id=uuid.uuid4(),
        )


def test_validation_rejects_missing_project_row(db):
    tid, pid, iid, eid = _seed(db, project_row=False, incident_project=True)
    with pytest.raises(ValueError, match="persisted project not found"):
        _validate_persisted_references(
            db, tenant_id=tid, incident_id=iid, event_id=eid, project_id=pid
        )


class _Result:
    def __init__(self, value):
        self._value = value

    def scalar_one_or_none(self):
        return self._value


class _Dialect:
    name = "postgresql"


class _Bind:
    dialect = _Dialect()


class _FakePgSession:
    """Minimal Postgres-dialect session: records set_config, returns queued rows."""

    def __init__(self, results):
        self.info = {}
        self._bind = _Bind()
        self._results = list(results)
        self._tx = False
        self.set_configs = []

    def get_bind(self):
        return self._bind

    def execute(self, statement, params=None):
        if "set_config" in str(statement):
            self.set_configs.append(params["tenant_id"] if params else "")
            self._tx = True
            return _Result(None)
        self._tx = True
        return _Result(self._results.pop(0))

    def in_transaction(self):
        return self._tx

    def is_active(self):
        return True

    def rollback(self):
        self._tx = False


def test_validation_runs_inside_tenant_rls_scope():
    tid, pid, iid, eid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    fake = _FakePgSession(
        [
            object(),  # IncidentEvent
            SimpleNamespace(project_id=pid),  # Incident
            object(),  # Project
        ]
    )
    _validate_references_in_tenant_scope(
        fake, tenant_id=tid, incident_id=iid, event_id=eid, project_id=pid
    )
    assert fake.set_configs == [str(tid), ""]  # set on enter, cleared on exit
    assert fake.info == {}


def test_tenant_scope_is_cleared_when_validation_fails():
    tid, iid, eid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    fake = _FakePgSession([None])  # event row missing -> ValueError
    with pytest.raises(ValueError, match="persisted incident event not found"):
        _validate_references_in_tenant_scope(
            fake, tenant_id=tid, incident_id=iid, event_id=eid, project_id=None
        )
    assert fake.info == {}
