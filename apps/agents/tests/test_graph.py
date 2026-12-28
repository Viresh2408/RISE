"""Tests for LangGraph State Machine Orchestrator."""

import uuid
from unittest.mock import patch

import pytest

from apps.agents.src.orchestrator.graph import (
    AgentState,
    create_orchestrator_graph,
    node_decide,
    run_node_with_retry_and_timeout,
)


pytestmark = pytest.mark.usefixtures("offline_agent_io")


def test_noop_end_to_end_completes():
    """Test graph completes auto-approved path from START to END."""
    app = create_orchestrator_graph()
    thread_id = str(uuid.uuid4())
    config = {"configurable": {"thread_id": thread_id}}

    initial_state: AgentState = {
        "tenant_id": str(uuid.uuid4()),
        "incident_id": str(uuid.uuid4()),
        "agent_run_id": thread_id,
        "decision": {"requires_approval": False, "risk_tier": "low"},
        "action_plan": {
            "action_type": "restart_pod",
            "action_steps": [{"tool": "restart_pod", "params": {"pod": "auth-1"}}],
            "rollback_plan": [{"tool": "rollback_deployment", "params": {"deploy": "auth"}}],
        },
        "post_action_metrics": {"health_status": "200 OK", "error_rate": 0.0},
    }

    final_state = app.invoke(initial_state, config=config)

    assert final_state.get("status") == "completed"
    assert final_state.get("should_escalate") is False
    assert final_state.get("current_step") == "close"


def test_noop_needs_approval_then_approved():
    """Test approval branch when human approval is granted."""
    app = create_orchestrator_graph()
    thread_id = str(uuid.uuid4())
    config = {"configurable": {"thread_id": thread_id}}

    initial_state: AgentState = {
        "tenant_id": str(uuid.uuid4()),
        "incident_id": str(uuid.uuid4()),
        "agent_run_id": thread_id,
        "event_payload": {"alert": "High memory"},
        "decision": {"requires_approval": True, "status": "needs_approval"},
        "action_plan": {
            "action_type": "restart_pod",
            "action_steps": [{"tool": "restart_pod", "params": {"pod": "auth-1"}}],
            "rollback_plan": [{"tool": "rollback_deployment", "params": {"deploy": "auth"}}],
        },
    }

    # Step 1: Pauses at await_human
    state_step1 = app.invoke(initial_state, config=config)
    assert state_step1.get("current_step") == "await_human"

    # Step 2: Resume with approval
    app.update_state(config, {"human_approval": "approved"})
    final_state = app.invoke(None, config=config)

    # No live telemetry exists for this no-op restart, so the honest verdict is
    # inconclusive — the orchestrator fails closed into rollback + re-review
    # rather than fabricating a recovery and auto-closing the incident.
    verification_result = final_state.get("verification_result") or {}
    assert verification_result.get("status") == "inconclusive"
    assert final_state.get("await_human_reason") == "rollback_complete"
    assert final_state.get("current_step") == "await_human"


def test_noop_needs_approval_then_rejected():
    """Test rejection branch routes to manual_handoff -> END."""
    app = create_orchestrator_graph()
    thread_id = str(uuid.uuid4())
    config = {"configurable": {"thread_id": thread_id}}

    initial_state: AgentState = {
        "tenant_id": str(uuid.uuid4()),
        "incident_id": str(uuid.uuid4()),
        "agent_run_id": thread_id,
        "decision": {"requires_approval": True, "status": "needs_approval"},
        "action_plan": {
            "action_type": "restart_pod",
            "action_steps": [{"tool": "restart_pod", "params": {"pod": "auth-1"}}],
            "rollback_plan": [{"tool": "rollback_deployment", "params": {"deploy": "auth"}}],
        },
    }

    # Step 1: Pauses at await_human
    state_step1 = app.invoke(initial_state, config=config)
    assert state_step1.get("current_step") == "await_human"

    # Step 2: Resume with rejection
    app.update_state(config, {"human_approval": "rejected"})
    final_state = app.invoke(None, config=config)

    assert final_state.get("status") == "manual_handoff"
    assert final_state.get("current_step") == "manual_handoff"


def test_noop_verify_fail_triggers_rollback():
    """Test verification failure routes to rollback -> await_human."""
    app = create_orchestrator_graph()
    thread_id = str(uuid.uuid4())
    config = {"configurable": {"thread_id": thread_id}}

    initial_state: AgentState = {
        "tenant_id": str(uuid.uuid4()),
        "incident_id": str(uuid.uuid4()),
        "agent_run_id": thread_id,
        "decision": {"requires_approval": False, "risk_tier": "low"},
        "action_plan": {
            "action_type": "restart_pod",
            "action_steps": [{"tool": "restart_pod", "params": {"pod": "auth-1"}}],
            "rollback_plan": [{"tool": "rollback_deployment", "params": {"deploy": "auth"}}],
        },
        "post_action_metrics": {"health_status": "error", "error_rate": 50.0},
    }

    final_state = app.invoke(initial_state, config=config)

    assert final_state.get("await_human_reason") == "rollback_complete"
    assert final_state.get("current_step") == "await_human"


