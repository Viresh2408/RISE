"""Tests for Verification Agent (prompts.md §7).

Enforces:
1. Valid health metrics -> status="passed", recommendation="close".
2. Health check endpoint error / metric threshold breach -> status="failed", recommendation="rollback".
3. Genuinely ambiguous data -> status="inconclusive", never false "passed".
"""

import pytest
from apps.agents.src.nodes.verification import (
    evaluate_rule_based_verification,
    run_verification_agent,
)


def test_missing_health_status_is_never_a_passing_health_check():
    """A passing error-rate alone must not fabricate a healthy health-check.

    Previously a missing ``health_status`` with a present ``error_rate`` fell
    through and emitted ``health_check_endpoint=pass`` with the literal value
    ``"None"``. Missing health evidence must stay inconclusive.
    """
    result = evaluate_rule_based_verification(
        {"status": "success"},
        {"error_rate": 0.01},
        {},
    )
    assert result.status == "inconclusive"
    assert result.status != "passed"
    assert all(
        not (c.name == "health_check_endpoint" and c.result == "pass")
        for c in result.checks
    )


@pytest.mark.anyio
async def test_verification_agent_passes_on_healthy_metrics():
    """Test verification passes when metrics are healthy and execution succeeded."""
    state = {
        "execution_log": {"status": "success", "steps_completed": 1, "steps_total": 1},
        "post_action_metrics": {"health_status": "200 OK", "error_rate": 0.05},
        "baseline_metrics": {"error_rate": 0.05},
    }

    res_state = await run_verification_agent(state)
    ver = res_state.get("verification_result") or {}

    assert ver.get("status") == "passed"
    assert ver.get("recommendation") == "close"
    assert any(c["name"] == "health_check_endpoint" and c["result"] == "pass" for c in ver.get("checks", []))


@pytest.mark.anyio
async def test_verification_agent_fails_on_health_check_error():
    """Test verification fails and recommends rollback when health check returns error."""
    state = {
        "execution_log": {"status": "success", "steps_completed": 1, "steps_total": 1},
        "post_action_metrics": {"health_status": "error", "error_rate": 45.2},
        "baseline_metrics": {"error_rate": 0.05},
    }

    res_state = await run_verification_agent(state)
    ver = res_state.get("verification_result") or {}

    assert ver.get("status") == "failed"
    assert ver.get("recommendation") == "rollback"
    assert any(c["name"] == "health_check_endpoint" and c["result"] == "fail" for c in ver.get("checks", []))


@pytest.mark.anyio
async def test_verification_agent_inconclusive_on_ambiguous_data():
    """Test verification returns inconclusive on ambiguous or incomplete metrics — never false passed."""
    state_ambiguous = {
        "execution_log": {"status": "success", "steps_completed": 1, "steps_total": 1},
        "post_action_metrics": {"ambiguous": True},
    }

    res_ambiguous = await run_verification_agent(state_ambiguous)
    ver_ambiguous = res_ambiguous.get("verification_result") or {}

    assert ver_ambiguous.get("status") == "inconclusive"
    assert ver_ambiguous.get("recommendation") == "rollback"
    assert ver_ambiguous.get("status") != "passed"

    state_empty = {
        "execution_log": {"status": "success", "steps_completed": 1, "steps_total": 1},
        "post_action_metrics": {},
    }

    res_empty = await run_verification_agent(state_empty)
    ver_empty = res_empty.get("verification_result") or {}

    assert ver_empty.get("status") == "inconclusive"
    assert ver_empty.get("status") != "passed"


@pytest.mark.anyio
async def test_verification_agent_fails_on_execution_failure():
    """Test verification fails if execution log reports partial or failed execution."""
    state = {
        "execution_log": {"status": "failed", "steps_completed": 0, "steps_total": 1, "error": "Tool timeout"},
        "post_action_metrics": {"health_status": "200 OK"},
    }

    res_state = await run_verification_agent(state)
    ver = res_state.get("verification_result") or {}

    assert ver.get("status") == "failed"
    assert ver.get("recommendation") == "rollback"


@pytest.mark.anyio
async def test_pr_only_promotion_does_not_keep_missing_telemetry_failure(monkeypatch):
    """A verified open PR promotes non-project remediation without contradiction.

    The missing-telemetry marker (health_check_endpoint=fail) must be dropped
    when the open PR is the positive evidence; otherwise the result would be
    status="passed" while carrying a failing check.
    """
    from apps.agents.src.nodes import verification as verification_mod

    async def fake_verify(pr_id, client=None):
        return {"verified": True, "pr_number": 42, "reason": "PR #42 open"}

    monkeypatch.setattr(verification_mod, "verify_github_pr_live", fake_verify)
    state = {
        "execution_log": {
            "status": "success",
            "result": "Created PR: https://github.com/acme/repo/pull/42",
        },
        "post_action_metrics": {"error_rate": 0.01},
        "baseline_metrics": {},
    }

    res = await verification_mod.run_verification_agent(state)
    ver = res.get("verification_result") or {}

    assert ver.get("status") == "passed"
    assert all(c.get("result") != "fail" for c in ver.get("checks", []))
    assert not any(
        c.get("name") == "health_check_endpoint" for c in ver.get("checks", [])
    )
