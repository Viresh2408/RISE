# Implementation progress and verification

## 2026-12-29 — fresh production-readiness verification

### Implemented / fixed

- Verification Agent now preserves deterministic, measured health evidence instead
  of replacing it with an LLM result. This fixes healthy verification tests while
  retaining fail-inconclusive behavior for missing or ambiguous evidence.
- Updated the transitive `orjson` lock from 3.11.9 to 3.13.0 during dependency
  remediation; see the 2026-12-31 recheck below. Current OSV metadata still marks
  an existing CRITICAL advisory as affecting 3.13.0 (covered by the pre-existing
  waiver), so this is not a clean upstream fix.
- Redacted live credential values from the local ignored `.env` file after Gitleaks
  and Trivy identified secrets on disk. No credential rotation or external
  authorization can be claimed; provider-side confirmation remains required.

### Fresh verified results

| Gate | Result |
| --- | --- |
| Backend unit suite | `1030 passed, 2 skipped, 27 deselected` |
| Live integration subset | `2 passed` for PostgreSQL audit immutability and project-scope RLS |
| Dashboard Vitest | `38 passed` |
| Dashboard lint | `0 errors, 1 Next.js custom-font warning` |
| Dashboard production build | `16 static pages generated; 25 route entries` |
| Orchestration certification | `30/30 passed` (Golden 20/20, Adversarial 10/10) |
| OPA | `opa fmt --fail` clean; policy tests `19/19 passed` |
| Helm | staging and prod lint passed; staging/prod manifests rendered |
| Dashboard Docker image | Build passed |
| API Docker image | Build passed; CPU-only Torch runtime smoke passed (`2.13.0+cpu`, CUDA unavailable) |
| CI run at `0a57c92` | **BLOCKED**: `gh` CLI is unavailable in this environment |
| Semgrep `p/security-audit` | `0 findings`, 503 Git-tracked targets |
| Trivy config | `0 misconfigurations` across 30 detected configuration files |
| Trivy filesystem gate | `0 unwaived CRITICAL/HIGH`; existing time-boxed waivers were applied |
| OSV CRITICAL/HIGH gate | **FAIL**: 1 unwaived HIGH, `GHSA-gxwc-9pfr-x84p` in `orjson 3.13.0`; no fixed PyPI release was available at scan time |
| Gitleaks | `no leaks found`, 42 commits scanned |
| Live PostgreSQL/Redis/Qdrant readiness | `all connected` |
| FastAPI live health/readiness | `/healthz` 200, `/readyz` 200 |
| Prometheus/Qdrant/sample-app live probes | all HTTP 200 |
| Next.js live page | HTTP 200 |

### API image and dependency-scan follow-up

- The previous Linux dependency-install stage took `927.8 s` while resolving
  CUDA/NVIDIA Torch wheels. The CPU-only lock resolved the API builder stage in
  `276.4 s` and installed no CUDA/NVIDIA wheels; the complete API image build
  and an in-image Torch smoke test both passed.
- The fresh OSV scan found `GHSA-gxwc-9pfr-x84p`, a HIGH heap-buffer-overflow
  advisory affecting `orjson 3.12.0` through `3.13.0`. PyPI exposed no fixed
  version as of 2026-12-31; PyPI's latest is 3.13.0. The trigger is
  `orjson.dumps()` serializing a list/tuple with strings followed by numbers,
  which can overrun the output buffer (CWE-122), crash, disclose prior heap
  data, or potentially enable code execution. No RISE-specific attacker path
  was established.
- `orjson` is not imported by RISE's Python source, but it is a required
  transitive runtime dependency: `langgraph-sdk` imports it for HTTP/SSE/WS
  serialization, `langgraph`'s Postgres store uses it for JSON encode/decode,
  and `langsmith` includes an orjson adapter. Removing it from the lock or
  runtime would break those packages. The required range is `>=3.11.5`.
