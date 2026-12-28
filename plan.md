# RISE — Remediation Plan
Source: ground-truth audit (verified against code + tests, 559/16/1/13 pytest run).
Work phases in order. Each item lists exact file(s) — do not explore broadly, go directly
to the cited location. Report back with a diff summary + test output per phase, not prose.

---

## PHASE 0 — SECURITY (block everything else until done)

### 0.1 Remove auth backdoor
File: `apps/api/src/deps/auth.py`
- Delete the `demo-token-hardcoded` / `demo-` prefix admin bypass entirely. No env-gate,
  no flag — remove the code path completely, same treatment as the earlier
  `RISE_TEST_MODE` fix.
- Grep repo-wide for `demo-token-hardcoded` and `demo-` token references, remove all.
- If a demo/dev login is genuinely needed, replace with a seeded real user row + real
  Supabase auth flow, documented in README setup steps — not a magic string.

### 0.2 Fix CORS
File: `apps/api/src/main.py`
- Replace `allow_origins=["*"]` with an explicit origin list from env
  (`CORS_ALLOWED_ORIGINS`, comma-separated), defaulting to `http://localhost:3000` for
  local dev.

### 0.3 Fail closed on missing JWT secret
File: `apps/api/src/deps/auth.py`
- If `SUPABASE_JWT_SECRET` is unset, refuse to start the app in any environment (raise at
  import/startup, same pattern as the existing `_validate_github_configuration` guard) —
  never "warn only and fall through."

### 0.4 Remove frontend fabrication
File: `apps/dashboard/lib/api-client.ts` (or wherever `approveAction` lives)
- Delete the hardcoded `commit_sha: '101a1992ff'` fake-success fallback. On backend
  failure, surface a real error state to the UI — never fabricate a success response.
File: dashboard incident list/demo data source (locate the 9+ hardcoded incidents)
- Delete hardcoded incident fixtures. If backend is unreachable, show a real "cannot
  connect to API" empty/error state, not fake data.

### 0.5 Test: prove 0.1–0.4
- Add/run a test confirming a request with `Authorization: Bearer demo-token-hardcoded`
  (or any `demo-` prefixed token) is rejected as any other invalid token would be.
- Add/run a test confirming app startup raises if `SUPABASE_JWT_SECRET` is unset.
- Add/run a frontend test confirming a simulated backend-down state renders an error UI,
  not fabricated data.

**Phase 0 gate: do not proceed to Phase 1 until 0.1–0.5 pass.**

---

## PHASE 1 — Cheap, high-value test fixes (unlocks real coverage)

### 1.1 Fix pytest-asyncio marker mismatch
File: `tests/test_safety_invariants_regression.py`
- Repo standard is `@pytest.mark.anyio` (per audit) — either change this file's markers
  from `@pytest.mark.asyncio` to `@pytest.mark.anyio`, OR add `pytest-asyncio` as a
  dependency and configure `asyncio_mode` — pick whichever matches the rest of the repo's
  existing convention. Re-run: all 11 previously-silent safety invariant tests must
  actually execute and pass (GitHub-error-never-fabricates-success, local-files-never-
  modified-as-fallback, nonexistent-PR-fails-verification).

### 1.2 Reconcile 4 tests to the new fail-closed contract
These are **not bugs to revert** — the hardening is correct; the old tests are stale.
- `tests/test_mock_smoke.py:215` and `apps/api/tests/test_api_endpoints.py:146`: update
  expected value from `'approved'` to `'requires_human'` (no GitHub token in test env →
  correct refusal, not a regression).
- `tests/test_security_actions.py:187`: update expected value from `'executed'` to
  `'verified_success'`.
- `apps/agents/tests/test_execution_agent_mcp.py:300`: update test to expect the MCP
  GitHub server's rejection message when mock transport is disabled in staging/prod, or
  explicitly mark this test as local/dev-only if it depends on the mock path.

### 1.3 Fix doc/test drift
File: `docs/launch-checklist-signoff.md` and `tests/test_prod_shadow_mode.py:164`
- The doc honestly shows 9/12 checked (3 flipped to "superseded"). Update the test's
  assertion from `>= 12` to match reality, or restore doc parity if 3 items were wrongly
  marked superseded — confirm which is correct before changing either.

**Phase 1 gate:** run full suite, report new pass/fail/skip counts. Expect ~570 passing.

---

## PHASE 2 — Close the gateway enforcement gap

