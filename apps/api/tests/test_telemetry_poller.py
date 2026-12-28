"""WS-2 — telemetry poller: real scrape -> HealthSnapshot; down -> unavailable."""

from __future__ import annotations

import uuid

import httpx
import pytest


def _ok_client(payload):
    def _handler(request):
        return httpx.Response(200, json={"status": "success", "data": payload})
    return httpx.Client(transport=httpx.MockTransport(_handler))


def test_scraped_metric_builds_healthy_snapshot():
    from apps.api.src.services.telemetry.poller import query_health
    snap = query_health(uuid.uuid4(),
                        promql="up",
                        client=_ok_client({"result": [{"metric": {"job": "a"},
                                                       "value": [1, "1"]}]}))
    assert snap["status"] == "healthy"
    assert snap["summary"]["series_count"] == 1
    assert "series" not in snap["summary"]


def test_down_series_marks_degraded():
    from apps.api.src.services.telemetry.poller import query_health
    snap = query_health(uuid.uuid4(),
                        client=_ok_client({"result": [{"metric": {}, "value": [1, "0"]}]}))
    assert snap["status"] == "degraded"


def test_prometheus_down_yields_unavailable_no_synthesis():
    """Review Focus: backend unreachable -> honest 'unavailable', no fake metrics."""
    from apps.api.src.services.telemetry.poller import query_health

    def _boom(request):
        raise httpx.ConnectError("refused")
    client = httpx.Client(transport=httpx.MockTransport(_boom))
    snap = query_health(uuid.uuid4(), client=client)
    assert snap["status"] == "unavailable"
    assert "source unavailable" in snap["summary"]["error"]
    assert "series_count" not in snap["summary"]


def test_unavailable_snapshot_persisted_honestly():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from db.base import Base
    from db.models import HealthSnapshot, Tenant, Project
    from apps.api.src.services.telemetry.poller import query_health

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    tenant_id, project_id = uuid.uuid4(), uuid.uuid4()
    db.add(Tenant(id=tenant_id, name="t"))
    db.add(Project(id=project_id, tenant_id=tenant_id, name="p", environment="production"))
    db.commit()

    def _boom(request):
        raise httpx.ConnectError("down")
    client = httpx.Client(transport=httpx.MockTransport(_boom))
    snap = query_health(project_id, tenant_id=tenant_id, db=db, client=client)
    db.commit()
    assert snap["status"] == "unavailable"
    rows = db.query(HealthSnapshot).all()
    assert len(rows) == 1 and rows[0].status == "unavailable"
    db.close()