- No currently published `orjson` release satisfies both the required range and
  the known advisory set: the new HIGH affects 3.12.0–3.13.0; the existing
  CRITICAL `GHSA-x24x-6cph-g679` is listed by OSV as affecting 3.10.6–3.13.0
  and is only suppressed by the existing time-boxed waiver. The 3.11.x versions
  meet the dependency minimum but are still in that CRITICAL range. The claim
  that 3.13.0 fixed that CRITICAL is not supported by the current OSV record.
- **Decision:** no safe code/lock change is available; no waiver was added.
  The OSV gate remains a merge blocker. A short-dated proposed OSV exception
  (`GHSA-gxwc-9pfr-x84p`, `ignoreUntil = 2027-01-15`) is drafted in
  `docs/reports/pr-feat-spec-alignment.md` for explicit review only. Its owner
  and sign-off remain blank, and it has not been added to `osv-scanner.toml`.
- Waiver counts remain 81 Trivy entries and 66 OSV entries (145 unique IDs),
  all expiring `2027-01-31`; owner and sign-off remain blank. The new orjson
  advisory is intentionally not part of that inventory.

### Measured local endpoint latency

| Endpoint | HTTP | Measured latency |
| --- | --- | --- |
| FastAPI `/healthz` | 200 | 572.9 ms |
| FastAPI `/readyz` | 200 | 1299.3 ms |
| Next.js `/` | 200 | 5973.1 ms |
| Prometheus `/-/healthy` | 200 | 254.2 ms |
| Qdrant `/healthz` | 200 | 492.8 ms |
| Sample app `/health` | 200 | 436.0 ms |

These are cold/local measurements, not load-test or release-latency claims.

### External blockers

- Live GitHub repository writes, PR verification, Gemini/LLM calls, Slack/AWS,
  rollback drills, and the full incident lifecycle cannot be certified because
  credentials and an external Kubernetes cluster are not available in the local
  environment.
- Provider-side rotation of previously exposed credentials was not performed.
- Waivers in `.trivyignore.yaml` and `osv-scanner.toml` remain time-boxed to
  `2027-01-31`; owner and sign-off fields are blank pending an authorized review.
- Dashboard and API Docker image builds passed. The API lock selects CPU-only
  Torch outside macOS; the builder install stage improved from `927.8 s` to
  `276.4 s`, and the built image reports `torch 2.13.0+cpu`.
- The current OSV CRITICAL/HIGH gate is **not green**: the new, unwaived
  `GHSA-gxwc-9pfr-x84p` finding affects the latest upstream `orjson` release.
  Do not merge until a fixed upstream version is locked and the gate passes.
- GitHub Actions on `0a57c92` could not be inspected because `gh` is unavailable;
  inspect the run before merge. Helm lint/render and local readiness passed, but
  no production-cluster deployment was tested.

### Follow-up at `0a57c92`

- The historical RCA report `eval/artifacts/89df4fa4` records 12 provider-rate-
  limited errors and one scored miss. The scored response said “incorrect” and
  “lacking”; that run's older frozen rubric only recognized “missing,” “not
  included,” “omitted,” and “not valid for.” The current frozen rubric recognizes
  those equivalent terms and `test_scenario4_rubric_accepts_equivalent_mechanism_phrasing`
  passes without changing the scoring gate. A live rerun remains pending a rotated
  provider key.
- RCA retry metadata was read before provider calls, so the old report could omit
  retry counts. The runner now records retries after each scenario, carries through
  numeric or HTTP-date `Retry-After`, and retains bounded concurrency and pacing.
- Targeted RCA and gateway tests: `37 passed`.

> **Status source of truth.** This file is the canonical, code-verified status record.
> When it disagrees with `RISE_ARCHITECTURE_AND_STATUS.md` (target-state diagrams),
> `document.md` (older addendum), or the historical `docs/launch-checklist-signoff.md`
> (superseded), this file wins. Claims below are bounded to what was actually executed.

## 2026-12-08 — P0 correctness fixes (verified)

### Changes

