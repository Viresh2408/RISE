# Knowledge MCP Server

Read-through semantic search over the RISE vector knowledge base (Qdrant).

This server implements the `search_similar_incidents` and `search_runbooks`
tools on top of the shared [`knowledge_service`](../../rise-core/knowledge_service/)
package.

## Behavior

- **Read-only.** It queries the vector index and returns the real top-k
  matches; it never synthesizes entries or invents similarity scores.
- **Tenant-scoped.** `tenant_id` is required and enforced by `KnowledgeFilter`
  (and re-checked by the service). The MCP gateway additionally resolves the
  authoritative tenant from the incident/dispatch context and rejects any
  caller-supplied tenant that does not match.
- **Honest failures.** When Qdrant is unreachable or a query cannot be served,
  the server raises `KnowledgeBackendUnavailable` ("source unavailable") —
  it never returns synthetic data.

## Tools

| Tool | Description |
| --- | --- |
| `search_similar_incidents` | Return incidents semantically similar to the query within the tenant. |
| `search_runbooks` | Return knowledge/runbook entries semantically similar to the query (same tenant-scoped store). |

## Environment

- `QDRANT_URL` — Qdrant base URL (default `http://localhost:6333`)
- `QDRANT_API_KEY` — optional; omitted/placeholder keys are dropped for plain HTTP
- `QDRANT_TIMEOUT` — client timeout in seconds (default `10.0`)
