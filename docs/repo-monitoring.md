# Repository Onboarding, Scanning & Continuous Monitoring

User flow: **Add Repository → Validate Access → Register → Initial Scan →
Detect Issues → Create Incidents → Continuous Monitoring → Investigate →
Resolve and Verify**.

## Prerequisites

| Requirement | Notes |
|---|---|
| `GITHUB_TOKEN` | Server-side token used for ALL GitHub reads (tree, blobs, HEAD SHA). Never sent from the browser, never stored in the DB. Without it, public-repo reads use unauthenticated rate limits and private repos report `ACCESS_DENIED`. Needs `repo` scope for private repos. |
| `GITHUB_WEBHOOK_SECRET` | Verifies `X-Hub-Signature-256` on `POST /api/v1/webhooks/github`. Push events for registered repos fan out to the scan pipeline idempotently. |
| `DATABASE_URL` | Postgres for prod. Local dev falls back to SQLite (`rise_dev.db`); new tables/columns self-create on boot. |
| Migrations | `poetry run alembic upgrade head` (head = `0010_repo_scanning`). New tables: `repo_scans`, `repo_findings`; new `projects` monitoring columns. |

Optional tuning env vars: `REPO_MONITOR_INTERVAL_SECONDS` (default 300, polling
fallback), `REPO_MONITOR_CONCURRENCY` (default 4), `REPO_SCAN_MAX_FILES` (300),
`REPO_SCAN_MAX_FILE_BYTES` (200k), `REPO_SCAN_MAX_TOTAL_BYTES` (8MB),
`REPO_SCAN_TIMEOUT_S` (20).

## API (all under `/api/v1/projects`, JWT + tenant-scoped)

- `POST /projects` — accepts optional `repo_url` (validated, canonicalized,
  duplicate-checked per tenant).
- `POST /projects/{id}/validate-access` — dry-run URL/provider/permission
  check, persists nothing.
- `POST /projects/{id}/connect-repo` — validates live, stores canonical URL,
  queues the **initial scan** automatically (idempotent vs in-flight scans).
- `GET /projects/{id}/scans`, `GET /projects/{id}/scans/{scan_id}` — history.
- `POST /projects/{id}/rescan` — manual scan (409 when paused).
- `POST /projects/{id}/pause` / `/resume`, `POST /projects/{id}/disconnect`
  (disconnect keeps history for audit).
- `GET /projects/{id}/findings?severity=&category=&status=` — normalized findings.
- `GET /projects/{id}/monitoring` — state machine (`not_configured`,
  `queued_for_scan`, `scan_in_progress`, `monitoring_active`, `scan_failed`,
  `monitoring_paused`), last scan, error, severity breakdown.
- `POST /api/v1/webhooks/github` — push events fan out to scans (delivery +
  SHA idempotency).

## Scanner

`apps/api/src/services/repo_scanner.py` runs builtin checks over real fetched
bytes: secrets (AWS keys, private keys, GitHub/Slack tokens, hardcoded
credentials), SAST (eval/exec/pickle/shell=True/os.system/SQL-concat/
Flask-debug/innerHTML), IaC (privileged/hostNetwork/privilege-escalation),
dependencies (unpinned requirements). Unreachable scanner categories are
reported as scan failure, never as passed.

## Incident lifecycle

New fingerprints → `RepoFinding(open)` + `Incident(open, project_id)` +
`IncidentEvent(source=repo_scan)` + deterministic `RootCause`/`Evidence` rows
(scanner output only — no LLM claims). Recurrence refreshes `last_seen_at`
without new incidents. Disappeared findings → `pending_verification` + incident
comment; incidents are NEVER auto-resolved (use `PATCH /incidents/{id}` per the
existing verification workflow). Remediation still requires the existing
approval/policy/audit path; scanning never writes to user repositories.

## Startup

```bash
poetry run alembic upgrade head
poetry run uvicorn apps.api.src.main:app --port 8000 --reload
```

Lifespan starts the repo-monitor poll loop alongside the existing GitHub
code-smell monitor, detection loop, and event consumer (skipped in test/CI).
