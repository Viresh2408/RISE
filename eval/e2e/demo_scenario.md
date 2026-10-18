# RISE E2E Demo Scenario (WS-6) — the spec's Q6 narrative

One command/story: **onboard the sample app → inject a fault → telemetry
detects it → correlate → RCA → policy decision → grounded PR fix → verify
recovery from live telemetry → report.**

## Modes

- **Live mode** (requires `docker-compose up -d` with the WS-2 telemetry
  stack + a real `GITHUB_TOKEN`): every link below reads real systems.
- **Offline mode** (`poetry run python eval/e2e/run_demo.py`): the same chain
  runs against SQLite + recorded fixtures. The report labels each link
  `LIVE` or `FIXTURE` — a fixture is never presented as a live result.

## Runbook (live)

1. `docker-compose up -d` — sample app + Prometheus + cAdvisor + Alertmanager.
2. Onboard: `POST /api/v1/projects` → `connect-repo` (sample-app repo) →
   `analyze` → `finalize`. Dashboard: `/projects/new`.
3. Inject: `POST http://localhost:8001/fault/arm`, then generate load until
   `HighErrorRate` fires (`for: 30s`).
4. Detect: Alertmanager → `POST /api/v1/webhooks/alertmanager` → incident
   created → published to `stream:events` → consumer starts the agent graph
   (no manual trigger). Detection loop also evaluates `AlertRule`s directly.
5. Correlate: concurrent signals collapse to ONE incident with rationale.
6. RCA → decision: RiskPolicy gates auto-vs-human (critical → approval,
   OPA unreachable → fail closed).
7. Approve: grounded LLM diff committed via the ONE canonical GitHub path
   (`github_service`), plan-hash + resource-lock + persisted `Approval` intact.
8. Verify: re-fetch the PR from GitHub AND re-measure health **after the
   settle window** (scrape_interval 15s + alert `for:` 30s + 5s margin).
   `POST http://localhost:8001/fault/clear` models the fix taking effect.
9. Report: incident timeline + verification result; `scripts/verify_chain.py`
   confirms the audit hash-chain for the demo tenant.

## Honesty spine (never cut)

Grounded diff on the real PR path, live-telemetry verification with the
settle window, safety/approval gates, tenant isolation. What the demo does
NOT claim: static "RCA accuracy ≥ 80%" (orchestration certification and the
RCA pilot stay distinct — see `docs/evaluation-methodology.md`).
