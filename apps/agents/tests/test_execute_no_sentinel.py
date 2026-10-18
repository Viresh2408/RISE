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
