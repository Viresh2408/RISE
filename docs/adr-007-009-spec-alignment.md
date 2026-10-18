# ADRs 007–009 — Spec-Alignment Phases 2–3

Companion to `architecture-decisions.md` (ADRs 001–006). These three record the
load-bearing choices of the project-centric expansion. They are normative:
code that contradicts them is a bug.

---

## ADR-007: Project Aggregate + No Raw Time-Series in SQL

- **Status**: Accepted and implemented (WS-0, WS-1)
- **Date**: 2026-10-12

A first-class `Project` sits between tenant and incident/service/deployment.
Every monitoring row carries `project_id` AND `tenant_id`; composite FKs
`(tenant_id, project_id) -> projects(tenant_id, id)` make cross-tenant
project references impossible at the database level, and RLS policies scope
every new table by tenant.

Raw metrics live in Prometheus and logs in Loki. SQL persists only AGGREGATES
(`HealthSnapshot`) and REFERENCES (series name, label selector, Loki query).
A relational samples table would bloat and duplicate the telemetry backends;
the API reads through to them via the observability server.

`Secret` stores references only (name/provider/ARN-or-path) — never a value
or ciphertext, enforced at the service layer (`secret_refs.py`) and the API
boundary (Pydantic `extra="forbid"`).

---

## ADR-008: Grounded Remediation + Live Verification with Settle Window

- **Status**: Accepted and implemented (WS-4a, WS-4b/c)
- **Date**: 2026-10-12

Two documented integrity gaps closed:

1. **Templated-patch PR.** `commit_remediation_to_github` accepts a validated
   unified diff from the action-planner + patch-validator path and applies it
   to the real just-fetched file bytes. `apply_patch_to_text` is fallback-only,
   explicitly labeled `templated_fallback`. `approve_action` resolves
   `target_file` from the grounded plan / root-cause evidence — no hardcoded
   default; unresolvable means `409 MANUAL_PLAN_REQUIRED` with NO PR.
2. **Sentinel recovery metrics.** Project-scoped executions read post-fix
   state live via the telemetry poller (unreachable becomes honest
   `missing_data`, never a fabricated `200 OK`). Verification re-queries
   Prometheus **after a settle window LONGER than scrape_interval + the alert
   rule's `for:` duration**; pre-settle samples are rejected as stale, and an
   unreachable backend forces failed + rollback.

The single canonical GitHub write path (ADR-004), plan-hash 409, resource-lock
409, persisted approval anchor (ADR-005), and fail-loud audit are unchanged.

---

## ADR-009: Detection Loop + Durable Event Consumer

- **Status**: Accepted and implemented (WS-3, WS-7)
- **Date**: 2026-10-12

`stream:events` has a durable consumer-group reader (`event_consumer.py`):
XACK only after the graph step processes, XAUTOCLAIM reclaim of crashed
workers, entry-id idempotency, poison messages to the DLQ, and the Postgres
checkpointer (`PostgresSaver`) — never `MemorySaver` — on this path so a
restart resumes paused/awaiting-human runs.

The per-project detection loop (`monitor_loop.py`) evaluates `AlertRule`s
against live Prometheus per cycle and opens/dedups incidents with correlated
signals (correlation_engine: time-window + dependency-graph grouping,
derived — never hardcoded — confidence). It runs ALONGSIDE the GitHub
code-smell monitor. Prometheus-down means rules are skipped honestly: no
synthesized metrics, no invented incidents.

Auto-triggering the GRAPH does not auto-execute remediation: the
decision/approval gate (RiskPolicy, critical→approval, OPA fail-closed) is
unchanged. This wires detection→analysis, not detection→unattended-fix.