- **Operational execution wired (ADR-003 / ADR-005).**
  `apps/api/src/routers/actions.py`: `approve_action` no longer returns
  `ACTION_EXECUTOR_UNAVAILABLE` for non-GitHub actions. Human-approved
  `restart_pod` / `scale` / `rollback`-style actions now execute through the
  Execution Agent with the persisted plan (never fabricated), a re-verified plan
  hash against the persisted `Approval` anchor, the plan-level resource lock, and
  MCP-gateway dispatch. Verification is independent; success is only claimed when
  the execution succeeded AND verification passed. Missing plans,
  `requires_manual_plan`, and drifted anchors fail closed with 409.
- **No fabricated fallback plan.** `apps/agents/src/orchestrator/graph.py`:
  removed the hardcoded `restart_pod` / `auth-1` fallback; a Decision that carries
  no `action_plan` now escalates for human review instead of inventing one.
- **Deploy workflow honesty.** `.github/workflows/deploy-staging.yml` no longer
  claims the Helm chart lacks `Chart.yaml` / templates (it ships both);
  `deploy-prod.yml` no longer asserts a fabricated "zero elevated error rate"
  canary result.
- **Event consumer docs.** `apps/agents/src/workers/event_consumer.py` now
  accurately states that it starts new runs and preserves paused checkpoints
  durably, and does not itself interrupt-resume a paused thread.

### Verification

| Command | Result |
| --- | --- |
| `poetry run pytest -q` | **949 passed, 2 skipped, 27 deselected** |
| `poetry run ruff check` on changed sources/tests | Passed |

## 2026-10-04 — Phase 1: in progress

This record follows the approved 11-phase implementation roadmap. Backend unit
checks are green; Phase 1 is not complete until the dependency/build and live
infrastructure gates below are resolved. No production-readiness claim follows
from the offline tests.

### Changes in this continuation

- **Approval lifecycle** — `apps/api/src/routers/actions.py`: durable, operation-
  and actor-bound idempotency for approve/reject/modify; conditional pending-action
  claims comparing the unchanged plan; expiry checks; rollback on audit failure;
  terminal actions cannot be edited/resurrected. Intent is committed before external
  writes, and completion/result/audit commit together. Deployed actors must be
  provisioned for the action's tenant. Manual plans cannot execute as a generic fix.
- **API boundaries** — `apps/api/src/middleware/envelope.py`, `main.py`,
  `routers/webhooks.py`: structured Redis-lock 503 responses; deployed Slack
  approve/reject/modify callbacks are refused until real actor/action/plan binding
  exists. Fixture-named action IDs no longer manufacture conflict results.
- **Tenant transactions** — `packages/rise-core/db/session.py`:
  transaction-local RLS scope survives commits/rollbacks; borrowed sessions clear
  their scope and cannot switch tenants; local in-memory SQLite uses StaticPool.
  `apps/agents/src/orchestrator/graph.py` and `nodes/investigation.py` now use the
  scoped session itself rather than opening a separate unscoped one.
- **Audit integrity** — `packages/rise-core/db/models.py`,
  `apps/api/src/middleware/audit.py`: the tenant row remains the serialization lock;
  the immutable tail is read under READ COMMITTED without requiring revoked UPDATE
  privileges on audit rows. See ADR-006 and the restricted-role concurrency test.
- **Execution boundary** — `packages/rise-core/mcp_client/gateway.py`, `lock.py`:
  production/unknown-deployment writes are denied at dispatch regardless of plan
  parameters; deployed writes must persist audit intent before dispatch. Resource
  leases have unique nonces distinct from stable ownership, with atomic release.
- **Evidence/policy** — `apps/agents/src/engines/decision_engine.py`,
  `risk_engine.py`, `policies/approval_rules.rego`: missing RCA confidence is zero,
  not an invented 95%; inactive or wrongly scoped policies cannot authorize auto
  execution; production autonomy remains blocked by the in-process transport.
- **Frontend API contract** — `apps/dashboard/lib/api-client.ts`: reject/modify
  send the now-required idempotency header.
- **Test isolation/CI** — `conftest.py`, `scripts/run_unit_tests.py`,
  `.github/workflows/ci.yml`: offline routing fixtures and isolated credentials;
  CI now runs frontend tests, checksum-pinned OPA tests, and disposable PostgreSQL
  migration/RLS/audit-concurrency plus Redis ownership checks.
