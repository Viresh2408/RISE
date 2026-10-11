import uuid
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from db.base import Base
import db.models as m


@pytest.fixture
def session():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    maker = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    s = maker()
    try:
        yield s
    finally:
        s.close()
        engine.dispose()


@pytest.fixture
def project(session):
    tenant = m.Tenant(name="Acme")
    session.add(tenant)
    session.flush()
    proj = m.Project(tenant_id=tenant.id, name="checkout", environment="production", status="monitoring")
    session.add(proj)
    session.flush()
    return proj


def test_alert_rule_and_alert_roundtrip(session: Session, project):
    rule = m.AlertRule(
        tenant_id=project.tenant_id, project_id=project.id, metric="http_5xx_rate",
        comparator=">", threshold=0.05, duration_s=120, severity="SEV2", active=True,
    )
    session.add(rule)
    session.flush()
    alert = m.Alert(
        tenant_id=project.tenant_id, project_id=project.id, rule_id=rule.id, state="firing",
    )
    session.add(alert)
    session.flush()
    got = session.get(m.Alert, alert.id)
    assert got.rule_id == rule.id
    assert got.state == "firing"
    assert got.resolved_at is None
    assert session.get(m.AlertRule, rule.id).threshold == 0.05


def test_notification_rule_roundtrip(session: Session, project):
    nr = m.NotificationRule(
        tenant_id=project.tenant_id, project_id=project.id,
        condition="severity>=SEV2", channel="slack", target="#oncall",
    )
    session.add(nr)
    session.flush()
    assert session.get(m.NotificationRule, nr.id).channel == "slack"
