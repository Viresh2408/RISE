"""R-1 — node_execute must never fabricate a 200 OK recovery signal.

Regression guard for the WS-4 honesty spine: when the execution agent
returns success with empty post_action_metrics, the graph wrapper must NOT
inject {"health_status": "200 OK", "error_rate": 0.0}. Acceptable outcomes
are a live snapshot (live_snapshot=True) or an explicit missing_data marker
so the verifier goes inconclusive/rollback instead of trusting a sentinel.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch


def _success_empty_metrics(*args, **kwargs):
    return {
        "tenant_id": "t-1",
        "incident_id": "i-1",
        "execution_log": {"status": "success", "steps_completed": 1, "steps_total": 1},
    }


def test_node_execute_never_injects_200_ok_sentinel():
    from apps.agents.src.orchestrator import graph as graph_mod

    state = {
        "tenant_id": "t-1",
        "incident_id": "i-1",
        "execution_log": {"status": "pending"},
    }
    with patch(
        "apps.agents.src.nodes.execution.run_execution_agent",
        AsyncMock(side_effect=_success_empty_metrics),
    ):
        out = graph_mod.node_execute(state)  # type: ignore[arg-type]

    metrics = out.get("post_action_metrics") or {}
    # The fabricated sentinel is never acceptable, with or without a live flag.
    assert metrics.get("health_status") != "200 OK", (
        f"node_execute fabricated a 200 OK sentinel: {metrics!r}"
    )
    # The honest contract: live snapshot or explicit missing-data.
    assert metrics.get("live_snapshot") is True or metrics.get("missing_data") is True, (
        f"expected live_snapshot or missing_data marker, got: {metrics!r}"
    )


def test_node_execute_missing_data_forces_inconclusive_verdict():
    """The fallback metrics must drive the verifier to inconclusive/rollback."""
    from apps.agents.src.nodes.verification import evaluate_rule_based_verification
    from apps.agents.src.orchestrator import graph as graph_mod

    state = {"tenant_id": "t-1", "incident_id": "i-1"}
    with patch(
        "apps.agents.src.nodes.execution.run_execution_agent",
        AsyncMock(side_effect=_success_empty_metrics),
    ):
        out = graph_mod.node_execute(state)  # type: ignore[arg-type]

    metrics = out.get("post_action_metrics") or {}
    if metrics.get("live_snapshot") is True:
        return  # live path is verified by test_verification_live_metrics.py
    verdict = evaluate_rule_based_verification(
        out.get("execution_log") or {}, metrics, {}
    )
    assert verdict.status == "inconclusive"
    assert verdict.recommendation == "rollback"


def test_code_fix_execution_does_not_inject_synthetic_metrics():
    """The actual code-fix executor returns unmeasured, never a 200/zero pair."""
    from apps.agents.src.nodes.execution import coerce_action_plan, run_execution_agent
    from mcp_client.hash import compute_action_plan_hash

    plan = {
        "action_type": "code_fix_pr",
        "action_steps": [{"tool": "code_fix_pr", "params": {"file": "app.py"}}],
        "rollback_plan": [{"tool": "revert_pr", "params": {"file": "app.py"}}],
        "plan_rationale": "grounded test plan",
    }

    class _Gateway:
        async def dispatch_tool_call(self, **kwargs):
            return {"success": True, "pr_number": 1,
                    "pr_url": "https://github.com/example/repo/pull/1"}

    result = asyncio.run(run_execution_agent(
        {"action_plan": plan,
         "approved_plan_hash": compute_action_plan_hash(coerce_action_plan(plan)),
         "incident_id": "incident-1"},
        gateway=_Gateway(),
    ))
    metrics = result.get("post_action_metrics") or {}
    assert metrics.get("health_status") != "200 OK"
    assert "error_rate" not in metrics
    assert metrics.get("unmeasured") is True


def test_non_code_fix_execution_reports_unmeasured_not_sentinel():
    """A non-code-fix harness action must never return a healthy sentinel."""
    from apps.agents.src.nodes.execution import _live_post_action_metrics

    metrics = _live_post_action_metrics(
        "t-1", "incident-1", action_type="block_ip_address", db_session=None
    )
    assert metrics.get("health_status") != "200 OK"
    assert "error_rate" not in metrics
    assert metrics.get("unmeasured") is True


def test_unmeasured_metrics_verdict_is_inconclusive():
    """Unmeasured telemetry must drive the rule-based verifier to inconclusive."""
    from apps.agents.src.nodes.verification import evaluate_rule_based_verification

    verdict = evaluate_rule_based_verification(
        {"status": "success", "result": "ok"}, {"unmeasured": True}, {}
    )
    assert verdict.status == "inconclusive"
    assert verdict.recommendation == "rollback"


def test_non_code_fix_db_backed_execution_verification_inconclusive():
    """DB-backed non-code-fix incident with no telemetry: execution reports
    unmeasured and the verifier returns inconclusive — never a close verdict."""
    import uuid as _uuid
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from db.base import Base
    from db.models import Incident
    from apps.agents.src.nodes.execution import (
        coerce_action_plan,
        run_execution_agent,
    )
    from apps.agents.src.nodes.verification import run_verification_agent
    from mcp_client.hash import compute_action_plan_hash

    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    try:
        tenant_id = _uuid.UUID("aaaaaaaa-1111-2222-3333-444444444444")
        incident_id = _uuid.uuid4()
        db.add(
            Incident(
                id=incident_id,
                tenant_id=tenant_id,
                title="noop restart",
                description="",
                status="investigating",
                severity="SEV2",
            )
        )
        db.commit()

        plan = {
            "action_type": "restart_pod",
            "action_steps": [{"tool": "restart_pod", "params": {"pod": "auth-1"}}],
            "rollback_plan": [{"tool": "rollback_deployment", "params": {"deploy": "auth"}}],
            "plan_rationale": "restart pod",
        }
        plan_hash = compute_action_plan_hash(coerce_action_plan(plan))
        state = {
            "tenant_id": str(tenant_id),
            "incident_id": str(incident_id),
            "action_plan": plan,
            "approved_plan_hash": plan_hash,
            "environment": "staging",
        }

        exec_res = asyncio.run(run_execution_agent(state, db_session=db))
        metrics = exec_res.get("post_action_metrics") or {}
        assert metrics.get("health_status") != "200 OK"
        assert "error_rate" not in metrics
        assert metrics.get("unmeasured") is True

        verify_res = asyncio.run(run_verification_agent(exec_res, db=db))
        ver = verify_res.get("verification_result") or {}
        assert ver.get("status") == "inconclusive"
        assert ver.get("recommendation") == "rollback"
    finally:
        db.close()


def test_execution_requires_approved_hash_in_production():
    """In production, forward execution without approved_plan_hash fails closed."""
    from apps.agents.src.nodes.execution import run_execution_agent

    plan = {
        "action_type": "restart_pod",
        "action_steps": [{"tool": "restart_pod", "params": {"pod": "auth-1"}}],
        "rollback_plan": [{"tool": "rollback_deployment", "params": {"deploy": "auth"}}],
        "plan_rationale": "restart pod",
    }
    state = {
        "tenant_id": "tenant-test",
        "incident_id": "inc-test",
        "action_plan": plan,
        "environment": "production",
    }
    res = asyncio.run(run_execution_agent(state))
    assert res.get("execution_log", {}).get("status") == "failed"
    assert res.get("error_code") == "ACTION_PLAN_CHANGED"
    assert "Execution requires an approved plan hash anchor" in res.get("error", "")
