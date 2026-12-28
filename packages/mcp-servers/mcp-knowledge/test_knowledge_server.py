"""Knowledge MCP server: read-through search; missing input/backend fails honestly."""

from __future__ import annotations

import pytest

from knowledge_server import (
    KnowledgeBackendUnavailable,
    MCPKnowledgeServer,
    search_runbooks,
    search_similar_incidents,
)


class _FakeService:
    def __init__(self, results):
        self.results = results
        self.last = None

    def search_similar_incidents(self, query, filters, top_k=5):
        self.last = (query, filters, top_k)
        return self.results


def _sample_results():
    from knowledge_service.schemas import SimilarIncidentResult

    return [
        SimilarIncidentResult(
            knowledge_entry_id="k-1",
            vector_id="v-1",
            title="auth-service outage",
            service="auth-service",
            severity="SEV1",
            score=0.91,
            tags={"kind": "incident"},
        )
    ]


def test_search_similar_incidents_returns_tenant_scoped_results(monkeypatch):
    fake = _FakeService(_sample_results())
    monkeypatch.setattr("knowledge_server._knowledge_service", lambda: fake)

    out = search_similar_incidents("auth outage", "tenant-1", top_k=3)

    assert out["backend"] == "qdrant"
    assert out["tenant_id"] == "tenant-1"
    assert out["result_count"] == 1
    assert out["results"][0]["title"] == "auth-service outage"
    # tenant id is required and forwarded
    assert fake.last[1].tenant_id == "tenant-1"
    assert fake.last[2] == 3


def test_search_requires_tenant_id(monkeypatch):
    monkeypatch.setattr("knowledge_server._knowledge_service", lambda: _FakeService([]))
    with pytest.raises(ValueError, match="tenant_id"):
        search_similar_incidents("query", "  ")


def test_backend_unreachable_raises_honest_error(monkeypatch):
    def _boom():
        raise ConnectionError("qdrant refused")

    monkeypatch.setattr("knowledge_server._knowledge_service", _boom)
    with pytest.raises(KnowledgeBackendUnavailable, match="source unavailable"):
        search_similar_incidents("query", "tenant-1")


def test_search_runbooks_delegates_to_same_tenant_scoped_search(monkeypatch):
    calls = {}

    def _recorder(query, tenant_id, **kw):
        calls["query"] = query
        calls["tenant_id"] = tenant_id
        calls["kw"] = kw
        return {"backend": "qdrant", "result_count": 0, "results": []}

    monkeypatch.setattr("knowledge_server.search_similar_incidents", _recorder)
    out = search_runbooks("runbook text", "tenant-9", service="auth-service", top_k=2)
    assert calls["tenant_id"] == "tenant-9"
    assert calls["kw"]["service"] == "auth-service"
    assert calls["kw"]["top_k"] == 2
    assert out["backend"] == "qdrant"


def test_server_dispatch_rejects_unknown_tool():
    with pytest.raises(ValueError):
        MCPKnowledgeServer().handle_tool_call("drop_collection", {"query": "q"})
