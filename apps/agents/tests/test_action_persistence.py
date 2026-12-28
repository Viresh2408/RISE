"""Tests for persisting the decision's action plan as a RemediationAction.

The agent graph computes an action plan in state only; without a persisted row
the API has no action to approve. These tests pin the ownership/idempotency
contract of that bridge.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from apps.agents.src.services.action_persistence import persist_remediation_action
from db.base import Base
from db.models import Incident, Project, RemediationAction, Tenant


def _plan(action_type: str = "restart_pod") -> dict:
    return {
        "action_type": action_type,
        "action_steps": [{"tool": action_type, "params": {"service": "auth"}}],
        "rollback_plan": [{"tool": "rollback_deployment", "params": {"service": "auth"}}],
        "plan_rationale": "Restore auth health",
        "requires_manual_plan": False,
        "is_simulated": False,
    }


def _decision(action_type: str = "restart_pod", *, requires_approval: bool = True) -> dict:
    return {
        "requires_approval": requires_approval,
        "risk_tier": "high",
        "action_plan": _plan(action_type),
    }


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _seed(db, *, with_project: bool = True):
    tenant = Tenant(id=uuid.uuid4(), name="t")
    db.add(tenant)
    db.flush()
    project = None
    if with_project:
        project = Project(
            id=uuid.uuid4(), tenant_id=tenant.id, name="p", environment="staging"
        )
        db.add(project)
        db.flush()
    incident = Incident(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        title="auth down",
        status="investigating",
        severity="SEV2",
        project_id=project.id if project else None,
    )
    db.add(incident)
    db.commit()
    return tenant, project, incident


def test_persists_pending_action_with_project_scope(db):
    tenant, project, incident = _seed(db)
    decision = _decision()

    action = persist_remediation_action(
        db, tenant_id=tenant.id, incident_id=incident.id, decision=decision
    )

    assert action is not None
    assert action.status == "pending_approval"
    assert action.action_type == "restart_pod"
    assert action.risk_tier == "high"
    # project derived from the incident when the caller did not pass it.
    assert action.project_id == project.id
    assert action.action_plan == decision["action_plan"]
    assert db.execute(select(func.count()).select_from(RemediationAction)).scalar() == 1


def test_identical_plan_is_idempotent(db):
    tenant, _, incident = _seed(db)
    decision = _decision()

    first = persist_remediation_action(
        db, tenant_id=tenant.id, incident_id=incident.id, decision=decision
    )
    second = persist_remediation_action(
        db, tenant_id=tenant.id, incident_id=incident.id, decision=decision
    )

    assert first is not None and second is not None
    assert first.id == second.id
    assert db.execute(select(func.count()).select_from(RemediationAction)).scalar() == 1


def test_changed_plan_supersedes_stale_pending_action(db):
    tenant, _, incident = _seed(db)

    first = persist_remediation_action(
        db, tenant_id=tenant.id, incident_id=incident.id, decision=_decision("restart_pod")
    )
    second = persist_remediation_action(
        db, tenant_id=tenant.id, incident_id=incident.id, decision=_decision("scale_deployment")
    )

    assert first is not None and second is not None
    assert first.id != second.id
    db.refresh(first)
    assert first.status == "superseded"
    assert second.status == "pending_approval"
    pending = db.execute(
        select(RemediationAction).where(RemediationAction.status == "pending_approval")
    ).scalars().all()
    assert len(pending) == 1


def test_auto_approved_plan_has_no_pending_status(db):
    tenant, _, incident = _seed(db)
    action = persist_remediation_action(
        db,
        tenant_id=tenant.id,
        incident_id=incident.id,
        decision=_decision(requires_approval=False),
    )
    assert action is not None
    assert action.status == "auto_approved"


def test_missing_incident_is_not_persisted(db):
    tenant, _, _ = _seed(db)
    action = persist_remediation_action(
        db, tenant_id=tenant.id, incident_id=uuid.uuid4(), decision=_decision()
    )
    assert action is None
    assert db.execute(select(func.count()).select_from(RemediationAction)).scalar() == 0


def test_cross_tenant_incident_is_not_persisted(db):
    _, _, incident = _seed(db)
    other_tenant = Tenant(id=uuid.uuid4(), name="other")
    db.add(other_tenant)
    db.commit()

    action = persist_remediation_action(
        db, tenant_id=other_tenant.id, incident_id=incident.id, decision=_decision()
    )
    assert action is None
    assert db.execute(select(func.count()).select_from(RemediationAction)).scalar() == 0


def test_decision_without_plan_is_not_persisted(db):
    tenant, _, incident = _seed(db)
    action = persist_remediation_action(
        db,
        tenant_id=tenant.id,
        incident_id=incident.id,
        decision={"requires_approval": True, "risk_tier": "high", "action_plan": {}},
    )
    assert action is None
