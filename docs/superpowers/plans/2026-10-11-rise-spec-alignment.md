# RISE Spec-Alignment Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans. This is a **program plan**: it decomposes the work into independent workstreams (WS). Each workstream gets its own detailed TDD plan (same format, this folder) before its tasks run. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Turn RISE from an incident-remediation engine into the project-centric DevOps monitoring + autonomous-remediation platform the Major Project spec describes, without weakening the existing safety/governance guarantees.

**Architecture:** Keep the proven core (LangGraph pipeline, OPA risk gating, approval anchoring, hash-chained audit, canonical GitHub write path). Add the missing layer: a first-class `Project` aggregate, a 10-step onboarding wizard, a real live-telemetry stack (sample app + Prometheus + cAdvisor + Alertmanager) feeding ingestion + multi-signal correlation, the monitoring-domain data models, a core-slice project-centric frontend, and a light Azure rebrand. Fix the two load-bearing integrity gaps (templated-patch PR, sentinel recovery metrics) so the end-to-end demo is honest.

**Tech Stack:** Python (Poetry, FastAPI, LangGraph, SQLAlchemy, Alembic, Pydantic v2), Postgres 16 + RLS / SQLite dev fallback, Redis, Qdrant, Prometheus + cAdvisor + Alertmanager, Next.js 14 (→ ≥15.5.24) App Router + Tailwind, Playwright.

**Spec:** `C:\Users\Viresh-\Downloads\major doc.pdf` (text cached at `%TEMP%\major_doc.txt`); gap analysis in memory `spec-vs-implementation-gap`.

**Scope decisions (confirmed by owner 2026-10-11):** Monitoring = demo-grade REAL telemetry. Screens = core end-to-end slice (~15–18). Theme = adopt the spec's LIGHT Azure (#155EEF).

## Global Constraints

- **No `AUTOPILOT` flag.** Auto-exec only via a scoped `RiskPolicy` row with `requires_approval=false`. Critical-risk actions and any plan without a rollback strategy ALWAYS require human approval. OPA unreachable → fail closed. (ADR-001/CLAUDE.md)
- **Two policy layers stay distinct (ADR-002):** real OPA eval lives in the Risk Engine; `MCPGateway.evaluate_python_allowlist` is a static Python allow-list, NOT OPA. Never rename/merge them.
- **One canonical GitHub write path (ADR-004):** real PRs go through `github_service.commit_remediation_to_github`, called from `approve_action`. `mcp-github` is a simulation fixture only. Never route real PRs through the MCP gateway.
- **Execution choke-point (ADR-003):** plan-level resource lock + plan-hash verify before dispatch. Lock acquisition stays plan-level.
- **Persisted approval anchor (ADR-005):** `Approval` row binds `user_id` + `plan_hash` + `decided_at` in the same fail-loud commit as the audit event.
- **Grounded remediation:** LLM sees real fetched file bytes before any fix; fetch fail → `requires_manual_plan=true`, no LLM. Every diff validated against the real file; verification re-fetches the PR from GitHub.
- **Hash-chained audit:** `hash[n]=SHA256(hash[n-1]||event)`, per tenant, append-only; audit-write failure RAISES (`AUDIT_WRITE_FAILED`).
- **`RISE_TEST_MODE=1`** disables JWT sig verify; hard-blocked outside local/test/dev/ci by the startup guard — keep it.
- **SQLite dev fallback:** `conftest.py` compiles PG types down (`JSONB→JSON`, `UUID→TEXT`, strips `gen_random_uuid()`). Every NEW model using PG types/defaults MUST survive this patching. RLS is Postgres-only.
- **Honesty invariant:** never fabricate data or confidence. Honest empty/error states everywhere. Mock/fallback is never labeled as a live result. Do not reintroduce a static "RCA accuracy ≥80%" claim. (memory `dashboard-ui-integrity-issues`)
- **Project-scoping:** every new monitoring row carries `project_id` AND `tenant_id`; `project_id` never crosses tenants.
- **Spec palette (verbatim):** Primary `#155EEF`, Hover `#1047C7`, Light `#E8F0FE`, Teal `#0F766E`, Page bg `#F8FAFC`, Card `#FFFFFF`, Border `#CBD5E1`, Text `#0F172A`, Secondary text `#475569`, Success `#15803D`, Warning `#B45309`, Critical `#B42318`, Info `#0369A1`, AI violet `#7C3AED`.
- **Frontend security floor:** upgrade Next.js to ≥15.5.24 (2 critical RCEs flagged by `pnpm audit`) as part of WS-5.
- **Platform:** Windows/PowerShell primary; `poetry` + `pnpm` are shell-agnostic. All changes land via PRs to `main`.