def test_node_exception_retries_once_then_escalates():
    """Test node throwing twice triggers 1 retry then escalates."""
    attempts = 0

    def faulty_node(state: AgentState) -> AgentState:
        nonlocal attempts
        attempts += 1
        raise ValueError(f"Simulated node error attempt {attempts}")

    state: AgentState = {
        "tenant_id": str(uuid.uuid4()),
        "incident_id": str(uuid.uuid4()),
        "agent_run_id": str(uuid.uuid4()),
        "retry_counts": {},
    }

    res = run_node_with_retry_and_timeout(faulty_node, "investigate", state)

    assert attempts == 2
    assert res.get("retry_counts", {}).get("investigate") == 2
    assert res.get("should_escalate") is True
    assert res.get("status") == "escalated"
    assert "Simulated node error attempt 2" in res.get("error", "")


def test_node_exception_retries_once_succeeds_on_retry():
    """Test node throwing once succeeds on second attempt without escalation."""
    attempts = 0

    def transient_faulty_node(state: AgentState) -> AgentState:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("Temporary glitch")
        res = dict(state)
        res["recovered"] = True
        return res

    state: AgentState = {
        "tenant_id": str(uuid.uuid4()),
        "incident_id": str(uuid.uuid4()),
        "agent_run_id": str(uuid.uuid4()),
        "retry_counts": {},
    }

    res = run_node_with_retry_and_timeout(transient_faulty_node, "root_cause", state)

    assert attempts == 2
    assert res.get("retry_counts", {}).get("root_cause") == 1
    assert res.get("should_escalate") is not True
    assert res.get("recovered") is True


def test_full_graph_exception_escalates():
    """Test graph execution when a node raises exception escalates to END."""
    with patch("apps.agents.src.orchestrator.graph.node_investigate") as mock_node:
        mock_node.side_effect = RuntimeError("Persistent failure in investigate")

        app = create_orchestrator_graph()
        thread_id = str(uuid.uuid4())
        config = {"configurable": {"thread_id": thread_id}}

        initial_state: AgentState = {
            "tenant_id": str(uuid.uuid4()),
            "incident_id": str(uuid.uuid4()),
            "agent_run_id": thread_id,
        }

        final_state = app.invoke(initial_state, config=config)

        assert final_state.get("should_escalate") is True
        assert final_state.get("status") == "escalated"
        assert final_state.get("current_step") == "escalate"


@pytest.mark.integration
def test_postgres_checkpoint_resume():
    """Test Postgres checkpointer resumes state across restarts."""
    import os
    import socket
    from langgraph.checkpoint.postgres import PostgresSaver
    from psycopg_pool import ConnectionPool

    # Quick connectivity check to avoid 30s pool timeout if Postgres is offline
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(1.0)
    result = sock.connect_ex(("localhost", 5432))
    sock.close()
    if result != 0:
        pytest.skip("PostgreSQL is not reachable on localhost:5432")

    db_url = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/rise_dev")

    with ConnectionPool(conninfo=db_url, max_size=5, kwargs={"autocommit": True}) as pool:
        checkpointer = PostgresSaver(pool)
        checkpointer.setup()

        app = create_orchestrator_graph(checkpointer=checkpointer)
        thread_id = str(uuid.uuid4())
        config = {"configurable": {"thread_id": thread_id}}

        initial_state: AgentState = {
            "tenant_id": str(uuid.uuid4()),
            "incident_id": str(uuid.uuid4()),
            "agent_run_id": thread_id,
            "decision": {"requires_approval": False, "risk_tier": "low"},
            "action_plan": {
                "action_type": "restart_pod",
                "action_steps": [{"tool": "restart_pod", "params": {"pod": "auth-1"}}],
                "rollback_plan": [{"tool": "rollback_deployment", "params": {"deploy": "auth"}}],
            },
            "post_action_metrics": {"health_status": "200 OK", "error_rate": 0.0},
        }

        final_state = app.invoke(initial_state, config=config)
        assert final_state.get("status") == "completed"

        checkpoint_state = app.get_state(config)
        assert checkpoint_state.values.get("status") == "completed"


