"""WS-2 — observability server: real read-through; unreachable -> honest error."""

from __future__ import annotations

import httpx
import pytest

from observability_server import (
    MCPObservabilityServer, ObservabilityBackendUnavailable,
    query_alertmanager, query_loki, query_prometheus,
)


def test_query_prometheus_returns_live_payload():
    def _ok(request):
        return httpx.Response(200, json={"status": "success",
                                         "data": {"result": [{"metric": {}, "value": [1, "1"]}]}})
    client = httpx.Client(transport=httpx.MockTransport(_ok))
    out = query_prometheus("up", client=client)
    assert out["backend"] == "prometheus"
    assert out["result"]["result"][0]["value"][1] == "1"


def test_query_prometheus_unreachable_raises_no_synthesis():
    def _boom(request):
        raise httpx.ConnectError("refused")
    client = httpx.Client(transport=httpx.MockTransport(_boom))
    with pytest.raises(ObservabilityBackendUnavailable, match="source unavailable"):
        query_prometheus("up", client=client)


def test_query_alertmanager_lists_alerts():
    def _ok(request):
        return httpx.Response(200, json=[{"labels": {"alertname": "HighErrorRate"}}])
    client = httpx.Client(transport=httpx.MockTransport(_ok))
    out = query_alertmanager(client=client)
    assert out["alerts"][0]["labels"]["alertname"] == "HighErrorRate"


def test_query_loki_unreachable_raises():
    def _boom(request):
        raise httpx.ConnectError("down")
    client = httpx.Client(transport=httpx.MockTransport(_boom))
    with pytest.raises(ObservabilityBackendUnavailable):
        query_loki('{job="rise"}', client=client)


def test_server_dispatch_rejects_unknown_tool():
    with pytest.raises(ValueError):
        MCPObservabilityServer().handle_tool_call("drop_table", {})