## Review Focus

Input/failure classes the spec implies but that are easy to leave uncovered — each gets a test in the owning workstream's detail plan:

- **Repo with no Dockerfile/compose/k8s manifest** (WS-1): analysis degrades to manual config, never crashes.
- **Prometheus/telemetry backend unreachable** (WS-2/WS-4): ingestion fails honestly ("source unavailable"); NO synthesized metrics, NO invented incidents.
- **Project with zero incidents/services/deployments** (WS-5): every screen renders an honest empty state, never demo data.
- **Single-signal correlation window** (WS-3): still produces a valid single-signal incident; multiple signals not required.
- **Target file changed upstream between plan and execute, on the new grounded path** (WS-4): plan-hash `409 ACTION_PLAN_CHANGED` still fires.
- **Secret/env values** (WS-1): never sent to RISE, returned to the UI, or logged; stored as references only (name/provider/ARN-or-path), never a value or ciphertext.
- **Project inserted between tenant and incident** (WS-0): blast-radius, Qdrant knowledge search, and the audit hash-chain must stay tenant-scoped; cross-tenant regression tests required.

---

## Workstream Decomposition & Multi-Agent Plan

Seven workstreams. WS-0 is the keystone (schema everything else binds to) and runs mostly alone first; the rest fan out in parallel, then converge. WS-7 (durable event→graph consumer) joins Phase 2 — the audit flagged the missing `stream:events` consumer as P0, and Alertmanager alerts from the new telemetry stack dead-end without it, so it must land before the Phase 4 demo can pass.

**Owner-review revisions (2026-10-11), reflected below:** single owner for ALL migrations (one Alembic head); explicit shared-file integrator step; NO raw metric/log SQL tables (read through to Prometheus/Loki, store aggregates + references only); `Secret` stores references only (name/provider/ARN-or-path), never a value or ciphertext; WS-7 added to Phase 2; tenant-isolation second-order tests (blast-radius, knowledge search); verification re-queries Prometheus with a negative "unreachable→fail" test; WS-5 re-runs axe/contrast on the Azure palette; reviewers run tests + trace the call path; a hard Phase-2 entry gate.

```
Phase 1 (foundation)      WS-0  Project aggregate + monitoring data models
                                   │  (unblocks all)
          ┌────────────────┬───────┴────────┬──────────────────┐
Phase 2   WS-1 Onboarding   WS-2 Telemetry   WS-5 Theme+scaffold  WS-4a Grounded-diff
          (parallel)        stack+ingest     (parallel)           routing (parallel)
          └────────────────┴───────┬────────┴──────────────────┘
Phase 3                     WS-3 Correlation + real detection loop
                            WS-4b/c Real recovery metrics (needs WS-2)
                            WS-5  wire screens to live data
                                   │
Phase 4                     WS-6  E2E demo + eval + docs reconciliation
```

**Agent assignment (per phase, concurrent agents):**
- **Phase 1:** 1 builder on WS-0 + 1 fresh reviewer. Everyone else waits — this is the hard dependency.
- **Phase 2:** 5 concurrent builders — WS-1, WS-2, WS-7, WS-5 (theme + scaffolding), WS-4a — each with its own fresh reviewer. Each builder adds only its OWN new files; shared wiring files are not edited by builders (see parallel-safety rule).
- **Phase 3:** 2–3 concurrent builders — WS-3, WS-4b/c, WS-5-live-wiring.
- **Phase 4:** 1–2 builders — WS-6.

