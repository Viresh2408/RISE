# RISE — Implementation Plan
> Generated from full repo audit on `feat/spec-alignment` branch (HEAD: `5f88c61`).
> This is the single source of truth for what has been built and what remains.

---

## What Has Been Built (Completed Work)

### WS-0: Data Model Foundation
Commits `d05f010` → `c73699a` (15 commits)

- **Migration 0008**: `Project` aggregate table, `project_id` FK column added to `Incident`, `RemediationAction`, `AgentRun`, and all resource/health/alerting/settings/team tables.
- **Migrations 0009–0011**: Legacy-project backfill (non-destructive downgrade via sentinel), composite `(tenant_id, project_id)` FK enforcement on all major tables.
- **New models**: `Deployment`, `ComputeResource`, `KubernetesResource`, `HealthSnapshot`, `SecurityEvent`, `AlertRule`, `Alert`, `NotificationRule`, `Secret` (reference-only), `Team`, `TeamMembership`.
- **RLS tests**: cross-tenant isolation, cross-project isolation, second-order isolation, single-head migration guard, superuser clarity tests.

### P0: Core Loop Closure
Commit `b3cd470`

- **Event consumer** (`apps/agents/src/workers/event_consumer.py`): durable XACK-after-processing Redis Streams consumer group, reclaim stale messages, idempotency via `HealthSnapshot`/`processed_event_ids`, DLQ after `EVENTS_MAX_DELIVERIES`, `PostgresSaver` for checkpoint persistence. Lifespan-started (not request-time triggered).
- **Action persistence service** (`apps/agents/src/services/action_persistence.py`): canonical write path for `RemediationAction` rows from graph output.
- **`approve_action` operational wiring**: non-GitHub human-approved actions now execute through the Execution Agent with persisted plan, re-verified plan hash, resource lock, and MCP gateway dispatch. Missing plans, `requires_manual_plan`, and drifted anchors fail closed with 409.
- **Graph fabrication removed**: hardcoded `restart_pod`/`auth-1` fallback plan in `graph.py` deleted; Decisions with no `action_plan` now escalate.
- **Decision plan node** (`apps/agents/src/nodes/decision_plan.py`): explicit node wiring the Decision Engine output into graph state.
- **Slack card update**: tenant-scoped, real incident/action IDs in block-kit payloads.
- **Incident views service** (`apps/api/src/services/incident_views.py`): DB-backed aggregation of incident detail, timeline, and RCA data.
- **Tenant-scoped Slack consumer**: consumer validates persisted tenant/project/event rows before triggering graph.
- **DLQ service** (`apps/api/src/services/ingestion/dlq.py`): project-unresolved webhook events routed to DLQ.
- **Tests**: `test_action_persistence.py`, `test_event_consumer_persistence.py`, `test_execute_no_sentinel.py`, `test_operational_execution.py`, `test_phase3_features.py`, `test_verification_lifecycle.py`.

### Spec-Alignment: Project-Scoped Monitoring & Verification
Commit `e25a279`

- **Detection loop** (`apps/api/src/services/detection/monitor_loop.py`): per-project Prometheus monitoring cycle; persists one `HealthSnapshot` per project per cycle.
- **Telemetry service** (`apps/api/src/services/telemetry/`): structured access to project health/metrics.
- **Verification router** (`apps/api/src/routers/verification.py`): `GET/POST /verification/{incident_id}` lifecycle endpoints backed by DB.
- **Repo services** (`repo_analyzer.py`, `repo_monitor.py`, `repo_scan_runner.py`, `repo_scanner.py`, `repo_urls.py`): project-linked repository analysis and monitoring.
- **Secret refs service** (`apps/api/src/services/secret_refs.py`): reference-only secret handling (no plaintext stored).
- **Dashboard routes added**: `/alerts/[alertId]`, `/auth/reset-password`, `/auth/verify`, project-scoped routes (`/projects`, `/projects/new`, `/projects/[id]`).
- **Migrations 0010–0011**: health snapshot table, project-event linkage.
- **Correlation engine** (`apps/agents/src/engines/correlation_engine.py`): cross-signal correlation of alerts, commits, and deployments.
- **Tests**: `test_event_consumer.py`, `test_correlation_engine.py`, `test_context_builder.py`, `test_verification_live_metrics.py`.

### Security Scan CI
Commit `ac47b96`

- **CI security-scan workflow** (`.github/workflows/security-scan.yml`): external scanner pipeline — `gitleaks` (secrets), `semgrep` (SAST), `trivy` (CVEs), `osv-scanner` (dependency advisories). Gates PR merges; honest pass/fail status.
- **Gitleaks config** (`.gitleaks.toml`): baseline allowlist for test fixtures, no real secrets.

### P1: Honest Telemetry, Tenant Scoping, Fail-Closed K8s
Commit `3a54619`

