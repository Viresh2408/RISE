"""Deployed Kubernetes tools must never fabricate remediation success.

The staging fixture (canned events, no-op rollback/scale) is only valid for
local/test environments. Staging/production must fail closed when no real
Kubernetes API is reachable.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_MCP_K8S = str(_ROOT / "packages" / "mcp-servers" / "mcp-kubernetes")
if _MCP_K8S not in sys.path:
    sys.path.insert(0, _MCP_K8S)

from kubernetes_server import MCPKubernetesServer  # noqa: E402


def _server_without_cluster() -> MCPKubernetesServer:
    server = MCPKubernetesServer()
    server._k8s_client_available = False
    return server


@pytest.mark.parametrize("environment", ["production", "prod", "staging"])
def test_scaling_fails_closed_without_cluster_in_deployed_env(monkeypatch, environment):
    monkeypatch.setenv("ENVIRONMENT", environment)
    server = _server_without_cluster()

    result = server.scale_deployment(namespace="prod", deployment_name="api", replicas=3)

    assert result["status"] == "failed"
    assert result["success"] is False
    assert result["error"] == "kubernetes_api_unavailable"
    assert result["real_k8s_api_used"] is False


@pytest.mark.parametrize("environment", ["production", "prod", "staging"])
def test_rollback_fails_closed_without_cluster_in_deployed_env(monkeypatch, environment):
    monkeypatch.setenv("ENVIRONMENT", environment)
    server = _server_without_cluster()

    result = server.rollback_deployment(namespace="prod", deployment_name="api")

    assert result["status"] == "failed"
    assert result["success"] is False
    assert result["error"] == "kubernetes_api_unavailable"


@pytest.mark.parametrize("environment", ["production", "prod", "staging"])
def test_events_and_logs_are_honest_when_unreachable(monkeypatch, environment):
    monkeypatch.setenv("ENVIRONMENT", environment)
    server = _server_without_cluster()

    events = server.get_events(namespace="prod")
    logs = server.get_pod_logs(namespace="prod", pod_name="api-0")

    assert events["events"] == []
    assert events["status"] == "unavailable"
    assert logs["logs"] is None
    assert logs["status"] == "unavailable"


def test_staging_fixture_still_available_for_tests(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "test")
    server = _server_without_cluster()

    result = server.scale_deployment(namespace="staging", deployment_name="api", replicas=2)

    assert result["status"] == "success"
    assert result["success"] is True
    assert result["simulated"] is True
    assert result["real_k8s_api_used"] is False
