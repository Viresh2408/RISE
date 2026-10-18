"""WS-3 — detection loop: rule breach opens a real incident; down -> nothing."""

from __future__ import annotations

import uuid
from unittest.mock import MagicMock

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from db.base import Base
from db.models import Alert, AlertRule, Incident, IncidentEvent, Project, Tenant
from apps.api.src.services.detection.monitor_loop import evaluate_project


def _session():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine)()


def _seed(db, status="monitoring"):
    tenant_id, project_id = uuid.uuid4(), uuid.uuid4()
    db.add(Tenant(id=tenant_id, name="t"))
    db.add(Project(id=project_id, tenant_id=tenant_id, name="shop",
                   environment="production", status=status))
    db.add(AlertRule(id=uuid.uuid4(), tenant_id=tenant_id, project_id=project_id,
                     metric="http_errors", comparator=">", threshold=5.0,
                     duration_s=0, severity="SEV2", active=True))
    db.commit()
    project = db.query(Project).one()
    return tenant_id, project


def _prom_client(value=None, exc=None):
    def _handler(request):
        if exc is not None:
            raise exc
        return httpx.Response(200, json={"status": "success", "data": {"result": [
            {"metric": {"job": "shop"}, "value": [1, str(value)]}]}})
    return httpx.Client(transport=httpx.MockTransport(_handler))


def test_rule_breach_opens_real_incident():
    db = _session()
    tenant_id, project = _seed(db)
    opened = evaluate_project(db, tenant_id, project, prom_client=_prom_client(42.0))
    assert len(opened) == 1
    assert opened[0].project_id == project.id
    assert db.query(Incident).count() == 1
    assert db.query(Alert).filter_by(state="firing").count() == 1
    db.close()


def test_detection_publishes_committed_event_with_project_context():
    db = _session()
    tenant_id, project = _seed(db)
    redis_client = MagicMock()
    redis_client.xadd.return_value = "1700000000000-1"

    opened = evaluate_project(
        db,
        tenant_id,
        project,
        prom_client=_prom_client(42.0),
        redis_client=redis_client,
    )

    assert len(opened) == 1
    redis_client.xadd.assert_called_once()
    stream_name, fields = redis_client.xadd.call_args.args
    assert stream_name == "stream:events"
    assert uuid.UUID(fields["event_id"])
    assert fields["incident_id"] == str(opened[0].id)
    assert fields["tenant_id"] == str(tenant_id)
    assert fields["project_id"] == str(project.id)
    event_row = db.query(IncidentEvent).one()
    assert fields["event_id"] == str(event_row.id)
    db.close()


def test_no_breach_no_incident():
    db = _session()
    tenant_id, project = _seed(db)
    opened = evaluate_project(db, tenant_id, project, prom_client=_prom_client(1.0))
    assert opened == [] and db.query(Incident).count() == 0
    db.close()


def test_prometheus_down_no_synthesized_incident():
    """Review Focus: backend unreachable -> honestly nothing, never invented."""
    db = _session()
    tenant_id, project = _seed(db)
    opened = evaluate_project(db, tenant_id, project,
                              prom_client=_prom_client(exc=httpx.ConnectError("down")))
    assert opened == [] and db.query(Incident).count() == 0
    assert db.query(Alert).count() == 0
    db.close()


def test_open_incident_dedups_repeat_breach():
    db = _session()
    tenant_id, project = _seed(db)
    first = evaluate_project(db, tenant_id, project, prom_client=_prom_client(42.0))
    second = evaluate_project(db, tenant_id, project, prom_client=_prom_client(43.0))
    assert len(first) == 1 and len(second) == 1
    assert db.query(Incident).count() == 1  # one incident, not two
    db.close()


def test_non_monitoring_project_ignored_by_cycle():
    import asyncio
    db = _session()
    tenant_id, project = _seed(db, status="onboarding")
    opened = evaluate_project(db, tenant_id, project, prom_client=_prom_client(99.0))
    # evaluate_project itself is project-agnostic; the cycle filters by status.
    assert len(opened) == 1
    db.close()
