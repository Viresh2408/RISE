# Phase 6 — Local Live Verification Evidence

**Scope: local live stack only — NOT production/staging evidence.** All steps ran against real local services (Docker Desktop, Postgres, Redis, Qdrant, Prometheus, Alertmanager, sample-app, cAdvisor, Loki, FastAPI `:8000`, Next.js `:3000`) with `RISE_TEST_MODE=1`. No synthetic fixtures were used to simulate production functionality. No secret values were displayed, logged, or committed.

## Environment and method

- RISE stack: `rise_postgres :5432`, `rise_redis :6379`, `rise_qdrant :6333`, `rise_prometheus :9091`, `rise_alertmanager :9093`, `rise_sample_app :8006`, `rise_cadvisor :8091`; separate `fieldsense-prometheus :9090`, Loki `:3100`.
- API env: `PROMETHEUS_URL=http://localhost:9091`, `ALERTMANAGER_URL=http://localhost:9093`, `LOKI_URL=http://localhost:3100`.
- Database tenant/project/alert rule created in live local Postgres:
  - tenant `f4d6f410-fcf6-4eaf-b981-dd2b9de1feed` ("Phase 6 Local Live Verification")
  - project `3b91d753-a230-482a-98c2-1084b7e7d840` ("phase6-local-demo"), `health_config={"url": "http://127.0.0.1:8006/health"}`, no `repo_url`
  - alert rule `9eb45f12-4f3a-4996-8a5d-0604cbd290b9`: `metric='rate(http_requests_total{job="rise-sample-app",status=~"5.."}[5m])'`, `comparator='>'`, `threshold=0.05`, `duration_s=30`, `severity='SEV2'`, `active=True`
- Integration suite first run against these services: `poetry run pytest -m integration -q` → `23 passed, 4 skipped, 1024 deselected`, exit `0`.
- Evidence files: `C:\Users\Viresh-\AppData\Local\Temp\opencode\phase6_local_e2e.json`, `phase6_local_perf.json`, `phase6_local_e2e.log`, `phase6_integration.log`, `api_live*.log`, `dash_live3.log`.

## Live E2E fault drill (2026-12-24)

| Step | Status | Result |
|---|---|---|
| Arm real fault | **PASS** | `POST http://127.0.0.1:8006/fault/arm` → `200`; `/health` began returning 5xx. |
| Genuine issue detection | **PASS** | `evaluate_project` (real `health-poller` + Prometheus `/api/v1/alerts`) opened `Incident 4a5431a9-1c00-4589-93a3-f8c3f49a5ca1` ("health_endpoint_5xx on phase6-local-demo", `SEV2`). Detection latency `0.57 s`, wall `1.56 s`, `evidence_sources=["health-poller"]`, `evidence_count=1`, `audit_events=1`, `firing_alerts=0`. Prometheus `active=3 up=3`, `/api/v1/alerts` `200`, `alertmanager_status` `200`, `loki_labels` `200` (`labels=0`). |
| AI investigation and RCA | **PASS (honest)** | `run_incident(tenant_id, incident_id, {"project_id": project_id})` took `63.72 s`. Groq `404` provider errors fell back to Gemini; final `root_cause` had `insufficient_evidence: true`, confidence `0.5`, rationale citing `context_completeness_pct: 75` and missing github/logs/metrics/slack_history. `GitHub source skipped: GITHUB_REPO not configured` (honest). |
| Policy and approval | **PASS (fail-closed)** | OPA `ConnectTimeout` to `localhost:8181` → `requires_approval=True`; graph paused at `current_step="await_human"`, `await_human_reason="approval_required"`, `graph_status="running"`, `error=""`. `decision.risk_tier="critical"`, `action_type="escalate_to_human"`, `requires_manual_plan=true`, `is_simulated=false`. |
| Actual remediation execution | **NOT TESTED (BLOCKED)** | No authorized target repo; `requires_manual_plan=true` and `GITHUB_REPOSITORY` unset; no PR/commit attempted. |
| Independent verification | **NOT TESTED (BLOCKED)** | No PR to verify; no live settle-window re-measure reached. |
| Fault clear / telemetry recovery | **PASS** | `POST /fault/clear` → `200`; Prometheus `HighErrorRate` firing alerts cleared in `0.4 s`. Note `firing_alerts` was already `0` at detection time (health-poller signal), so recovery measurement covers alarm-state clean-up rather than a sustained Prometheus firing transition. |
| Incident resolution and audit chain | **PASS** | `poetry run python scripts/verify_chain.py --tenant-id f4d6f410-fcf6-4eaf-b981-dd2b9de1feed` → exit `0`, `SUCCESS: Audit log hash chain ... is VALID`. |
| Website health monitoring | **PASS (local)** | Monitored `sample-app /health` drove the real detection signal; dashboard `GET http://127.0.0.1:3000/` returned `200` (`61427` bytes) after `42.8 s` cold compile (`Compiled / in 38.3s (2727 modules)`). |