- **Reports router** (`reports.py`): MTTR trend buckets contain only measured resolved incidents; `has_data` sentinel, `null` autonomy metrics when no DB rows exist.
- **Incident-scoped agent steps**: `AgentStepResult` lookups join `AgentRun` and filter by `tenant_id` + `incident_id`.
- **K8s server honesty** (`mcp-kubernetes/kubernetes_server.py`): real rollback (previous ReplicaSet template), real scale/event/pod queries when API is reachable; `status: failed/unavailable` when not (no fabricated success); `simulated: true` marker on fixture responses.
- **Execution node abort**: aborts on tool result `failed`/`unavailable` or `success is False` for all tools, not just GitHub.
- **Tenant-scoped GitHub preview** (`github_preview.py`): repo resolved from `Project.repo_url`; hardcoded fallback removed.
- **Honest verification**: `inconclusive` when `health_status` is missing.
- **Project onboarding honesty**: scan-queue failures surface as `initial_scan_error`; `add_member` rejects cross-tenant users.
- **Dashboard reports page** (`app/reports/page.tsx`): sign-correct deltas, filters empty trend points.
- **Frontend API contract**: `api-client.ts` sends required idempotency header on reject/modify.

### Deploy: Real GHCR Build + Atomic Helm Rollout
Commit `5f88c61`

- **`deploy-staging.yml`**: builds and pushes `apps/api` image to GHCR, `helm upgrade --install --wait --atomic` the full `infra/k8s/helm` chart, asserts `kubectl rollout status`. Fails closed without `STAGING_KUBE_CONFIG`.
- **`deploy-prod.yml`**: same pattern, pre-deploy Alembic migration, fails closed without `PROD_KUBE_CONFIG` + `PROD_DATABASE_URL`.
- **`values-staging.yaml`**: added.
- **Canary disabled honestly**: `canary.enabled: false` in both overlays; prod overlay drops the endpoints-less canary Ingress. No fabricated canary health gate — Helm `--atomic` is the safety mechanism.
- **Infra READMEs corrected**.
- **Tests**: `tests/test_deploy_workflows.py` (60 lines, workflow-wiring assertions).

---

## Current Test Counts (last verified run)
| Suite | Count | Status |
|---|---|---|
| `poetry run pytest -q` (full unit suite) | **982 passed, 2 skipped, 27 deselected** | ✅ Green |
| `pnpm --filter rise-dashboard test` | **36 passed**, 6 files | ✅ Green |
| OPA policy tests | **19/19** | ✅ Green |
| Eval orchestration certification | **20/20** | ✅ Green |
| Eval adversarial (0 false-auto-approvals) | **10/10** | ✅ Green |
| Live PostgreSQL/Redis integration tests | ⚠️ **Not run** (Docker not available locally) | Blocked |

---

## Remaining Work

### Priority 1 — Security & Correctness Blockers

**R1.1 — ✅ CLOSED** Mandatory approval-hash anchor.
- `execution.py` enforces `requires_anchor` when `environment == "production"` or `human_approval == "approved"` or `require_approved_hash` is set.
- `test_orchestrator_approval_anchor.py` (4 tests) and `test_execute_no_sentinel.py::test_execution_requires_approved_hash_in_production` cover all paths — tampered plan, auto-rollback un-anchored, auto-execute un-anchored, production env fail-closed.

**R1.2 — ✅ CLOSED** Execution-time OPA.
- Documented as ADR-002 in `docs/architecture-decisions.md`. Gateway is an honest static Python allow-list (defense-in-depth); authoritative OPA runs upstream in the Risk Engine. Decision committed.

**R1.3 — ✅ CLOSED** Audit write failure is silent.
- `_coerce_uuid()` in `gateway.py` deterministically maps non-UUID incident IDs to uuid5 and logs a warning. Residual failures raise `AuditWriteError` loudly (never swallowed).
- Covered by `tests/integration/test_execution_agent_mcp.py::test_audit_write_coerces_non_uuid_incident_id` (passing).

---

### Priority 2 — Live Infrastructure Gates

**R2.1 — ⚠️ OPEN** Live PostgreSQL + Redis integration tests.
- Tests exist and are wired into CI (`schema-and-isolation-tests` job), but have not been run locally (Docker not available). Requires Docker Desktop or a remote Postgres 15+/Redis 7 instance.
- **Action**: Set `RISE_INTEGRATION_DATABASE_URL`, `RISE_INTEGRATION_APP_PASSWORD`, `RISE_INTEGRATION_REDIS_URL` and run `poetry run pytest -q -m integration tests/integration/`.

**R2.2 — ⚠️ OPEN** Alembic migration round-trip on real Postgres.
- Offline `--sql` generation passes. Live upgrade + downgrade of migrations 0008–0011 on a real DB is unverified.
- **Action**: Run `alembic upgrade head` + `alembic downgrade 0005_impact_risk_score` + `alembic upgrade head` on a real Postgres 15+ instance.