**Phase-2 entry gate (hard):** Phase 2 does not start until WS-0's migrations + Pydantic DTOs are MERGED and its tests pass on both the SQLite unit path and a Postgres+RLS integration run, with the passing output pasted into the WS-0 completion note. No Phase-2 builder may begin against unmerged schema.

**Reviewer discipline (all phases):** a reviewer agent must RUN the task's tests and TRACE the call path end-to-end before approving — not read the diff alone. Prior "done" claims slipped exactly this way (a templated patch reported as a grounded fix; sentinel metrics reported as live verification). A review that didn't execute the path is not a review.

**Rule for parallel safety (from dispatching-parallel-agents):**
- **One migrations owner.** EVERY schema change for the whole plan — WS-0's models and any later table/column a workstream needs — is authored by the WS-0 agent (the schema owner) as sequential Alembic revisions off a single head. Other workstreams REQUEST schema via the owner; they never write a migration. This prevents multiple Alembic heads.
- **No builder edits shared wiring files.** `apps/api/src/main.py` (router registration + lifespan), `apps/api/src/routers/__init__.py`, `apps/dashboard/lib/api-client.ts`, and any shared `types.ts` are integration points, not build targets. Each builder adds its own router/service/module file and declares (in its completion note) the one-line registration it needs. A single **integrator agent** performs all registrations/wiring and resolves merges at the end of each phase.
- `packages/rise-core/db/models.py` + `db/migrations/` are owned exclusively by WS-0 and frozen for other Phase-2 builders.

**Before each workstream executes:** generate its detailed TDD plan (one file per WS in this folder, `2026-10-11-rise-ws<N>-<slug>.md`) following writing-plans. These program-level WS specs below are the input to that step.

---

## WS-0 — Project aggregate + monitoring-domain data models  *(Phase 1, keystone)*

**Goal:** Introduce a first-class `Project` and the monitoring entities every screen/API needs, project- and tenant-scoped, surviving the SQLite compile-down.

**Depends on:** nothing. **Blocks:** WS-1, WS-2, WS-3, WS-4b, WS-5.

**Files:**
- Modify: `packages/rise-core/db/models.py` — add models below; add `project_id` FK (nullable first, backfilled, then non-null) to `Service`, `Incident`, `Deployment`, `RemediationAction` scope as needed.
- Create: `db/migrations/versions/0008_project_aggregate.py` (+ `0009_backfill_project_scope.py` for existing rows → a default "Legacy" project per tenant).
- Modify: `conftest.py` — confirm new JSONB/UUID columns compile down; add any new type to the patch list.
- Create: `packages/rise-core/schemas/project.py`, `schemas/monitoring.py` (Pydantic v2 DTOs).
- Test: `packages/rise-core/tests/test_project_models.py`, `tests/test_rls_project_scope.py`.

**New models:** `Project` (tenant_id, name, description, tags JSONB, environment, repo_url, default_branch, deploy_config JSONB, runtime_config JSONB, health_config JSONB, status, created_by, created_at); `Deployment` (project_id, version, commit_sha, author, status, changed_files JSONB, started_at); `ComputeResource` (project_id, kind=host|container|vm|cloud, name, status, metadata JSONB); `KubernetesResource` (project_id, kind=cluster|node|namespace|pod, name, status, metadata JSONB); `AlertRule` (project_id, metric, comparator, threshold, duration_s, severity, active) + `Alert` (project_id, rule_id, state, started_at, resolved_at — a fired-alert record, NOT a metrics store); `HealthSnapshot` (project_id, service_id, status, summary JSONB, captured_at — an AGGREGATE, see below); `SecurityFinding` (project_id, severity, package, cve, runtime_impact); `Secret` (project_id, key, provider, reference — e.g. ARN / vault path / env-var name; NO value, NO ciphertext, EVER); `NotificationRule` (project_id, condition, channel, target); `Team` + `Membership` (tenant_id, user_id, role=owner|developer|viewer). Keep existing `Incident`/`Service`/`RiskPolicy`/`Approval`/`AuditEvent` — add `project_id` where they describe a monitored project.

