"""WS-4b/c — live verification timing contract (three required tests)."""

from __future__ import annotations

import time

import httpx
import pytest

from apps.agents.src.nodes.verification import (
    evaluate_rule_based_verification, get_settle_window_s,
    run_verification_agent, select_project_health_signal, verify_recovery_live,
)


def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _series(value: str, ts: float):
    return {"metric": {}, "value": [ts, value]}


@pytest.mark.anyio
async def test_prometheus_unreachable_fails_never_recovered():
    """(1) Unreachable telemetry -> verification FAILS/escalates, never recovered."""
    async def _boom(request):
        raise httpx.ConnectError("refused")

    live = await verify_recovery_live("up", http_client=_client(_boom))
    assert live["recovered"] is False
    assert "source unavailable" in live["reason"]

    state = {
        "execution_log": {"status": "success", "steps_completed": 1, "steps_total": 1,
                          "result": "done"},
        "post_action_metrics": {"health_status": "200 OK", "error_rate": 0.0},
        "live_verify": {"promql": "up", "fix_completed_at": time.time() - 3600},
    }
    out = await run_verification_agent(state, http_client=_client(_boom))
    ver = out["verification_result"]
    assert ver["status"] == "failed"
    assert ver["recommendation"] == "rollback"
    check = next(c for c in ver["checks"] if c["name"] == "prometheus_recovery")
    assert check["result"] == "fail"


@pytest.mark.anyio
async def test_pre_settle_samples_rejected_as_stale():
    """(2) Samples older than fix_completed_at + settle window are stale, not recovery."""
    settle = get_settle_window_s()
    assert settle > 15 + 30  # LONGER than scrape_interval + alert for-duration
    fix_at = time.time()

    async def _ok_stale(request):
        return httpx.Response(200, json={"status": "success", "data": {"result": [
            _series("1", fix_at - 100)]}})

    live = await verify_recovery_live("up", fix_completed_at=fix_at,
                                      http_client=_client(_ok_stale))
    assert live["recovered"] is False
    assert "settle window" in live["reason"]


@pytest.mark.anyio
async def test_post_settle_recovery_read_live():
    """(3) Genuine post-settle recovery is read live — values reflected, no sentinel."""
    fix_at = time.time() - 3600

    async def _ok(request):
        return httpx.Response(200, json={"status": "success", "data": {"result": [
            _series("1", time.time())]}})

    live = await verify_recovery_live("up", fix_completed_at=fix_at,
                                      http_client=_client(_ok))
    assert live["recovered"] is True

    state = {
        "execution_log": {"status": "success", "steps_completed": 1, "steps_total": 1,
                          "result": "done"},
        "post_action_metrics": {"health_status": "200 OK", "error_rate": 0.0},
        "live_verify": {"promql": "up", "fix_completed_at": fix_at},
    }
    out = await run_verification_agent(state, http_client=_client(_ok))
    ver = out["verification_result"]
    assert ver["status"] == "passed"
    check = next(c for c in ver["checks"] if c["name"] == "prometheus_recovery")
    assert check["result"] == "pass"
    assert "1" in check["value"]  # live value surfaced, not a canned string


@pytest.mark.anyio
async def test_post_settle_still_firing_fails():
    """Live error above threshold after settle -> failed + rollback."""
    fix_at = time.time() - 3600

    async def _ok_bad(request):
        return httpx.Response(200, json={"status": "success", "data": {"result": [
            _series("42", time.time())]}})

    live = await verify_recovery_live("http_request_error_rate", fix_completed_at=fix_at,
                                      http_client=_client(_ok_bad))
    assert live["recovered"] is False
    assert "above threshold" in live["reason"]


@pytest.mark.anyio
async def test_availability_zero_is_not_recovery():
    """An availability query requires every returned series to be up==1."""
    fix_at = time.time() - 3600

    async def _ok_down(request):
        return httpx.Response(200, json={"status": "success", "data": {"result": [
            _series("0", time.time())]}})

    live = await verify_recovery_live("up", fix_completed_at=fix_at,
                                      http_client=_client(_ok_down))
    assert live["recovered"] is False
    assert "up==0 is not recovery" in live["reason"]


@pytest.mark.anyio
async def test_unmeasured_metrics_are_inconclusive():
    """An explicit unmeasured marker cannot close a remediation."""
    result = evaluate_rule_based_verification(
        {"status": "success"}, {"unmeasured": True, "error_rate": 0.0}, {})
    assert result.status == "inconclusive"
    assert result.recommendation == "rollback"


def test_project_health_config_prefers_error_signal_over_availability_fallback():
    signal = select_project_health_signal({
        "promql": "up",
        "error_query": 'rate(http_requests_total{status=~"5.."}[5m])',
        "threshold": 0.05,
    })
    assert signal == {
        "promql": 'rate(http_requests_total{status=~"5.."}[5m])',
        "signal_kind": "error",
        "error_threshold": 0.05,
    }