**R2.3 — ✅ CLOSED** Dependency CVEs patched (commit `e67ba7b`).
- Next.js upgraded 15.5.24 → 15.5.29 (resolves GHSA-2464-fhr4-w9xw, GHSA-p3m5-59mp-jv5r).
- `cross-spawn` pinned to 7.1.2 via `pnpm-workspace.yaml` overrides (resolves three GHSA advisories).
- `source-map-js` pinned to ≥1.2.2 (resolves GHSA-68fv-2mgg-jv7q).
- `pnpm audit --prod` → **zero vulnerabilities**. 36 dashboard tests pass. Build passes.

---

### Priority 3 — API Completeness

**R3.1–R3.5 — ✅ CLOSED** All five routers are real DB-backed.
- `knowledge.py`: real `KnowledgeEntry` DB queries, tenant-scoped. ✅
- `policies.py`: real `RiskPolicy` CRUD with audit events, soft-delete. ✅
- `agent_runs.py`: real `AgentRun` + `AgentStepResult` queries, tenant + incident scoped. ✅
- `root_cause_impact.py`: real `RootCause` + `ImpactAssessment` via `incident_views` service. ✅
- `compute_risk_score` signature: standardised; regression tests in `tests/test_report_risk_score_regression.py` (7 passing). ✅

---

### Priority 4 — Eval & RCA Benchmark

**R4.1 — ⚠️ OPEN (requires live LLM key)** Live RCA benchmark pilot.
- `eval/rca_judge.py` is fully implemented with a mechanism-rubric scorer. The README does not assert a specific accuracy figure and defers to `BENCHMARKS.md`.
- **To run**: `poetry run python eval/rca_judge.py --provider gemini --model gemini-1.5-pro` (or `--provider groq`). Record the accuracy number and add it to `BENCHMARKS.md`.
- Docs are already honest: orchestration certification (20/20 mock-based) is explicitly separated from the live RCA benchmark.

**R4.2 — ✅ CLOSED** E2E demo runs offline.
- `eval/e2e/run_demo.py` runs to completion with FIXTURE labels (9 fixture steps, 0 live), exits 0 when Redis is not available.
- Playwright specs in `tests/e2e/` are a single placeholder, correctly skipped when `RISE_LIVE_E2E` is not set.

---

### Priority 5 — CI Pipeline

**R5.1 — ✅ CLOSED** CI workflow fully wired.
- `ci.yml` runs: `pytest -q` (Python), OPA policy tests, Postgres/Redis integration tests (disposable services), `pnpm lint` + `pnpm test` + `pnpm build` (frontend). No checkout-only steps.

**R5.2 — ✅ CLOSED** Dashboard Dockerfile (commit `13ee019` → extended in this session).
- `apps/dashboard/Dockerfile` created: standalone Next.js server container (`output: 'standalone'` in `next.config.js`).
- Helm chart extended: `dashboard-deployment.yaml`, `dashboard-service.yaml` templates added; `dashboard` section in `values.yaml`, `values-staging.yaml`, `values-prod.yaml`.
- Both deploy workflows updated: build/push dashboard image to GHCR, `--set dashboard.image.*` in Helm rollout, `kubectl rollout status` for `rise-dashboard`.
- 7 deploy workflow tests all pass (including 4 new: dashboard image, Dockerfile, Helm values assertions).

---

### Priority 6 — Scope Decisions (Confirm In or Out)

**R6.* — ✅ CLOSED** All six scope decisions documented as ADR-007 through ADR-010 in `docs/architecture-decisions.md`:
- ADR-007: MCP AWS and MCP Slack out-of-scope (stubbed responses, log-only sender)
- ADR-008: Helm complete; Terraform/n8n reference scaffolding only
- ADR-009: OPA policy tests via CI + integration tests; no Rego unit test suite
- ADR-010: Automated continuous learning loop deferred to post-v1

---

## Updated Execution Order

**All priority items closed except R2.1–R2.2 (live infra) and R4.1 (LLM key):**

```
R2.1  →  R2.2     (live infra — docker required)
     ↓
R4.1              (RCA benchmark — LLM key required)
```

---

## Definition of Done

The project is complete when:
1. ✅ R1.1–R1.3: security blockers closed and tested.
2. ⚠️ R2.1: live Postgres + Redis integration tests pass.
3. ✅ R2.3: `pnpm audit --prod` → zero vulnerabilities.
4. ✅ R3.1–R3.5: all API routers serve real DB rows.
5. ⚠️ R4.1: live RCA benchmark run and accuracy number published.
6. ✅ `poetry run pytest -q` → **993 passing** (up from 982).
7. ✅ `pnpm build` → green on Next.js 15.5.29.
8. ✅ All R6 items have decisions documented (ADR-007 through ADR-010).
9. ✅ R5.2: Dashboard Dockerfile + Helm + deploy workflows complete.
10. ✅ R4.2: E2E demo runs offline to completion.

**Current gate blockers (require external resources):**
- R2.1–R2.2: Docker or remote Postgres 15+/Redis 7 instance
- R4.1: `GROQ_API_KEY` or `GEMINI_API_KEY` environment variable