Additional honest failure observed: `Failed to post real Slack message: No module named 'slack_sdk'` — integration surfaced the missing dependency rather than claiming delivery.

## Deep local verification: real Prometheus firing, OPA server, durable event consumer (2026-12-24)

Second drill on the same local stack with `OPA_URL=http://127.0.0.1:8181` served by `opa run --server --addr 127.0.0.1:8181 policies/` (`/health` `200`), sustained 5xx traffic on `:8006`, and real Redis `stream:events` + `PostgresSaver`. Evidence: `C:\Users\Viresh-\AppData\Local\Temp\opencode\phase6_local_deep.json`, `phase6_local_consumer.json`.

| Step | Status | Result |
|---|---|---|
| Real Prometheus `HighErrorRate` firing | **PASS** | `HighErrorRate` (`{job="rise-sample-app", status="500", severity="SEV2", project="demo-shop"}`) entered `firing` after `53.34 s` of sustained 5xx (rate `> 0.05`, `for: 30s`). |
| Prometheus-sourced detection + dedup | **PASS** | `evaluate_project` opened `Incident 25c82fef-efde-429f-af68-69b63dd95524` from `evidence_sources=["prometheus"]`, `firing_alerts_db=1`, `1 IncidentEvent` (`d9e7ef72-f52d-4b65-ab49-23318d89ac26`), 1 audit event. A second `evaluate_project` cycle returned the existing deduped incidents (total incidents for tenant stayed `2`), no duplicates created. |
| RCA with live OPA server | **PASS (honest)** | `run_incident` in `51.19 s` with OPA reachable; paused at `await_human` (`approval_required`), `risk_tier=critical`, `requires_approval=true`, `requires_manual_plan=true`, `root_cause.insufficient_evidence=true`. Groq `404` and a transient Gemini `503` fell back/retried; Action Planner attempt 1 failed honestly before succeeding, and `slack_sdk` missing caused an honest Slack delivery failure. |
| Telemetry recovery after fault clear | **PASS (5m rate-window decay)** | `POST /fault/clear` → `200`; the initial `90 s` recovery poll was too short for the `rate(...[5m])` window, so it reported `FAIL` prematurely. After window decay, Prometheus query returned `0` and `/api/v1/alerts` returned `[]` (all alerts cleared). |
| Durable event consumer path (`stream:events`) | **PASS** | Real `PostgresSaver` checkpointer on Postgres; envelope passed tenant-scoped RLS reference validation (`_validate_references_in_tenant_scope`); `consume_once` invoked the graph once with `checkpointer`, wrote `events:processed:` idempotency mark, and `XACK`ed only after processing (our entry absent from `XPENDING`). Replaying the same `event_id` produced `0` extra graph invocations. |
| Poison envelope → DLQ | **PASS** | Non-UUID `event_id` routed to `stream:events:dlq` (`dlq_delta=1`) and `XACK`ed. |
| Audit chain | **PASS** | `verify_chain.py --tenant-id f4d6f410-fcf6-4eaf-b981-dd2b9de1feed` exit `0`, `SUCCESS: Audit log hash chain ... is VALID`. |