### 2.1 Reconcile "OPA" naming
File: `packages/rise-core/mcp_client/gateway.py` (function `evaluate_opa_allowlist`)
- This is a hardcoded Python allow-list, not OPA. Either (a) rename it to stop implying
  OPA (`evaluate_python_allowlist` or similar) and document clearly that only the Risk
  Engine makes a real OPA HTTP call, or (b) wire this function to actually call the stored
  `opa_client` against the real `tool_allowlist.rego` policy. Given the risk engine
  already does real OPA evaluation upstream of this point, (a) — honest renaming — is the
  lower-effort, acceptable fix; note the decision in `docs/architecture-decisions.md`.

### 2.2 Move (or duplicate) resource lock + plan-hash check into the gateway
Files: `packages/rise-core/mcp_client/gateway.py`, `apps/agents/src/nodes/execution.py`
- Currently the Redis lock and plan-hash verification happen only in the execution node,
  not at the actual tool-dispatch point (the gateway). Confirm whether every tool call
  genuinely routes through the execution node first (if so, this may be an acceptable
  single-choke-point design — document it as such) or whether any other code path can
  reach the gateway directly, bypassing those checks (if so, this is a real gap — move the
  lock acquisition and hash check into the gateway itself so it's enforced regardless of
  caller).

### 2.3 Fix silent audit-write failure
File: `packages/rise-core/mcp_client/gateway.py` (best-effort audit write)
- Currently throws "badly formed hexadecimal UUID string" on non-UUID incident IDs and
  silently swallows the error — audit logging quietly fails. Fix: validate/coerce the
  incident ID before the audit write, and if it still fails, raise/log loudly — audit
  writes must never fail silently given the immutability guarantee they exist to provide.

---

## PHASE 3 — Finish the hardcoded/facade API routers

Audit found these are hardcoded DTOs, not real DB-backed logic:
`decision.py`, `reject.py`/`modify.py` (or wherever these live in `actions.py`),
`GET /actions`, `agent_runs.py`, `knowledge.py`, `policies.py`, `verification.py`,
`root_cause_impact.py`.

### 3.1 Audit each router against its actual approved spec
Cross-reference each against `api-specification.md` (if present) — each should query real
DB rows (Incident, RootCause, ImpactAssessment, RemediationAction, RiskPolicy,
KnowledgeEntry tables), not return a fixed/templated response regardless of input.

### 3.2 Fix in priority order (highest-traffic / most load-bearing first)
1. `GET /actions`, `decision.py` — these back the incident detail page's core approval UI
2. `agent_runs.py` — backs the timeline view
3. `verification.py`, `root_cause_impact.py` — backs RCA/impact display
4. `knowledge.py`, `policies.py` — lower traffic, fix last

### 3.3 Fix known latent bug
File: `report_generator.py` vs wherever `incidents.py` calls it
- `compute_risk_score` is called with two different signatures → `TypeError` on the
  `risk_score <= 0` path. Standardize the signature, add a regression test for the zero/
  negative risk score case specifically.

---

## PHASE 4 — Reconcile GitHub integration paths

### 4.1 Clarify which GitHub path is real
The audit found `github_service.py` performs real GitHub writes (confirmed by prior real
PRs on the live repo), while `packages/mcp-servers/mcp-github` is a mock facade
(`is_test_fixture: True`, now blocked in staging/prod).
- Determine: does the actual remediation flow (Execution Agent → PR creation) call
  `github_service.py` directly, or does it go through the MCP gateway → mcp-github facade?