def test_decide_escalates_instead_of_fabricating_plan():
    """A Decision carrying no action_plan must escalate, never fabricate a plan.

    Regression for the removed hardcoded restart_pod/auth-1 fallback: the system
    must never be more confident than the evidence. An incomplete decision is
    escalated for human review rather than silently given a made-up remediation.
    """
    state: AgentState = {
        "tenant_id": str(uuid.uuid4()),
        "incident_id": str(uuid.uuid4()),
        "decision": {"requires_approval": False, "risk_tier": "low"},
    }

    result = node_decide(state)

    assert result.get("should_escalate") is True
    assert "action_plan" not in result
    assert result.get("error")


def test_agent_state_preserves_project_repo_context():
    """LangGraph must retain project_id/repo_owner/repo_name/base_branch/
    remediation_action_id across nodes instead of silently dropping them."""
    app = create_orchestrator_graph()
    tid = str(uuid.uuid4())
    iid = str(uuid.uuid4())
    pid = str(uuid.uuid4())
    aid = str(uuid.uuid4())
    config = {"configurable": {"thread_id": str(uuid.uuid4())}}
    initial_state: AgentState = {
        "tenant_id": tid,
        "incident_id": iid,
        "project_id": pid,
        "repo_owner": "acme",
        "repo_name": "shop",
        "base_branch": "develop",
        "remediation_action_id": aid,
        "context": {"summary": "ctx"},
        "hypotheses": [{"title": "h1"}],
        "root_cause": {"summary": "rc", "confidence": 0.9, "evidence": []},
        "impact_assessment": {"severity": "SEV2", "blast_radius": "low"},
        "decision": {"requires_approval": True, "risk_tier": "medium"},
        "action_plan": {
            "action_type": "code_fix_pr",
            "action_steps": [{"tool": "code_fix_pr", "params": {"file": "app.py"}}],
            "rollback_plan": [{"tool": "revert_pr", "params": {}}],
            "plan_rationale": "fix",
        },
    }
    state = app.invoke(initial_state, config=config)
    assert state.get("project_id") == pid
    assert state.get("repo_owner") == "acme"
    assert state.get("repo_name") == "shop"
    assert state.get("base_branch") == "develop"
    assert state.get("remediation_action_id") == aid


def test_node_close_persists_incident_resolved(monkeypatch):
    """node_close must mark the persisted Incident row resolved (not just graph state)."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from contextlib import contextmanager
    from db.base import Base
    from db.models import Incident, Tenant
    from apps.agents.src.orchestrator import graph as graph_mod

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    tid = uuid.uuid4()
    iid = uuid.uuid4()
    with Session() as db:
        db.add(Tenant(id=tid, name="t"))
        db.flush()
        db.add(Incident(id=iid, tenant_id=tid, title="cpu spike", status="investigating", severity="SEV2"))
        db.commit()

    @contextmanager
    def _fake_tenant_session(_tenant_id):
        s = Session()
        try:
            yield s
        finally:
            s.close()

    import db.session as db_session_mod
    monkeypatch.setattr(db_session_mod, "tenant_session", _fake_tenant_session)

    out = graph_mod.node_close({"tenant_id": str(tid), "incident_id": str(iid)})
    assert out["status"] == "completed"
    with Session() as db:
        inc = db.get(Incident, iid)
        assert inc is not None
        assert inc.status == "resolved"
        assert inc.resolved_at is not None


def test_decision_plan_passes_project_repo_to_default_fetcher(monkeypatch):
    """run_decision_plan_agent must forward state repo_owner/repo_name/base_branch
    to fetch_files_for_action_plan instead of falling back to GITHUB_REPO."""
    import asyncio
    from unittest.mock import AsyncMock, MagicMock
    from apps.agents.src.nodes import decision_plan as dp_mod
    from schemas.agent_state import ActionPlan, Decision

    captured = {}

    def _fake_default_fetcher(**kwargs):
        captured.update(kwargs)
        return {}

    monkeypatch.setattr(dp_mod, "fetch_files_for_action_plan", _fake_default_fetcher)
    fake_engine = MagicMock()
    fake_engine.evaluate_and_plan = AsyncMock(
        return_value=Decision(
            action_plan=ActionPlan(
                action_type="manual_review",
                action_steps=[],
                rollback_plan=[],
                plan_rationale="none",
                requires_manual_plan=True,
            ),
            risk_tier="medium",
            confidence=0.5,
            requires_approval=True,
            rationale="test",
            is_simulated=False,
        )
    )

    asyncio.run(
        dp_mod.run_decision_plan_agent(
            {
                "tenant_id": str(uuid.uuid4()),
                "incident_id": str(uuid.uuid4()),
                "repo_owner": "acme",
                "repo_name": "shop",
                "base_branch": "develop",
                "root_cause": {"evidence": []},
            },
            decision_engine=fake_engine,
        )
    )
    assert captured.get("repo") == "acme/shop"
    assert captured.get("ref") == "develop"