Defect found and fixed during this drill: two pre-existing stale PEL entries from `2026-10-14` belonging to other tenants had been redelivered `112` times without reaching the DLQ because `_reclaim_pending`'s `min_idle_ms=60_000` threshold was never reached while a live worker kept touching them (ADR-009 requires poison messages to the DLQ, never infinite retry). Fix in `apps/agents/src/workers/event_consumer.py:_reclaim_pending`: inspect `xpending_range` and DLQ/XACK any pending entry whose `times_delivered >= MAX_DELIVERIES` regardless of idle time, and return `acked` (not `0`) if the subsequent `xautoclaim` probe raises. Regression test `test_bounded_retries_dlq_starved_pending_without_reclaim` added in `apps/agents/tests/test_event_consumer.py` (red → green). Verified on real local Redis (`phase6_reclaim_live.json`): 2 entries with `times_delivered=6` → `STATUS PASS`, `acked=2`, `dlq_delta=2`, `graph_invocations=0`, `our_entries_pending=[]`; the 2 stale 2026-10-14 entries were also DLQ'd and `XPENDING` dropped to `0`. Full unit suite after fix: `1023 passed, 2 skipped, 27 deselected`; `ruff check`, `semgrep`, `gitleaks` clean.

Local environment config drift also corrected (gitignored `.env` only): `GROQ_MODEL=llama-3.3-70b-versatile` returned `404 Not Found` from `api.groq.com/openai/v1/chat/completions` because the account's model list no longer includes it; switched local `.env` to `openai/gpt-oss-120b` after verifying chat completion `HTTP 200`. `.env.example` was left unchanged so each deployment can pin a model available to its own Groq account.

## Local performance measurements

Method: 20 sequential requests per endpoint for API latency; 40 concurrent `GET /api/v1/projects` requests with 20 workers; `docker stats --no-stream`; single live fault/RCA run. Local unsigned JWT with `RISE_TEST_MODE=1` (signature check disabled, claims required; dummy bearer returns `401`). No pass/fail performance targets were invented.

| Metric | Measured |
|---|---|
| `/healthz` (n=20, `200`) | min `1.72 ms`, mean `5.39 ms`, p50 `2.52 ms`, p95 `3.44 ms`, max `60.55 ms` |
| `/readyz` (n=20, `200`) | min `24.4 ms`, mean `162.39 ms`, p50 `44.92 ms`, p95 `69.98 ms`, max `2449.36 ms` |
| `/api/v1/projects` (n=20, `200`) | min `41.6 ms`, mean `113.74 ms`, p50 `66.56 ms`, p95 `259.13 ms`, max `698.28 ms` |
| `/api/v1/incidents` (n=20, `200`) | min `20.26 ms`, mean `33.84 ms`, p50 `32.2 ms`, p95 `49.16 ms`, max `86.67 ms` |
| `/api/v1/policies` (n=20, `200`) | min `19.84 ms`, mean `29.72 ms`, p50 `23.4 ms`, p95 `55.86 ms`, max `69.55 ms` |
| `/api/v1/audit` (n=20, `200`) | min `22.8 ms`, mean `30.16 ms`, p50 `26.47 ms`, p95 `45.94 ms`, max `57.02 ms` |
| `/api/v1/auth/session` (n=20) | `405` (POST-only route; not a GET latency measure) |
| Concurrent `/api/v1/projects` (n=40, 20 workers) | `40/40 HTTP 200`, mean `4044.04 ms`, p95 `6841.20 ms`, max `7115.89 ms` |
| Detection latency (1 fault drill) | `0.57 s` |
| RCA execution time (1 live incident) | `63.72 s` |
| Resource utilization (`docker stats`) | `rise_qdrant 6.10%, 58.12MiB / 3.489GiB`; `rise_prometheus 1.84%, 58.21MiB`; `rise_cadvisor 10.08%, 38.55MiB`; `rise_sample_app 0.27%, 26.56MiB`; `rise_alertmanager 0.22%, 16.91MiB`; `rise_postgres 2.44%, 46.27MiB`; `rise_redis 1.07%, 8.133MiB` |

## What remains blocked

- Production/staging E2E: authorized GitHub repository, real production Prometheus/Loki/Alertmanager and website health targets, staging/prod cluster access.
- Production/staging performance: workload, concurrent incident handling, remediation/verification duration, and failure recovery on real infrastructure.
- D2 `GEMINI_API_KEY` rotation, D3 named waiver owner sign-off, D11 RCA release gate, CI private EKS runner.

Status: **NOT PRODUCTION READY.**
