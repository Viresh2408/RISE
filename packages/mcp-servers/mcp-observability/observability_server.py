"""Observability MCP server — real Prometheus/Loki/Alertmanager read-through (WS-2).

Demo-grade REAL telemetry: queries the live backends over HTTP and returns
their actual payloads. When a backend is unreachable the tool raises honestly
("source unavailable") — it NEVER synthesizes metrics or invents incidents.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Optional

import httpx

logger = logging.getLogger(__name__)


class ObservabilityBackendUnavailable(RuntimeError):
    """Raised when a telemetry backend cannot be reached. Honest, never synthetic."""

    def __init__(self, backend: str, detail: str):
        self.backend = backend
        super().__init__(f"source unavailable: {backend}: {detail}")


def _prometheus_base() -> str:
    return os.environ.get("PROMETHEUS_URL", "http://localhost:9090").rstrip("/")


def _loki_base() -> str:
    return os.environ.get("LOKI_URL", "http://localhost:3100").rstrip("/")


def _alertmanager_base() -> str:
    return os.environ.get("ALERTMANAGER_URL", "http://localhost:9093").rstrip("/")


def _timeout() -> float:
    try:
        return float(os.getenv("OBSERVABILITY_TIMEOUT_S", "5.0"))
    except ValueError:
        return 5.0


def query_prometheus(promql: str, *, base_url: Optional[str] = None,
                     timeout_s: Optional[float] = None,
                     client: Optional[httpx.Client] = None) -> dict[str, Any]:
    """Run an instant PromQL query against the real Prometheus. Raises on unreachable."""
    url = f"{(base_url or _prometheus_base())}/api/v1/query"
    timeout = timeout_s if timeout_s is not None else _timeout()
    close_client = False
    if client is None:
        client = httpx.Client(timeout=timeout)
        close_client = True
    try:
        resp = client.get(url, params={"query": promql})
        resp.raise_for_status()
        data = resp.json()
        if data.get("status") != "success":
            raise ObservabilityBackendUnavailable("prometheus", f"query status={data.get('status')}")
        return {"backend": "prometheus", "query": promql, "result": data.get("data", {})}
    except ObservabilityBackendUnavailable:
        raise
    except Exception as exc:
        raise ObservabilityBackendUnavailable("prometheus", str(exc)) from exc
    finally:
        if close_client:
            client.close()


def query_loki(logql: str, *, base_url: Optional[str] = None,
               timeout_s: Optional[float] = None,
               client: Optional[httpx.Client] = None) -> dict[str, Any]:
    """Run a Loki query_range against the real Loki. Raises on unreachable."""
    url = f"{(base_url or _loki_base())}/loki/api/v1/query_range"
    timeout = timeout_s if timeout_s is not None else _timeout()
    close_client = False
    if client is None:
        client = httpx.Client(timeout=timeout)
        close_client = True
    try:
        resp = client.get(url, params={"query": logql, "limit": 50})
        resp.raise_for_status()
        return {"backend": "loki", "query": logql, "result": resp.json().get("data", {})}
    except ObservabilityBackendUnavailable:
        raise
    except Exception as exc:
        raise ObservabilityBackendUnavailable("loki", str(exc)) from exc
    finally:
        if close_client:
            client.close()


def query_alertmanager(*, base_url: Optional[str] = None,
                       timeout_s: Optional[float] = None,
                       client: Optional[httpx.Client] = None) -> dict[str, Any]:
    """List firing alerts from the real Alertmanager. Raises on unreachable."""
    url = f"{(base_url or _alertmanager_base())}/api/v2/alerts"
    timeout = timeout_s if timeout_s is not None else _timeout()
    close_client = False
    if client is None:
        client = httpx.Client(timeout=timeout)
        close_client = True
    try:
        resp = client.get(url)
        resp.raise_for_status()
        alerts = resp.json()
        return {"backend": "alertmanager", "alerts": alerts if isinstance(alerts, list) else []}
    except ObservabilityBackendUnavailable:
        raise
    except Exception as exc:
        raise ObservabilityBackendUnavailable("alertmanager", str(exc)) from exc
    finally:
        if close_client:
            client.close()


class MCPObservabilityServer:
    """MCP tool surface consumed by the pipeline (read-only, no writes)."""

    TOOLS = ("query_prometheus", "query_loki", "query_alertmanager")

    def handle_tool_call(self, tool_name: str, params: dict[str, Any]) -> dict[str, Any]:
        if tool_name == "query_prometheus":
            promql = str(params.get("query") or params.get("promql") or "up")
            return query_prometheus(promql)
        if tool_name == "query_loki":
            logql = str(params.get("query") or params.get("logql") or '{job="rise"}')
            return query_loki(logql)
        if tool_name == "query_alertmanager":
            return query_alertmanager()
        raise ValueError(f"Unknown observability tool: {tool_name}")
