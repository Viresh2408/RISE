---
name: rise-safety-invariants
description: RISE's load-bearing safety invariants that code changes must not break - no autopilot, OPA fail-closed, single GitHub write path via github_service, plan-hash and approval-anchor persistence, hash-chained audit, grounded remediation, honest telemetry. Use when touching agents, execution, remediation, approval, or evidence paths. READ the relevant ADR in docs/architecture-decisions.md first.
---

# RISE Safety Invariants (never break these)

Governing principle: the system must never be more confident than the evidence supports. Nothing in this project should suggest otherwise. All the non-obvious complexity exists to enforce it.

## The invariants

1. **No autopilot flag.** No `AUTOPILOT_ENABLED` anywhere. Auto-execution needs an admin-created RiskPolicy (action_pattern + environment + risk_tier + requires_approval=false). Critical risk and rollback-less plans ALWAYS need human approval. OPA unreachable = fail closed (all approvals). If you see an env flag enabling unattended execution, flag it as a violation.
2. **Two policy layers.** Real OPA evaluation happens in the risk engine (`apps/agents/src/engines/risk_engine.py`) against `policies/*.rego`. `MCPGateway.evaluate_python_allowlist` is a static Python allow-list (defense-in-depth), NOT OPA. Names/description of these two must stay distinct.
3. **One GitHub write path (ADR-004).** Real branch/commit/PR writes: `apps/api/src/services/github_service.py` `commit_remediation_to_github`, called from `approve_action` in `apps/api/src/routers/actions.py`. `packages/mcp-servers/mcp-github` is a simulation fixture that fails closed in staging/prod. Never route real PR creation through the MCP gateway.
4. **Execution is the single choke-point (ADR-003).** The Execution Agent acquires the plan-level resource lock (spanning all steps) and verifies the plan hash. The gateway only re-verifies + non-destructive lock-owner peeks. Lock acquisition stays plan-level.
5. **Persisted approval anchor (ADR-005).** `approve_action` writes an Approval row (user_id + plan_hash + decided_at) in the same fail-loud commit as the audit event. Later executions compare the PERSISTED hash.
6. **Grounded remediation.** Fix generated only after the LLM saw real file bytes fetched from GitHub; fetch failure = requires_manual_plan=true and no LLM call. Every diff validated against the real file. Verification independently re-fetches the PR before an incident closes.
7. **Hash-chained audit.** `audit_events` append-only; hash[n] = SHA256(hash[n-1] || event_data), tenant-scoped. Audit-write failure on remediation path RAISES AUDIT_WRITE_FAILED.
8. **Read-only nodes call only the LLM gateway.** Only `execute` calls MCP. (`stream:events` consumer is ingestion, not a verifier path.)
9. **Telemetry honesty.** Raw metrics in Prometheus/logs in Loki; SQL keeps only HealthSnapshot + references. Observability MCP reports "source unavailable" (never synth data). Verification re-measures Prometheus AFTER settle window (scrape_interval + alert `for:` + margin); stale/unreachable = failed + rollback.

## When editing tests

Never weaken a test asserting these invariants; escalate to the user if business logic demands it. `tests/test_safety_invariants_regression.py` is the regression surface.

## Fail-closed pattern

When adding a decision point, ask: what happens when the evidence source is gone? The correct default is deny/closed/rollback, with a loud, typed error - not a silent fallback path.
