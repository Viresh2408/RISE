"""Phase 6 regression: MCP read tools fail honestly without a reachable backend.

mcp-knowledge (``search_similar_incidents`` / ``search_runbooks``) and
mcp-observability (``query_prometheus`` / ``query_loki`` / ``query_alertmanager``)
are implemented as read-through servers. With no live backend they raise a typed,
honest error — never synthetic data and never a silent stub.

Knowledge reads are strictly tenant-scoped:
- When an incident is provided, its persisted tenant is authoritative. If that
  tenant cannot be verified (no DB session, lookup failure, or unknown incident)
  the gateway DENIES — it never falls back to a caller-supplied tenant.
- When no incident is provided, the dispatch-time tenant is authoritative and any
  conflicting caller-supplied tenant is rejected.
"""

import uuid

import pytest
from unittest.mock import MagicMock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from db.base import Base
from db.models import Incident
from mcp_client.gateway import MCPGateway, ToolBlockedError


class _FakeKnowledgeServer:
    """Minimal stand-in that fails the way the real server does without Qdrant."""

    def handle_tool_call(self, tool_name, params):
        from knowledge_server import KnowledgeBackendUnavailable

        raise KnowledgeBackendUnavailable("no qdrant backend in test")


class _CaptureKnowledgeServer:
    def __init__(self):
        self.last_params = None
        self.last_tool = None

    def handle_tool_call(self, tool_name, params):
        self.last_tool = tool_name
        self.last_params = params
        return {"backend": "qdrant", "result_count": 0, "results": []}


_AUTH_TENANT = "tenant-AUTHORITATIVE"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "tool_name",
    ["search_similar_incidents", "search_runbooks"],
)
async def test_knowledge_tools_fail_honestly_without_backend(tool_name):
    """A reachable server is required; absence is an honest failure, not success."""
    from knowledge_server import KnowledgeBackendUnavailable

    gw = MCPGateway()
    gw.knowledge_server = _FakeKnowledgeServer()
    gw._record_audit_event = MagicMock()

    with pytest.raises(KnowledgeBackendUnavailable, match="source unavailable"):
        await gw.dispatch_tool_call(
            agent_identity="investigation-agent",
            tool_name=tool_name,
            params={"query": "up", "tenant_id": _AUTH_TENANT},
            environment="dev",
            incident_id=None,
            tenant_id=_AUTH_TENANT,
            db_session=None,
        )
    gw._record_audit_event.assert_called_once()
    assert gw._record_audit_event.call_args.kwargs.get("status") == "failed"


@pytest.mark.anyio
async def test_knowledge_rejects_caller_supplied_foreign_tenant():
    """A caller-supplied tenant_id that differs from the authenticated tenant is blocked."""
    gw = MCPGateway()
    gw.knowledge_server = _CaptureKnowledgeServer()
    gw._record_audit_event = MagicMock()

    with pytest.raises(ToolBlockedError, match="does not match") as exc_info:
        await gw.dispatch_tool_call(
            agent_identity="investigation-agent",
            tool_name="search_similar_incidents",
            params={"query": "auth", "tenant_id": "tenant-FOREIGN"},
            environment="dev",
            incident_id=None,
            tenant_id=_AUTH_TENANT,
            db_session=None,
        )
    assert exc_info.value.reason == "tenant_mismatch"
    # Exactly one audit event, recorded as a blocked/DENIED denial — not a
    # contradictory "failed" entry.
    gw._record_audit_event.assert_called_once()
    kwargs = gw._record_audit_event.call_args.kwargs
    assert kwargs["action"] == "DENIED:search_similar_incidents"
    assert kwargs["status"] == "blocked"


@pytest.mark.anyio
async def test_knowledge_injects_authoritative_tenant_when_omitted():
    """When the agent omits tenant_id, the gateway injects the authoritative tenant."""
    gw = MCPGateway()
    cap = _CaptureKnowledgeServer()
    gw.knowledge_server = cap
    gw._record_audit_event = MagicMock()

    await gw.dispatch_tool_call(
        agent_identity="investigation-agent",
        tool_name="search_runbooks",
        params={"query": "runbook"},
        environment="dev",
        incident_id=None,
        tenant_id=_AUTH_TENANT,
        db_session=None,
    )
    assert cap.last_params["tenant_id"] == _AUTH_TENANT