- **Migrations** — `db/migrations/env.py` honors `MIGRATION_DATABASE_URL` or
  `DATABASE_URL`, preserving URL-encoded passwords. Revisions `0006_policy_limits`
  and `0007_approval_intent` compile successfully to PostgreSQL SQL.

### Verification

| Command/check | Actual result |
| --- | --- |
| `poetry.exe run python scripts/run_unit_tests.py -q -o faulthandler_timeout=60` | **697 passed, 2 skipped, 17 deselected**, 5 warnings, 56.30s |
| `pnpm --filter rise-dashboard test` | **22 passed**, 2 test files |
| `/tmp/omnirush/opa test policies/ -v` (OPA 0.63.0) | **19/19 passed** |
| Ruff on the touched approval/webhook/audit, database, gateway/locks, engine and new regression/integration sources | Passed |
| `poetry.exe run mypy apps/api/src/routers/actions.py packages/rise-core/db/runtime.py packages/rise-core/mcp_client/lock.py --follow-imports=skip --ignore-missing-imports` | Passed; targeted check, not a whole-repository type certification |
| `poetry.exe run alembic upgrade head --sql` | Passed; offline SQL generation, not a live migration |
| `pnpm --filter rise-dashboard exec tsc --noEmit --incremental false` | Passed |
| `pnpm lint` | Earlier run passed with existing hook warnings; final 180s rerun timed out |
| `pnpm build` | Compilation succeeded on one run; validation worker stalled and the 600s run timed out |
| Scoped `git diff --check` with `cr-at-eol` | Passed, preserving the working tree's existing Windows line endings |

New coverage: `apps/api/tests/test_phase1_execution_boundaries.py`,
`tests/integration/test_tenant_transactions.py`,
`tests/integration/test_redis_execution_locks.py`. Existing API/RBAC, routing,
approval-anchor, GitHub, Slack and smoke fixtures were reconciled to persisted
targets and fail-closed outcomes.

### Open gates and required inputs

1. **Live PostgreSQL/Redis validation**: Docker Desktop's Linux engine is stopped.
   Restricted-role RLS after transaction boundaries, concurrent audit-chain writes,
   migration upgrade/downgrade, and Redis ownership tests are wired into CI but
   have not been executed locally against live services. Explicit test connection
   variables are `RISE_INTEGRATION_DATABASE_URL`,
   `RISE_INTEGRATION_APP_PASSWORD`, and `RISE_INTEGRATION_REDIS_URL`.
2. **Framework upgrade decision** — **RESOLVED (2026-12-13).** The dashboard now
   runs **Next.js 15.5.29 / React 19.3.0** (`apps/dashboard/package.json`), which
   clears the two critical Next.js RCE advisories (GHSA-p293-qw3h-jr36,
   GHSA-2xp9-vwfh-vxw4; both required >=15.5.24). CI should still record a fresh
   `pnpm audit --prod` result; the upgrade itself has landed.
3. **Build gate** — **RESOLVED (2026-12-13).** `pnpm build` completes with exit 0
   (16 routes prerendered/SSR) on Next.js 15.5.29. The earlier "build worker does
   not finish" observation was specific to a WSL environment no longer in use.

### Subsequent approved phases

2. Durable workers and PostgreSQL checkpoints. — **implemented** (2026-12-13
   reconciliation): `run_worker.py` with fail-closed `PostgresSaver`; kustomize +
   Helm worker Deployment/Service/ServiceMonitor; API `EVENT_CONSUMER_ENABLED=0`.
3. Exact persisted-plan execution and reviewed patch/hash binding. — **implemented**
   (2026-12-13 reconciliation): `commit_remediation_to_github(validated_diff=...)`
   with plan-hash and `{repo}:{target_file}` resource-lock enforcement.
4. Evidence-based live verification and recovery criteria.
5. Persistent integrations and authorized ChatOps.
6. Truthful API/reporting and knowledge workflows.
7. Tool completion and execution isolation.
8. Automated E2E/integration/evaluation release gates.
9. Deployment and operational readiness.
10. Live staging/shadow-mode validation and sign-off.
11. Provider, n8n and reviewed-feedback extensions.

