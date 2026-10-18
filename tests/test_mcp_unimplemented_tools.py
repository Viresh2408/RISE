"""Phase 6 regression: allow-listed-but-unimplemented MCP tools.

The mcp-knowledge (`search_similar_incidents`/`search_runbooks`) tools are present
in the gateway read allow-list for policy completeness, but their backing server
is not implemented in this build. Dispatching them raises a clear, typed
``ToolNotImplementedError`` audited distinctly as ``not_implemented``.

The mcp-observability tools (`query_prometheus`/`query_loki`/`query_alertmanager`)
were implemented for real in WS-2: with no backend reachable they raise an honest
``ObservabilityBackendUnavailable`` ("source unavailable", audited as ``failed``) —
never synthetic data, never a silent stub.
"""

import pytest
from unittest.mock import MagicMock

from mcp_client.gateway import MCPGateway, ToolNotImplementedError


@pytest.mark.anyio
@pytest.mark.parametrize(
    "tool_name,expected_server",
    [
        ("search_similar_incidents", "mcp-knowledge"),
        ("search_runbooks", "mcp-knowledge"),
    ],
)
async def test_unimplemented_read_tool_raises_typed_not_implemented(tool_name, expected_server):
    gw = MCPGateway()
    with pytest.raises(ToolNotImplementedError) as exc_info:
        await gw.dispatch_tool_call(
            agent_identity="investigation-agent",
            tool_name=tool_name,
            params={"query": "up"},
            environment="dev",
            incident_id="inc-phase6-01",
            db_session=None,
        )
    # Typed error carrying provenance, NOT an opaque ValueError.
    assert not isinstance(exc_info.value, ValueError)
    assert exc_info.value.tool_name == tool_name
    assert exc_info.value.server == expected_server


@pytest.mark.anyio
async def test_unimplemented_tool_audited_as_not_implemented():
    gw = MCPGateway()
    gw._record_audit_event = MagicMock()

    with pytest.raises(ToolNotImplementedError):
        await gw.dispatch_tool_call(
            agent_identity="investigation-agent",
            tool_name="search_similar_incidents",
            params={"query": "up"},
            environment="dev",
            incident_id="inc-phase6-02",
            db_session=None,
        )

    gw._record_audit_event.assert_called_once()
    assert gw._record_audit_event.call_args.kwargs.get("status") == "not_implemented"


@pytest.mark.anyio
@pytest.mark.parametrize("tool_name", ["query_prometheus", "query_loki", "query_alertmanager"])
async def test_observability_tools_fail_honestly_without_backend(tool_name):
    """WS-2: real read-through — unreachable backend raises honestly (failed),
    never synthetic data and never a not-implemented stub."""
    from observability_server import ObservabilityBackendUnavailable
    gw = MCPGateway()
    gw._record_audit_event = MagicMock()
    with pytest.raises(ObservabilityBackendUnavailable, match="source unavailable"):
        await gw.dispatch_tool_call(
            agent_identity="investigation-agent",
            tool_name=tool_name,
            params={"query": "up"},
            environment="dev",
            incident_id="inc-ws2-01",
            db_session=None,
        )
    gw._record_audit_event.assert_called_once()
    assert gw._record_audit_event.call_args.kwargs.get("status") == "failed"