@pytest.mark.anyio
async def test_knowledge_allows_matching_supplied_tenant():
    """A matching caller-supplied tenant_id is allowed and reaches the server."""
    gw = MCPGateway()
    cap = _CaptureKnowledgeServer()
    gw.knowledge_server = cap
    gw._record_audit_event = MagicMock()

    await gw.dispatch_tool_call(
        agent_identity="investigation-agent",
        tool_name="search_similar_incidents",
        params={"query": "auth", "tenant_id": _AUTH_TENANT},
        environment="dev",
        incident_id=None,
        tenant_id=_AUTH_TENANT,
        db_session=None,
    )
    assert cap.last_params["tenant_id"] == _AUTH_TENANT


@pytest.mark.anyio
async def test_knowledge_no_incident_lookup_falls_back_to_caller():
    """When an incident is given but its tenant cannot be verified, the gateway
    DENIES even if the caller supplied a matching dispatch tenant — it must not
    fall back to caller-supplied input."""
    gw = MCPGateway()
    gw.knowledge_server = _CaptureKnowledgeServer()
    gw._record_audit_event = MagicMock()

    with pytest.raises(ToolBlockedError, match="cannot resolve authoritative tenant") as exc_info:
        await gw.dispatch_tool_call(
            agent_identity="investigation-agent",
            tool_name="search_similar_incidents",
            params={"query": "auth", "tenant_id": _AUTH_TENANT},
            environment="dev",
            incident_id="inc-phase6-01",  # no DB session -> tenant unverifiable
            tenant_id=_AUTH_TENANT,
            db_session=None,
        )
    assert exc_info.value.reason == "tenant_unresolved"


def _make_incident_session(tenant_str: str):
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    incident_id = uuid.uuid4()
    db.add(
        Incident(
            id=incident_id,
            tenant_id=uuid.UUID(tenant_str),
            title="knowledge incident",
            description="",
            status="investigating",
            severity="SEV2",
        )
    )
    db.commit()
    return db, incident_id


@pytest.mark.anyio
async def test_knowledge_uses_incident_persisted_tenant():
    """The incident's persisted tenant is authoritative over the dispatch tenant."""
    _INCIDENT_TENANT = "22222222-2222-2222-2222-222222222222"
    _DISPATCH_TENANT = "tenant-DISPATCH"

    db, incident_id = _make_incident_session(_INCIDENT_TENANT)
    try:
        # Supplying the incident's tenant is allowed, even though the dispatch
        # tenant differs.
        gw = MCPGateway()
        cap = _CaptureKnowledgeServer()
        gw.knowledge_server = cap
        gw._record_audit_event = MagicMock()
        await gw.dispatch_tool_call(
            agent_identity="investigation-agent",
            tool_name="search_similar_incidents",
            params={"query": "auth", "tenant_id": _INCIDENT_TENANT},
            environment="dev",
            incident_id=str(incident_id),
            tenant_id=_DISPATCH_TENANT,
            db_session=db,
        )
        assert cap.last_params["tenant_id"] == _INCIDENT_TENANT

        # Supplying the dispatch tenant instead of the incident's tenant is a
        # mismatch and is denied.
        gw2 = MCPGateway()
        gw2.knowledge_server = _CaptureKnowledgeServer()
        gw2._record_audit_event = MagicMock()
        with pytest.raises(ToolBlockedError, match="does not match") as exc_info:
            await gw2.dispatch_tool_call(
                agent_identity="investigation-agent",
                tool_name="search_similar_incidents",
                params={"query": "auth", "tenant_id": _DISPATCH_TENANT},
                environment="dev",
                incident_id=str(incident_id),
                tenant_id=_DISPATCH_TENANT,
                db_session=db,
            )
        assert exc_info.value.reason == "tenant_mismatch"
    finally:
        db.close()