- If the real path bypasses MCP entirely: document this explicitly (the MCP-github "tool
  server" concept is currently unused for real execution) and either (a) wire it to
  actually call `github_service.py` so the MCP abstraction is real, or (b) remove/mark the
  facade as deprecated and simplify — don't leave two parallel, inconsistent GitHub
  integration paths undocumented.

---

## PHASE 5 — RCA accuracy: build the real benchmark

(See prior conversation — the existing 100% figure is orchestration-plumbing validation
only; `rca_judge.py` referenced in `docs/evaluation-methodology.md` doesn't exist.)

### 5.1 Build `eval/rca_judge.py`
- Run the REAL Root Cause Agent (real LLM call, real fetched context) against 10 golden
  scenarios (not the mock-populated state).
- Score `cause_summary` against `ground_truth_root_cause` requiring the correct technical
  mechanism, not substring/keyword overlap (see prior conversation for the scoring
  critique).
- Report this as a separate, clearly-labeled number: "Live RCA benchmark (pilot, n=10):
  X% — NOT RELEASE ELIGIBLE, target n≥50" per the existing doc's own stated bar.

### 5.2 Update all references
Any doc/README claiming "100% RCA accuracy" must be updated to distinguish orchestration-
certification (mock-based, 20/20) from the real RCA benchmark (live, pilot-scale, separate
number) per the split already agreed in this project's history.

---

## PHASE 6 — Lower priority, explicitly scope in or out

Confirm with project owner before spending tokens on these — likely acceptable to
document as "intentionally out of scope for this project's current stage" rather than fix:

- MCP AWS (no boto3), MCP Slack (bot_token unused, no real sends), Slack/SMS log-only
  senders — real integrations, meaningful effort, low portfolio value unless demoing
  live notifications specifically.
- MCP observability / MCP knowledge — currently crash with `ValueError` if called (tools
  allow-listed but undispatched). Minimum fix: catch and return a clear "not implemented"
  error instead of an unhandled crash — do this regardless of whether full implementation
  happens.
- K8s overlays (missing `base/`), Helm (values-only, no chart), n8n workflow READMEs,
  Terraform staging/prod gaps — these were never going to be deployed for real; either
  finish them or explicitly label the `infra/` directory's incomplete parts as reference
  scaffolding, not working IaC.
- CI stub workflows (`ci.yml`, `deploy-staging.yml`, `security-scan.yml` are checkout-only)
  — at minimum wire `ci.yml` to actually run `pytest` and `pnpm build` on every PR, so the
  559 passing tests actually gate something.
- `tests/e2e/` empty, `policies/tests/policy_test.rego` is 2 empty lines — low priority
  unless demoing E2E/policy-test coverage specifically.

---

## Housekeeping
- Delete the transient `_test_run.log` at repo root (confirmed safe, read-only audit made
  no code changes).
- After Phase 0–2 complete, re-run the full suite once and update
  `docs/launch-checklist-signoff.md` to reflect genuinely new state — don't let it drift
  stale again.

## Reporting format for every phase
For each phase, report: (1) exact diff or new/changed file list, (2) exact test command
run + full pass/fail output, (3) anything found during the work that contradicts this
plan's assumptions — don't silently work around a contradiction, flag it.

---

## ADDENDUM — 2026-09-27 reconciliation + security fixes applied

Re-verified this plan's security items against current code before acting.
**Contradiction flagged (per the reporting rule above):** most of Phase 0 is already
implemented in the tree — do not redo it:

- **0.1 auth backdoor** — no `demo-token-hardcoded` / `demo-` bypass exists in
  [auth.py](apps/api/src/deps/auth.py). `_verify_token` (auth.py:215) fails closed;
  a regression test already guards it ([test_auth_rbac.py:354](apps/api/tests/test_auth_rbac.py#L354)). DONE.
- **0.2 CORS** — [main.py:304-315](apps/api/src/main.py#L304-L315) reads
  `CORS_ALLOWED_ORIGINS` (default `http://localhost:3000`); no `["*"]`. DONE.
- **0.3 fail-closed JWT** — `_validate_auth_configuration` runs at import
  ([main.py:251](apps/api/src/main.py#L251)); `_verify_token` rejects when no secret. DONE.
- **0.4 api-client fabrication** — `commit_sha:'101a1992ff'` is gone; dashboard tests
  assert the outage path throws ([dashboard.test.tsx:108-134](apps/dashboard/tests/dashboard.test.tsx#L108-L134)). DONE.

### Newly-confirmed-open gaps FIXED this session (verified against code, tests green)

1. **Cross-tenant incident read (IDOR).** [incidents.py:391](apps/api/src/routers/incidents.py#L391)
   `get_incident` filtered on `Incident.id` only — a user in tenant A could read any
   incident by id. Added `Incident.tenant_id == tenant_id` to the WHERE (every sibling
   endpoint already scoped by tenant; this one was the outlier). New regression:
   `TestCrossTenantIncidentIsolation` in [test_auth_rbac.py](apps/api/tests/test_auth_rbac.py).
2. **Slack button → un-anchored autonomous action.** [webhooks.py:534](apps/api/src/routers/webhooks.py#L534)
   The interactive `approve` handler fabricated a hardcoded `restart_pod` plan
   (auth-service-7890/staging) and fire-and-forgot `run_execution_agent()` with no
   `approved_plan_hash`, no `require_approved_hash`, no db_session, swallowing every
   exception. Removed the fabricated execution; the button now only records the durable
   decision. Real execution flows through the anchored API approve path (ADR-005), which
   binds the persisted `Approval` hash before any tool runs.
3. **Frontend privilege fabrication.** [auth-context.tsx:49](apps/dashboard/lib/auth-context.tsx#L49)
   On backend session-exchange failure, `fetchBackendSession` invented
   `roles:['approver','engineer','viewer']` + a user_id + tenant. Now fails closed
   (clears session, propagates error) so the UI shows an outage state, not fake privileges.

### Still open (security) — next

- **Execution hash anchor is opt-in.** [execution.py:84](apps/agents/src/nodes/execution.py#L84)
  enforces only when `require_approved_hash` is set. The external un-anchored trigger
  (Slack) is now closed, but the LangGraph `node_execute` path still runs un-anchored
  ([graph.py](apps/agents/src/orchestrator/graph.py)). Decide: make the anchor mandatory
  in staging/prod (fail-closed by environment) vs. keep opt-in — needs the integration
  suite run to confirm no legitimate path breaks. Tracked as the next security task.

---

## ADDENDUM 2 — 2026-12-19: production-readiness Phases 1–4, Fix 1 + Fix 2

New objective (supersedes remaining Phase 6 scope): make RISE genuinely functional
against real GitHub repos, real scans, real health monitoring, and the real
FastAPI/DB — no fabricated data. Phase 1 audit (3 parallel read-only passes) done;
fixes applied one at a time, red→green, full suite after each.

### Fix 1 — health endpoint unreachable was swallowed (Phase 1 items 3–4)

Root cause: [monitor_loop.py:203](apps/api/src/services/detection/monitor_loop.py)
caught every health-poll exception as `logger.warning` only. A configured website
that is **down** (connect refused / timeout / DNS / TLS) produced no Signal, no
incident, no evidence — while a ≥500 response correctly opened one. The monitored
target's unreachability is the failure signal itself (unlike Prometheus, RISE's own
telemetry source, whose outage is correctly an honest skip).

Fix: exception now also appends a `health_endpoint_unreachable` SEV2 Signal
(URL + exception type/message as `detail`), flowing through the existing
correlate → dedup-by-title → Incident/IncidentEvent → fail-loud audit → Redis
publish path. New tests in [test_monitor_loop.py](apps/api/tests/test_monitor_loop.py):
5xx, ConnectError, ReadTimeout, dedup-on-repeat, 200-no-incident (3 failed pre-fix).

### Fix 2 — security page read a table nothing writes (Phase 1 items 2+5)

Root cause: scans persist findings to `RepoFinding`
([repo_scan_runner.py:324](apps/api/src/services/repo_scan_runner.py)), but
`GET /projects/{id}/security-findings` and the insights payload read
`SecurityFinding` — a table with **no production writer** (tests only). The
dashboard therefore always showed "No security findings" (false-clean) while
CVEs sat in RepoFinding/incidents.

Fix: both readers now query `RepoFinding` (status != resolved). DTO maps
`package`/`cve` from scanner evidence (`pkg`/`vuln_id` as osv/trivy adapters
emit), `runtime_impact` stays null unless recorded, plus title/file/line/
category/status/incident_id. Dashboard security page headlines the real title,
shows file:line, pending-verification note, and SEV1–SEV4 styles. Tests updated
to seed RepoFinding ([test_project_breadth.py](apps/api/tests/test_project_breadth.py),
[test_phase3_features.py](apps/api/tests/test_phase3_features.py) stale-narrative case).

Verification: `poetry run pytest -q` → **1000 passed, 2 skipped**;
`pnpm --filter rise-dashboard test` → 36 passed; `pnpm lint` → clean; ruff clean.

### Fix 3 — external scanners shipped + visible (Phase 1 item 2, deployed image)

Root cause: `apps/api/Dockerfile` installed no gitleaks/semgrep/trivy/osv-scanner,
and in `auto` mode missing binaries record `unavailable` yet the scan still
finishes `completed` — builtin-regex-only results read as a full clean scan.
Compounding Linux bug: `collect.py` resolves `"gitleaks.exe"` etc., which never
matches a bare Linux binary name even when installed.

Fix:
- `runner.resolve_binary` also tries the bare name (PATH, then known dir).
  Unit test with a PATH stub that only resolves the bare name.
- Dockerfile: pinned gitleaks 8.30.1 / trivy 0.76.0 / osv-scanner 2.7.0
  (versions match `security-scan.yml`) downloaded per-arch and verified
  against each publisher's checksum file; unsupported arches fail the build.
  Semgrep 1.181.0 installed into a **dedicated venv** — installing it into the
  app venv was tried first and observed (build log) downgrading RISE's
  uvicorn 0.28.1→0.58.0 / starlette via pip resolver conflicts.
- Dashboard scan history + last-scan banner now list scanners that did not
  complete (`unavailable/error/timeout`) from `stats.scanner_status`.

Verified by real `docker build` + in-container runs: all four
`--version`s print; app venv uvicorn stays 0.28.1; `collect_external_findings`
in-container → gitleaks/semgrep/osv `ok` (not unavailable), OSV returned 20
real CVEs for `urllib3==2.0.0`. Trivy binary verified present/versioned;
its first-run DB download at scan time remains a runtime network dependency
(failure surfaces as scanner `error` → scan `incomplete`, never silent-clean).

### Phase 1 — still open (ranked, from audit; fix in this order)

1. ~~External scanners absent from API Docker image~~ — DONE (Fix 3 above).
2. ~~Secret-scan subprocesses run synchronously on the API event loop~~ — DONE:
   `execute_scan` now runs builtin + external passes via `asyncio.to_thread`
   (regression test asserts both run off the event-loop thread).
3. ~~Remediation writes target env repo, not the connected project repo~~ — DONE:
   `commit_remediation_to_github` takes `repo_owner/repo_name/base_branch`
   (explicit > env fallback); `approve_action` resolves them from the incident
   project's connected repo + default branch and uses them for the resource
   lock key too. Plan-hash contents unchanged (repo is server-side routing).
4. GitHub App credentials mint nothing — private repos need the single server PAT.
5. Failed repo-connect leaves an orphan project with no retry UI.
6. ~~GitHub push webhook queues scans before signature verification~~ — DONE
   (taken before #3: smaller, security-critical). `github_webhook` now verifies
   the HMAC before the repo-monitor fan-out; regression test asserts a forged
   push (401) never reaches `handle_push_event`.
7. Health URL: only ≥500 signals (4xx/404 silent); PATCH/PUT health_config skips
   `_validate_website_url` (SSRF surface); website-only projects can't reach
   `monitoring` status so their URL is never probed.
8. Dashboard: real Supabase logins hard-rejected without a tenant claim
   (`deps/auth.py`); Docker build bakes `NEXT_PUBLIC_*`/localhost rewrite with
   no build args; `useProject` masks scan/findings errors as empty.
9. ~~Partial/truncated scans report `completed`; rate-limit branch unreachable~~
   — DONE: rate-limit classified before access-denied (429 / 403+evidence);
   blob HTTP failures counted separately from benign skips; tree truncation,
   caps hit, or blob failures now finish the scan `incomplete`.

### Flagged, not touched

Working tree arrived dirty from a prior session: `PROJECT_GUIDE.md` truncated to
0 bytes (786 lines deleted, uncommitted), mojibake (BOM + `ΓÇö`) in
`apps/agents/src/nodes/signature_verifier.py`, plus small edits in
`envelope.py`, `incidents.py`, `run_worker.py`, `report_generator.py`,
ingestion `signature_verifier.py`. Left as-is pending owner review — restore
`PROJECT_GUIDE.md` from HEAD if the truncation was accidental.

---

## ADDENDUM 3 — 2026-12-19: Phases 1–4 completion & verification

### Phase 1 — remaining items closed
- **Fix 6 completed end-to-end**: `approve_action` now passes `repo_owner`/`repo_name`
  into `verify_state`, `run_verification_agent` forwards them (when set), and
  `verify_github_pr_live` parses `owner`/`repo` from full GitHub PR URLs before
  falling back to env vars. Unparseable `project.repo_url` fails closed (`409
  INVALID_PROJECT_REPO_URL`) instead of silently targeting `GITHUB_OWNER/GITHUB_REPO`.
- **Health URL & SSRF (item 7)**: `_validate_website_url` now rejects embedded
  credentials and loopback/private/link-local/metadata/internal hosts; applied on
  `POST /projects`, `PATCH /projects/{id}`, and `PUT /projects/{id}/health-config`.
  `POST /projects/{id}/finalize` now allows website-only projects (`health_config.url`)
  to enter `monitoring`. `monitor_loop.py` now emits `health_endpoint_4xx` (SEV3)
  in addition to `health_endpoint_5xx` and `health_endpoint_unreachable` (SEV2).
- **Dashboard retry & error visibility (items 5 & 8)**: `projects/new/page.tsx`
  reuses `createdProjectId` on retry instead of spawning orphan projects;
  `useProject` exposes `partialError` (surfaced on `projects/[id]/page.tsx`) instead
  of silently swallowing scan/findings/monitoring fetch failures; `apps/dashboard/Dockerfile`
  accepts `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_SUPABASE_URL`, and
  `NEXT_PUBLIC_SUPABASE_ANON_KEY` build args.
- **Honest GitHub credential status (item 4)**: `integrations.py` and `main.py`
  startup validation now require `GITHUB_TOKEN` (not `GITHUB_APP_ID` alone) until
  GitHub App installation-token minting is implemented.

### Phase 2 — incident lifecycle defects fixed
- `apps/agents/src/orchestrator/graph.py`:
  - Declared `project_id`, `repo_owner`, `repo_name`, `base_branch`, `file_contents`,
    `required_files`, `is_simulated`, and `remediation_action_id` on `AgentState` so
    LangGraph no longer strips them between nodes.
  - `run_incident` resolves `repo_owner`/`repo_name`/`base_branch` from the incident
    project's connected repo in tenant scope.
  - `node_close` persists `Incident.status = "resolved"` and `resolved_at` in DB.
  - `node_rollback` sets `is_rollback=True` and handles an active event loop.
- `apps/agents/src/nodes/context_builder.py` & `decision_plan.py`:
  - Forward the incident project's connected `owner/repo` and `base_branch` to
    `fetch_github_deploys` and `fetch_files_for_action_plan`.
- Orchestration certification (`python eval/run_eval.py --mode orchestration`):
  **30/30 passed** (Golden 20/20, Adversarial 10/10, 0 false auto-approvals).

### Phase 3 — live infrastructure & evaluation
- Alembic: single head `0013_project_insights (head)` == current live PostgreSQL DB.
- Live integration suite (`pytest -m integration` against `rise_postgres`, `rise_redis`,
  `rise_qdrant`, live gitleaks/semgrep/trivy/osv-scanner): **27/27 passed**
  (23/23 default + 4/4 with `RISE_INTEGRATION_DATABASE_URL` & `RISE_INTEGRATION_REDIS_URL`).
  Includes restricted-role `rise_app` RLS isolation, concurrent hash-chained audit writes,
  single-owner Redis locks, migration 0008/0009 round-trip, and `PostgresSaver` checkpoint resume.
- Live RCA benchmark (`gemini-2.5-flash`): **7 passed, 1 failed, 12 rate-limited (HTTP 429)**
  (87.5% pass rate on scored scenarios, 0.0% hallucination rate, 0.99 mean grounding;
  overall pilot 7/20 = 35.0%, artifact `eval/artifacts/89df4fa4/rca-benchmark-report.md`).
- Stale LLM gateway defaults updated: `_DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"`
  (was `llama-3.3-70b-versatile`, now HTTP 404 on Groq) and
  `_DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"` (was `gemini-2.0-flash`).
- Deploy workflow & Helm contract tests (`tests/test_deploy_workflows.py`,
  `tests/test_migration_single_head.py`): **8/8 passed**.

### Phase 4 — production hardening
- **Critical secret-leak fix**: `GeminiAdapter` (`packages/rise-core/llm_gateway/providers.py`)
  previously sent `api_key` in `?key=` query params, leaking `GEMINI_API_KEY` in plaintext
  into `httpx` INFO logs and proxy access logs. Switched to `x-goog-api-key` request header.
  **Action required**: rotate `GEMINI_API_KEY` in `.env` / secret store.
- Verified: `RISE_TEST_MODE` startup guard, JWT secret/JWKS startup guard, explicit CORS
  allow-list, OPA fail-closed behavior (`risk_engine.py`), SSRF guards on `health_config.url`,
  fail-closed invalid `project.repo_url` on remediation approve, and zero demo/mock fallbacks
  in API routers.
- Note: `helm` and `opa` CLIs are not installed locally in this Windows environment;
  Helm templates and workflows were verified via `tests/test_deploy_workflows.py`.