**NO raw time-series in SQL.** Do NOT create `MetricSample`/`LogEntry` sample tables — raw metrics live in Prometheus and logs in Loki; a relational samples table bloats and duplicates them. Persist only AGGREGATES (`HealthSnapshot`) and REFERENCES (series name, label selector, Loki query). The API reads through to Prometheus/Loki via the WS-2 observability server. `AlertRule` is user-facing config that compiles to Prometheus/Alertmanager rules (WS-2/WS-3), not a trigger evaluated against a SQL table.

**Produces (interfaces later WS consume):** ORM classes + Pydantic DTOs above; `Project.id: UUID`; a `project_session()` / query helper that filters by `project_id` within the existing `tenant_session()`.

**Deliverables:** migrations apply clean on Postgres AND the SQLite unit path; RLS policy rows for every new table (Postgres-only); backfill creates one Legacy project per tenant and points existing services/incidents at it.

**Verify:** `poetry run alembic upgrade head` then `downgrade -1` round-trips; `poetry run pytest packages/rise-core/tests -q` green on SQLite; a Postgres integration test asserts cross-project AND cross-tenant reads are blocked under RLS. Second-order isolation tests (required): with a `Project` now sitting between tenant and incident, assert impact-analysis blast-radius stays within one tenant's services, Qdrant knowledge search stays tenant-scoped, and the audit hash-chain stays per-tenant. **Single-head guard (required):** a test asserts `alembic heads` returns exactly ONE head, so a stray second migration fails the build rather than relying on the single-owner discipline.

**Honesty/safety:** no behavior change to the pipeline yet; purely additive schema. Legacy backfill must be explicit (a visible "Legacy" project), never silent reinterpretation of old rows.

## WS-1 — Onboarding wizard backend  *(Phase 2)*

**Goal:** Back the 10-step add-project flow (spec screens 11–20) so a user onboards any repo without code changes.

**Depends on:** WS-0. **Blocks:** WS-5 (wizard UI), WS-6 (demo).

**Files:**
- Create: `apps/api/src/routers/projects.py` (CRUD + wizard sub-steps), `apps/api/src/services/repo_analyzer.py`, `apps/api/src/services/secret_refs.py`.
- Modify: `apps/api/src/routers/__init__.py` (register), `apps/api/src/main.py` if lifespan hooks needed.
- Test: `apps/api/tests/test_projects_api.py`, `test_repo_analyzer.py`, `test_secret_vault.py`.

**Endpoints:** `POST/GET/PATCH/DELETE /projects`; `POST /projects/{id}/connect-repo` (validate repo URL + token/App install, store `repo_url`/`default_branch`); `POST /projects/{id}/analyze` (fetch repo tree via GitHub contents API → detect language/framework/deps, Dockerfile, docker-compose.yml, k8s manifests/Helm → summary); `PUT /projects/{id}/deploy-config`, `/runtime-config`, `/dependencies`, `/health-config`; `POST /projects/{id}/secrets` (register a REFERENCE only — name + provider + ARN/vault-path/env-var-name; the actual value is never sent to or stored by RISE), `GET /projects/{id}/secrets` (names/providers/references ONLY); `GET /projects/{id}/review`; `POST /projects/{id}/finalize` (status→monitoring).

**Produces:** `GET /projects` list DTO and `GET /projects/{id}` detail DTO (WS-5 renders these); `repo_analyzer.analyze(repo_url, token) -> RepoAnalysis` reused by WS-6.

**Deliverables:** reuses the existing GitHub client (`github_file_fetcher`/`github_service` auth), not a new one. `secret_refs` stores only a pointer (name/provider/reference), mirroring the existing `IntegrationConfig.credential_ref` design — RISE never holds secret values or ciphertext; resolution happens at use-time from the external provider/env.

**Verify:** `poetry run pytest apps/api/tests/test_projects_api.py -q`; analyzer test uses a recorded repo-tree fixture (no live GitHub in unit path); a test asserts `POST`/`GET /secrets` never accept or return a secret value (reference-only).

**Honesty/safety:** repo with no deploy files → analysis returns `detected=[]` + `manual_config_required=true`, never a fabricated stack. Secrets never logged.

