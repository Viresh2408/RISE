"""Knowledge MCP server — read-through semantic search over the RISE vector KB.

Backed by the shared ``knowledge_service`` package (Qdrant). This is a
read-only server: it queries the vector index and returns the real top-k
matches. When Qdrant is unreachable or the query cannot be served it raises
honestly (``KnowledgeBackendUnavailable``) — it NEVER synthesizes entries or
invents similarity scores.

Tenant scoping is enforced by ``KnowledgeFilter`` (and re-checked by the
service): ``tenant_id`` is required on every search, so there is no path to a
cross-tenant read.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


class KnowledgeBackendUnavailable(Exception):
    """Raised when the vector backend cannot be reached or a search cannot run."""

    def __init__(self, detail: str) -> None:
        self.detail = detail
        super().__init__("knowledge source unavailable: " + detail)


def _knowledge_service() -> Any:
    """Build a KnowledgeService bound to the configured Qdrant client.

    Imports are deferred so this module can be imported even where the vector
    stack is not installed; only a *call* requires the backend.
    """
    from knowledge_service.client import get_qdrant_client
    from knowledge_service.service import KnowledgeService

    return KnowledgeService(qdrant_client=get_qdrant_client())


def _run_search(
    query: str,
    tenant_id: str,
    *,
    service: Optional[str] = None,
    severity: Optional[str] = None,
    top_k: int = 5,
) -> Dict[str, Any]:
    if not query or not query.strip():
        raise ValueError("query is required for knowledge search")
    if not tenant_id or not tenant_id.strip():
        raise ValueError("tenant_id is required — cross-tenant searches are not permitted")

    try:
        from knowledge_service.schemas import KnowledgeFilter

        svc = _knowledge_service()
        filt = KnowledgeFilter(tenant_id=tenant_id, service=service, severity=severity)
        results = svc.search_similar_incidents(query, filt, top_k=top_k)
    except KnowledgeBackendUnavailable:
        raise
    except Exception as exc:
        logger.warning("knowledge search failed: %s", exc)
        raise KnowledgeBackendUnavailable(str(exc)) from exc

    return {
        "backend": "qdrant",
        "query": query,
        "tenant_id": tenant_id,
        "result_count": len(results),
        "results": [r.model_dump() for r in results],
    }


def search_similar_incidents(
    query: str,
    tenant_id: str,
    *,
    service: Optional[str] = None,
    severity: Optional[str] = None,
    top_k: int = 5,
) -> Dict[str, Any]:
    """Return incidents semantically similar to *query* within the tenant."""
    return _run_search(query, tenant_id, service=service, severity=severity, top_k=top_k)


def search_runbooks(
    query: str,
    tenant_id: str,
    *,
    service: Optional[str] = None,
    severity: Optional[str] = None,
    top_k: int = 5,
) -> Dict[str, Any]:
    """Return runbook/knowledge entries semantically similar to *query*.

    The RISE knowledge base stores incident context and runbook guidance in one
    tenant-scoped vector collection, so this is a read-through of the same
    store. It never fabricates an entry that is not actually present.
    """
    return search_similar_incidents(query, tenant_id, service=service, severity=severity, top_k=top_k)


class MCPKnowledgeServer:
    """MCP tool surface for the knowledge base (read-only)."""

    TOOLS = ("search_similar_incidents", "search_runbooks")

    def handle_tool_call(self, tool_name: str, params: Dict[str, Any]) -> Dict[str, Any]:
        if tool_name not in self.TOOLS:
            raise ValueError(f"Unknown knowledge tool: {tool_name}")

        query = str(params.get("query") or "")
        tenant_id = str(params.get("tenant_id") or "")
        service = params.get("service")
        severity = params.get("severity")
        try:
            top_k = int(params.get("top_k", 5))
        except (TypeError, ValueError):
            top_k = 5

        return _run_search(
            query,
            tenant_id,
            service=str(service) if service is not None else None,
            severity=str(severity) if severity is not None else None,
            top_k=top_k,
        )