## P1 honesty and tenant-scoping batch (2026-12-11)

Status: complete; full unit suite and frontend gates green.

- **P1.1 — truthful reports.** `apps/api/src/routers/reports.py` no longer
  synthesizes MTTR history. Trend buckets contain only measured resolved
  incidents; overall MTTR and reduction are `null`/omitted when there is no
  evidence; autonomy metrics derive from real `RemediationAction`/`Approval`
  rows. DTOs (`packages/rise-core/schemas/api.py`) expose `has_data` and
  optional percentages; the dashboard renders sign-correct deltas and filters
  empty points.
- **P1.2 — incident-scoped agent steps.** `AgentStepResult` lookups in
  `apps/api/src/routers/incidents.py` and
  `apps/api/src/services/report_generator.py` now join `AgentRun` and filter by
  `tenant_id` + `incident_id`, preventing same-tenant cross-incident leakage.
- **P1.3 — honest Kubernetes tools.** `packages/mcp-servers/mcp-kubernetes`
  performs real rollback (previous ReplicaSet template), scale, event, pod
  status/log queries when a client is available. Without a reachable API,
  deployed environments fail closed (`status: failed/unavailable`, no fabricated
  success); the in-memory fixture remains only for local/test and is marked
  `simulated: true`. `apps/agents/src/nodes/execution.py` aborts any step whose
  tool result reports `failed`/`unavailable` or `success is False`, not just
  GitHub tools. New unit coverage: `tests/test_kubernetes_server_honesty.py`.
- **P1.4 — tenant-scoped GitHub preview.** `apps/api/src/routers/github_preview.py`
  resolves the repository from the incident's/tenant's `Project.repo_url` via
  `parse_repo_url`; removed the hardcoded `Viresh2408/RISE` fallback. The
  dashboard passes `incident_id` and only renders a source link when a real URL
  is returned.
- **P1.5 — honest verification.** `evaluate_rule_based_verification` returns
  `inconclusive` whenever `health_status` is missing instead of emitting a
  passing `health_check_endpoint`; regression test added.
- **P1.6 — project onboarding honesty.** Scan-queue failures surface as
  `initial_scan_error` (logged) instead of being swallowed; `add_member` rejects
  users outside the caller's tenant (404). Tests extended for cross-tenant
  membership and tenant-scoped preview.

### Verification (P1 batch)

| Command/check | Actual result |
| --- | --- |
| `poetry run pytest -q` | **982 passed, 2 skipped, 27 deselected**, 8 warnings, 133s |
| `poetry run ruff check` (changed sources + new test) | Passed |
| `pnpm --filter rise-dashboard test` | **36 passed**, 6 files |
| `pnpm lint` | Passed |
| `pnpm build` | Passed (Next.js 15.5.24) |

### P1.7 — real deployment workflows (2026-12-11)

`deploy-staging.yml` and `deploy-prod.yml` no longer contain placeholder/fake
steps. Both build and push the API image to GHCR (`apps/api/Dockerfile`, context
`.`) and roll out the complete chart in `infra/k8s/helm` with
`helm upgrade --install --wait --atomic`, then assert `kubectl rollout status`.
They fail closed without the Environment secrets `STAGING_KUBE_CONFIG` /
`PROD_KUBE_CONFIG` (`PROD_DATABASE_URL` also required for migrations). Added
`infra/k8s/helm/values-staging.yaml`; prod pre-deploy migrations run against
`PROD_DATABASE_URL`.

Honesty fixes: canary traffic splitting is disabled (`canary.enabled: false` in
both overlays, and the prod Kustomize overlay drops the endpoints-less canary
Ingress) because the chart ships no `track=canary` workload. Rollout safety is
Helm `--atomic`, not a fabricated canary health gate. `infra/README.md` and
`infra/k8s/helm/README.md` status tables were corrected — the base manifests,
overlays, and Helm chart are complete and in use.