## WS-2 — Live telemetry stack + ingestion  *(Phase 2, the defining gap)*

**Goal:** Make RISE actually collect runtime telemetry from a running app, demo-grade and real.

**Depends on:** WS-0 (where metrics live). **Blocks:** WS-3, WS-4b/c.

**Files:**
- Modify: `docker-compose.yml` — add `prometheus`, `cadvisor`, `alertmanager`, and a **sample target app** (`infra/sample-app/`: tiny full-stack app — frontend + API + Postgres — with a toggleable fault, e.g. a connection-pool bug matching the existing monitor patterns so the demo narrative holds).
- Create: `infra/prometheus/prometheus.yml`, `infra/alertmanager/alertmanager.yml` (route to RISE `/webhooks/alertmanager`), `infra/sample-app/*`.
- Create: `packages/mcp-servers/mcp-observability/observability_server.py` — implement `query_prometheus`, `query_loki` (optional), `query_alertmanager` for real; register in the MCP gateway (replacing the `ToolNotImplementedError` stub).
- Create: `apps/api/src/services/telemetry/poller.py` (scrape Prometheus `/api/v1/query` + cAdvisor per monitored project on an interval; persist `HealthSnapshot` aggregates only — NO raw `MetricSample`/log tables per owner revision, NO `collector.py`; raw series stay in Prometheus/Loki).
- Modify: `apps/agents/src/nodes/context_builder.py` — point the Prometheus fetcher at the real `PROMETHEUS_URL`; raise the 0.1s `FETCH_TIMEOUT_S` to a real value; keep the honest "source unavailable" fallback.
- Test: `apps/api/tests/test_telemetry_poller.py`, `packages/mcp-servers/.../test_observability_server.py`.

**Produces:** `poller.query_health(project_id) -> HealthSnapshot` (aggregate + query reference, keyed by project); a real `mcp-observability` tool surface for the pipeline and WS-4.

**Deliverables:** `docker-compose up -d` brings up the sample app + Prometheus scraping it + cAdvisor + Alertmanager; RISE ingests those metrics for the onboarded sample project.

**Verify:** integration test (marked `integration`) asserts a scraped metric lands as a `HealthSnapshot` aggregate; unit test asserts Prometheus-down → `HealthSnapshot.status="unavailable"`, no synthesized values.

**Honesty/safety:** metric storage is real or absent — never a sentinel. The `get_incident` placeholder evidence ("Prometheus Metric Bus" etc.) is removed in favor of real samples or honest empties.

## WS-3 — Multi-signal correlation + real detection loop  *(Phase 3)*

**Goal:** Deliver the spec's headline intelligence: group simultaneous signals (API 5xx + DB timeout + DB CPU high) into ONE evidence-based incident, and open incidents from real runtime state.

**Depends on:** WS-0, WS-2. **Blocks:** WS-6.

**Files:**
- Create: `apps/agents/src/engines/correlation_engine.py` (time-window + dependency-graph grouping of signals → a correlated incident candidate with contributing evidence).
- Create: `apps/api/src/services/detection/monitor_loop.py` (per-project loop: evaluate `AlertRule`s against live Prometheus reads + poll health endpoints → raise `Alert` → open/dedup `Incident` with correlated signals).
- Modify: `apps/api/src/main.py` lifespan — start the per-project monitor loop alongside (not replacing) the existing GitHub code-smell monitor.
- Modify: `apps/agents/src/engines/similarity_engine.py` — keep past-incident similarity; correlation of *concurrent* signals is the new engine, kept separate.
- Test: `apps/agents/tests/test_correlation_engine.py`, `apps/api/tests/test_monitor_loop.py`.

**Produces:** `correlation_engine.correlate(signals, topology, window) -> CorrelatedIncident`; incidents now carry multiple `IncidentEvent`s + a correlation rationale.

**Deliverables:** AlertRule threshold breach on the sample app opens a real incident; three concurrent signals collapse into one incident, not three.

**Verify:** `poetry run pytest apps/agents/tests/test_correlation_engine.py -q` — multi-signal fixture → one incident; single-signal fixture → one valid incident (Review Focus).

**Honesty/safety:** correlation confidence is derived, never hardcoded; the conservative-confidence rule that drives the auto-vs-human gate still applies.

## WS-4 — Remediation integrity  *(4a Phase 2, 4b/c Phase 3)*

**Goal:** Make the real remediation path honest end-to-end: commit the GROUNDED, validated LLM diff (not a templated patch) and verify recovery from REAL telemetry (not sentinels).

**Depends on:** 4a — existing code only. 4b/c — WS-2. **Blocks:** WS-6.

**Files:**
- Modify: `apps/api/src/services/github_service.py` — accept a validated unified diff from the action-planner path; `apply_patch_to_text` becomes the fallback only when no grounded diff exists, clearly labeled.
- Modify: `apps/api/src/routers/actions.py` (`approve_action`) — source the diff from the grounded `action_planner`+`patch_validator` output; **resolve `target_file` from the incident's root cause/evidence, deleting the hardcoded `target_file = "packages/rise-core/db/session.py"` default (`actions.py:357`)**. **If the root cause yields no resolvable target file, return `requires_manual_plan` with NO PR — never fall back to another default file.** (Spot-checked 2026-10-11: `DEMO_INCIDENT_MAP` is gone from source; only stale comment references remain in `tests/test_github_path_reconciliation.py:242` and `tests/test_approval_anchor_persistence.py:52` — clean those up.) Keep plan-hash 409, resource lock 409, persisted `Approval`, fail-loud audit intact.
- Modify: `apps/agents/src/nodes/execution.py` + `verification.py` — replace hardcoded `post_action_metrics` sentinels with a real post-fix read via WS-2 `poller`; verification asserts measured recovery, not `200 OK`/`0.0`. **Before re-querying, wait a settle window LONGER than Prometheus `scrape_interval` + the alert rule's `for:` duration**, so verification cannot read pre-fix samples and wrongly conclude recovery (or non-recovery).
- Test: `apps/api/tests/test_approve_grounded_diff.py`, `apps/agents/tests/test_verification_live_metrics.py`.

**Produces:** `commit_remediation_to_github(..., diff: ValidatedDiff)`; verification result backed by `HealthSnapshot`.

**Deliverables:** an approved code-fix commits the LLM-generated, file-validated diff via the ONE canonical path; verification re-fetches the PR AND re-measures app health.

**Verify:** test asserts the committed bytes equal the validated diff (not a canned `apply_patch_to_text` replacement) and that `target_file` was resolved from the root cause, not a hardcoded default; a test asserts that when no target file is resolvable the result is `requires_manual_plan` with NO PR (no default-file fallback); test asserts upstream file change between plan and execute still raises `409 ACTION_PLAN_CHANGED` on the new path. **Three verification-timing tests (required):** (1) Prometheus unreachable → verification FAILS/escalates, never "recovered"; (2) samples read before the settle window (scrape_interval + alert `for:`) are rejected as stale, not accepted as recovery; (3) genuine post-settle recovery is read live, never from a sentinel.

**Honesty/safety:** this CLOSES two documented integrity gaps — do not reintroduce templated content or sentinels. mcp-github stays simulation-only; real PRs stay on `github_service`.

## WS-5 — Frontend: core-slice screens + light Azure rebrand  *(Phase 2 scaffold → Phase 3 live)*

**Goal:** A project-centric UI matching the spec's light theme, covering the ~15–18 core screens, honestly wired.

**Depends on:** WS-1/WS-0 APIs for live data (scaffold + theme can start against typed contracts). **Blocks:** WS-6.

**Files:**
- Modify: `apps/dashboard/app/globals.css`, `app/layout.tsx` (remove hardcoded `class="dark"`), `tailwind.config`, `components/rise/tokens.ts` — swap Midnight tokens for the spec Azure palette (Global Constraints).
- Modify: `apps/dashboard/package.json` — Next.js → ≥15.5.24; `pnpm build` must pass.
- Create (routes nested under a project): `app/projects/page.tsx` (Projects Home), `app/projects/new/*` (onboarding wizard), `app/projects/[id]/page.tsx` (Project Dashboard), `.../services`, `.../deployments`, `.../metrics`, `.../logs`, `.../insights`, `.../settings`; `app/register/page.tsx` (+GitHub login); plus re-home existing Incidents/Detail/Reports/Integrations/Policies/Knowledge under `/projects/[id]/...`.
- Modify: `apps/dashboard/lib/api-client.ts` — add project + monitoring endpoints; keep the no-fabrication stance.
- Test: `apps/dashboard` vitest for new data hooks; Playwright smoke per route.

**Produces:** the demo UI; a `useProject(id)` data layer.

**Deliverables:** light-Azure theme live; project-centric nav; every new screen honest empty/error states.

**Verify:** `pnpm lint && pnpm build` green; Playwright renders each core route against a seeded project; a zero-data project shows empty states, not demo data (Review Focus). **Re-run accessibility on the new palette:** the prior WCAG/axe pass was against the dark/cream/violet theme and is now invalid — run axe on every core screen and confirm contrast, in particular white text on primary `#155EEF` meets WCAG AA (≥4.5:1; rough estimate ~5.4:1 — let axe confirm, don't assume).

**Honesty/safety:** carry the memory `dashboard-ui-integrity-issues` fixes — no fabricated confidence/metrics, no `data || DEMO_*`, real severity badges, no native `alert()/confirm()`.

## WS-7 — Durable event→graph consumer  *(Phase 2, P0)*

**Goal:** Close the P0 gap the audit named: nothing consumes `stream:events`, so inbound alerts never trigger the agent graph. Without this, Alertmanager alerts from the WS-2 telemetry stack dead-end and the Phase-4 demo cannot run end-to-end.

**Depends on:** WS-0 (incident/project schema). **Blocks:** WS-6 (the E2E demo needs auto-triggering).

**Files:**
- Create: `apps/agents/src/workers/event_consumer.py` — a durable `stream:events` (Redis Stream) consumer. Resolves project/tenant, invokes the compiled LangGraph for the incident.
- Modify: `apps/api/src/main.py` lifespan (via the integrator) — start the consumer; set `AUTO_RUN_AGENT_GRAPH` semantics so webhook/Alertmanager-ingested incidents flow into the graph.
- Modify: the webhook ingestion path to publish onto `stream:events` after creating the `Incident` (if it does not already).
- Reuse: the existing `apps/api/src/services/ingestion/dlq.py` for poison messages.
- Test: `apps/agents/tests/test_event_consumer.py`.

**Required consumer semantics (delivery is at-least-once):**
- **Consumer group**, and `XACK` only AFTER the graph step for that event has been processed — never ack-on-read.
- **Reclaim** pending entries from a crashed/stalled worker (`XAUTOCLAIM`/`XPENDING`) so no incident is stranded.
- **Idempotent processing** keyed on event id (dedup) — a redelivered duplicate must not start a second run.
- **Poison messages → DLQ** (reuse `dlq.py`), never an infinite retry loop.
- The graph MUST use the **Postgres checkpointer (`PostgresSaver`), not `MemorySaver`**, on this path — otherwise a worker restart loses paused/awaiting-human incidents (the exact durability failure fixed earlier).

**Produces:** a running pipeline — alert → webhook → `stream:events` → consumer → agent graph → decision/execute/verify — the backbone the demo rides.

**Deliverables:** an alert posted to `/webhooks/alertmanager` (or emitted by the WS-2 stack) results in an agent run WITHOUT a manual trigger, durably across a worker restart via `PostgresSaver`.

**Verify:** `poetry run pytest apps/agents/tests/test_event_consumer.py -q`; an integration test posts an alert and asserts an `AgentRun` is created and advances; a redelivered event id does not double-run (idempotency); **a kill-worker-mid-run test** stops the worker during a run and asserts the stream entry is reclaimed and the run resumes from the Postgres checkpoint (not restarted from scratch, not lost).

**Honesty/safety:** auto-triggering the GRAPH does not auto-EXECUTE remediation — the decision/approval gate (RiskPolicy, critical→approval, OPA fail-closed) is unchanged. This wires detection→analysis, not detection→unattended-fix.

## WS-6 — E2E demo, eval, docs reconciliation  *(Phase 4)*

**Goal:** Prove the spec's Q6 narrative end-to-end and leave the docs honest.

**Depends on:** all. 

**Files:**
- Create: `eval/e2e/demo_scenario.md` + a scripted run; `apps/dashboard/e2e/full-flow.spec.ts` (Playwright: onboard sample app → inject fault → detect via telemetry → correlate → RCA → policy decision → grounded PR → verify recovery → report).
- Modify: `RISE_ARCHITECTURE_AND_STATUS.md`, `docs/implementation-plan.md`, `README.md`, `CLAUDE.md`, `docs/architecture-decisions.md` — add the Project/telemetry architecture; resolve the test-count / "0 open items" / phase-numbering contradictions the docs audit found.
- Test: the E2E spec IS the test.

**Deliverables:** one command/story demonstrates detect→fix→verify on the real sample app; status docs reconciled to a single current truth.

**Verify:** E2E passes; `poetry run pytest -q` + `poetry run pytest -m integration` + `pnpm build` all green; `scripts/verify_chain.py` passes on the demo tenant.

**Honesty/safety:** report the eval honestly (orchestration certification vs RCA pilot stay distinct; no static ≥80% claim).

---

## Descope Order (if time runs short)

The **minimum viable demo** (the spec's Q6 narrative) is: onboard the sample app → inject a fault → telemetry detects it → RCA → policy decision → grounded PR fix → verify recovery from live telemetry → report. That requires WS-0, WS-1 (onboarding), WS-2 (metrics telemetry + sample app), WS-7 (auto-trigger + Postgres checkpointer), WS-4 (grounded fix + real verify), and a minimal WS-5 (Projects Home, onboarding, Project Dashboard, Incident Detail). Cut in this order, highest-number first:

1. **Multi-signal correlation (WS-3 correlation engine) — cut FIRST.** Keep the single-signal detection loop so one real signal drives one incident; drop the "join API 5xx + DB timeout + DB CPU into one root cause" engine. The demo still works end-to-end on one signal.
2. **Breadth screens** — trim WS-5 to the minimal demo set above; drop Services/Deployments/Metrics/Logs/Insights detail screens.
3. **Settings screens** — Team, Notifications, Secrets, Security & Code Quality.
4. **Loki/log read-through** — keep Prometheus metrics only; drop log querying.

Non-negotiable (never cut, they are the honesty spine): grounded diff on the real PR path, live-telemetry verification with the settle window, the safety/approval gates, and tenant isolation. **Deadline drives how far down this list we start — see the open question at the end.**

## Self-Review

- **Spec coverage:** Public/landing + auth → WS-5 (+register). Projects Home + onboarding 11–20 → WS-1 + WS-5. Main-app monitoring screens 21–37 → WS-5 backed by WS-0/WS-2/WS-3. Settings 38–44 → WS-0 (Team/Secret/Notification models) + WS-5. Live telemetry/correlation (spec core) → WS-2/WS-3. Pipeline auto-trigger (`stream:events` consumer, P0) → WS-7. GitHub remediation + verify → WS-4. Reports → existing + WS-5. Light theme → WS-5. Demo narrative → WS-6. No spec area left without an owning WS.
- **Deferred by scope decision (core slice, not all 44):** standalone Product/Features, Documentation hub, Verify/Reset auth screens, Kubernetes/Infrastructure deep views, Dependency Map, Security & Code Quality, Alert Details — tracked for a later breadth pass, not Phase 1–4.
- **Interface consistency:** `Project.id: UUID` (WS-0) consumed by WS-1/2/3/5/7; `poller.query_health -> HealthSnapshot` (WS-2) consumed by WS-3/WS-4; `ValidatedDiff` (WS-4) sourced from action-planner; `stream:events` producer (webhooks) ↔ consumer (WS-7) — names fixed here.
- **Review Focus:** all seven items assigned to an owning WS with a named test above.
