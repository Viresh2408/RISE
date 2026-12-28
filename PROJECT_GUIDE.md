# RISE — Project Guide (Architecture, UI, Status & Pending Work)

> **RISE = Resilient Incident & Remediation System Engine.**
> An autonomous multi-agent AIOps platform: it ingests alerts, reconstructs incident
> context, performs root-cause analysis, computes blast radius, decides auto-vs-human
> remediation under policy, executes via tool servers, and **independently verifies** the
> result. The governing rule everywhere in the code: **the system must never be more
> confident than the evidence supports.**

This document is a single reference you can read, show to a teammate, or paste into an
LLM. It covers: what RISE is, the architecture (with diagrams), the data model, the agent
pipeline, the safety invariants, how telemetry and detection work, the full dashboard
page-by-page, the API surface, commands, evaluation semantics, and **what is done vs what
is still pending.**

**Sources of truth for status:** `docs/implementation-progress.md` (canonical,
code-verified) wins over older planning docs. `docs/implementation-plan.md` and
`plan.md` are historical roadmap/audit documents. Where docs and code disagree, the code
and `implementation-progress.md` are the working baseline.

---

## Table of contents

1. [Quick facts](#1-quick-facts)
2. [What RISE does (end to end)](#2-what-rise-does-end-to-end)
3. [Architecture diagrams](#3-architecture-diagrams)
4. [Monorepo layout](#4-monorepo-layout)
5. [Data model (core entities)](#5-data-model-core-entities)
6. [The agent pipeline (LangGraph), node by node](#6-the-agent-pipeline-langgraph-node-by-node)
7. [Safety invariants (do not break)](#7-safety-invariants-do-not-break)
8. [Policy: two layers (OPA vs allow-list)](#8-policy-two-layers-opa-vs-allow-list)
9. [Telemetry & detection (real sources, no synthetic faults)](#9-telemetry--detection-real-sources-no-synthetic-faults)
10. [Project onboarding flow (incl. live website link)](#10-project-onboarding-flow-incl-live-website-link)
11. [Dashboard — design system & page-by-page](#11-dashboard--design-system--page-by-page)
12. [Backend API surface](#12-backend-api-surface)
13. [Commands (setup, dev, test, lint, migrations, eval)](#13-commands)
14. [Evaluation semantics (do not conflate)](#14-evaluation-semantics-do-not-conflate)
15. [Status: what is done](#15-status-what-is-done)
16. [Status: what is pending / open](#16-status-what-is-pending--open)
17. [Prompt-ready brief (what to tell an LLM)](#17-prompt-ready-brief-what-to-tell-an-llm)
18. [Recent change: website/health URL in onboarding](#18-recent-change-websitehealth-url-in-onboarding)

---

## 1. Quick facts

| Item | Value |
| --- | --- |
| Name | RISE — Resilient Incident & Remediation System Engine |
| Category | Autonomous multi-agent AIOps / incident remediation |
| Backend | Python 3.12, FastAPI, LangGraph, SQLAlchemy, Alembic |
| Frontend | Next.js 15 (App Router), React 19, TypeScript, Tailwind, Recharts |
| Datastores | PostgreSQL 16 (RLS), Redis 7 (streams/locks/dedup), Qdrant 1.9 (vectors) |
| LLM | Provider-agnostic gateway (Gemini, OpenAI, Ollama, Groq) |
| Policy | OPA/Rego (real evaluation) + static Python allow-list (defense-in-depth) |
| Packaging | Poetry (Python) + pnpm workspace (frontend), monorepo |
| Deploy | Docker, Kustomize, Helm, Terraform, GHCR, GitHub Actions |
| Primary platform | Windows/PowerShell (dev), Linux containers (prod) |

---

## 2. What RISE does (end to end)

1. **Ingest** — A signed alert arrives (Alertmanager, CloudWatch, GitHub, Slack) **or** a
   detector fires (a per-project `AlertRule` breaching live Prometheus, an HTTP health
   endpoint returning 5xx, a GitHub code-smell pattern appearing, or a repo security scan
   finding).
2. **Normalize + persist** — The event is normalized, deduplicated, assigned to a tenant +
   project, stored, and published to the Redis stream `stream:events`.
3. **Trigger** — A durable worker (`event_consumer`) claims the event and starts the
   LangGraph state machine. Auto-trigger starts the **graph**, never unattended execution.
4. **Investigate** — Read-only nodes build context from real telemetry, investigate, do
   root-cause analysis, and compute deterministic blast radius.
5. **Decide** — Risk Engine + policy decide auto vs human. Critical-risk actions and any
   plan without a rollback strategy **always** require a human.
6. **Approve (maybe)** — If human gate: the graph pauses (LangGraph `interrupt`). An
   approver sees the exact persisted plan hash and approves/rejects/modifies.
7. **Execute** — The Execution Agent holds a plan-level resource lock, re-verifies the plan
   hash against the persisted approval anchor, and dispatches through the MCP gateway (or
   the canonical direct GitHub write path for code fixes).
8. **Verify independently** — Verification re-measures live telemetry (Prometheus) after a
   settle window and independently re-fetches the PR from GitHub. Unreachable/stale
   telemetry ⇒ failed + rollback; it never becomes a synthetic success.
9. **Close / rollback / handoff / escalate** — Only a passing verification can close the
   incident. Everything is written to a hash-chained, per-tenant audit log.

---

## 3. Architecture diagrams

### 3.1 High-level system architecture

```mermaid
flowchart TB
  subgraph Sources["External sources (all real)"]
    WH[Signed webhooks<br/>Alertmanager · CloudWatch · GitHub · Slack]
    PROM[Prometheus]
    LOKI[Loki]
    GH[GitHub repo]
  end

  subgraph API["FastAPI API — apps/api"]
    R_WEB[webhooks router]
    R_PROJ[projects / onboarding]
    R_ACT[actions / approvals]
    DET[detection monitor_loop]
    GMON[github code-smell monitor]
    RMON[repo monitor + scanner]
    AUDIT[hash-chained audit]
  end

  subgraph Data["Stateful services"]
    REDIS[(Redis 7<br/>stream:events · locks · dedup)]
    PG[(PostgreSQL 16 + RLS<br/>SQLite fallback for unit tests)]
    QD[(Qdrant 1.9<br/>knowledge vectors)]
  end

  subgraph Agents["LangGraph orchestrator — apps/agents"]
    EC[event_consumer worker<br/>claim · XACK · reclaim · DLQ]
    GRAPH[StateGraph<br/>ingest → … → verify]
    ENG[engines: risk · decision · confidence ·<br/>correlation · similarity · patch_validator]
  end

  subgraph MCP["MCP tool boundary — packages/mcp-servers"]
    OBS[observability<br/>Prometheus/Loki/Alertmanager]
    K8S[kubernetes]
    GHS[mcp-github<br/>SIMULATION FIXTURE ONLY]
    AWS[aws · slack]
  end

  subgraph UI["Next.js 15 dashboard — apps/dashboard"]
    PAGES[Projects · Incidents · Alerts · Reports ·<br/>Knowledge · Policies · Integrations]
  end

  LLM[[LLM gateway<br/>Gemini · OpenAI · Ollama · Groq]]

  WH --> R_WEB --> REDIS
  DET --> PROM
  GMON --> GH
  RMON --> GH
  R_WEB --> PG
  DET --> PG
  GMON --> PG
  RMON --> PG
  REDIS --> EC --> GRAPH
  GRAPH --> LLM
  GRAPH --> ENG
  GRAPH --> MCP
  GRAPH --> QD
  OBS --> PROM
  OBS --> LOKI
  R_ACT --> GH
  API --> AUDIT --> PG
  UI --> API
  API --> REDIS
```

### 3.2 Agent state machine (LangGraph)

```mermaid
flowchart LR
  ingest --> build_context --> investigate --> root_cause --> impact_analysis --> decide
  decide -->|requires approval| await_human --> execute
  decide -->|auto-safe under policy| execute
  execute --> verify
  verify -->|pass| close
  verify -->|fail| rollback
  verify -->|fail / inconclusive| escalate
  decide -->|no viable plan| manual_handoff
```

- Every node runs through `run_node_with_retry_and_timeout` (120s cap) and records an
  `AgentStepResult` row.
- Read-only nodes (context/investigation/root-cause/impact/verification) call the
  **LLM gateway** (`llm_gateway.gateway.call_structured`). Only `execute` calls the
  **MCP gateway**. Do not add MCP tool dispatch to read-only nodes.
- Human-in-the-loop uses LangGraph `interrupt` + `interrupt_after=["await_human"]`;
  durable/resumable via a checkpointer (`MemorySaver` locally, `PostgresSaver` in prod).
- Approval anchoring fields (`approved_plan_hash`, `require_approved_hash`) are graph
  channels so they survive the interrupt into `execute`.

### 3.3 Execution / approval / remediation write path

```mermaid
sequenceDiagram
  participant U as Approver (dashboard/Slack)
  participant API as FastAPI actions
  participant DB as Postgres
  participant AG as Execution Agent
  participant GW as MCP gateway
  participant GH as github_service (canonical)
  participant V as Verification

  U->>API: approve(action_id, plan_hash)
  API->>DB: persist Approval(user, plan_hash, decided_at) + audit (fail-loud)
  API->>AG: execute persisted plan
  AG->>AG: verify plan hash vs persisted anchor
  AG->>AG: acquire plan-level resource lock
  AG->>GW: dispatch tool (defense-in-depth: hash + lock peek)
  alt code fix
    AG->>GH: commit_remediation_to_github (exact validated diff)
    GH-->>AG: PR url / commit sha (re-fetched)
  end
  AG->>V: verify independently
  V->>V: re-query Prometheus after settle window + re-fetch PR
  V-->>AG: verified | failed | inconclusive
  AG-->>API: close only if execution ok AND verification passed
```

---

## 4. Monorepo layout

Two workspaces overlaid on one tree:

```
RISE/
├── apps/
│   ├── api/                 FastAPI service (routers, detection, telemetry, github_service)
│   ├── agents/              LangGraph orchestrator + engines + workers
│   └── dashboard/           Next.js 15 App Router dashboard
├── packages/
│   ├── rise-core/           Shared kernel: db models, schemas, LLM gateway,
│   │                        MCP client gateway, knowledge service
│   └── mcp-servers/         Tool servers (observability, kubernetes, github, aws, slack)
├── db/migrations/           Alembic revisions
├── policies/                Rego policies (P1)
├── eval/                    Orchestration certification + RCA benchmark
├── scripts/                 seed_knowledge, verify_chain, run_unit_tests …
├── infra/                   Docker, Kustomize, Helm, Terraform, monitoring
├── docs/                    ADRs, evaluation methodology, progress, runbooks
├── tests/ + conftest.py     Cross-cutting/unit/integration tests
├── pyproject.toml           Poetry config (pytest testpaths, pythonpath)
├── pnpm-workspace.yaml      Frontend workspace
└── docker-compose.yml       postgres:16, redis:7, qdrant:1.9
```

Imports like `from db.models import ...` and `from schemas.agent_state import ...`
resolve to **`packages/rise-core/`** (installed editable and on `sys.path`), not a
top-level package.

---

## 5. Data model (core entities)

Defined in `packages/rise-core/db/models.py`. Key tables (all tenant-scoped; the
project-centric layer adds `project_id`):

| Entity | Purpose |
| --- | --- |
| `Tenant` | Isolation boundary (RLS + hash-chain serialization lock). |
| `Project` | Aggregate between tenant and incidents. Holds `repo_url`, `default_branch`, `deploy_config`, `runtime_config`, `health_config`, `monitoring_enabled`, scan state. |
| `Incident` | The incident record (status: open/investigating/awaiting_approval/resolved/closed). |
| `IncidentEvent` | Timeline of what happened to an incident. |
| `AgentRun` / `AgentStepResult` | Per-graph-run and per-node execution records. |
| `RootCause` / `Evidence` | Grounded RCA output + evidence references. |
| `ImpactAssessment` | Blast radius, affected services, users, business impact. |
| `RemediationAction` / `Approval` | The action and its persisted approval anchor (user + plan_hash + decided_at). |
| `RiskPolicy` | Admin-scoped policy row: `action_pattern` + `environment` + `risk_tier` + `requires_approval`. |
| `AlertRule` | Per-project PromQL metric + comparator + threshold + severity. |
| `Alert` | A firing instance of a rule. |
| `HealthSnapshot` | Aggregated telemetry only (raw metrics stay in Prometheus). |
| `RepoScan` / `RepoFinding` | Repository security-scan runs and findings. |
| `Service`, `Deployment`, `Secret` (reference-only), `NotificationRule` | Project breadth. |
| `KnowledgeEntry` | Vector knowledge base entries (Qdrant-backed). |
| `AuditEvent` | Append-only hash chain per tenant. |

**Database duality (important for tests):** `packages/rise-core/db/session.py`
auto-falls back to SQLite (`rise_dev.db`) when `DATABASE_URL` points at Postgres but
Postgres is unreachable. `conftest.py` compiles Postgres types down for SQLite
(`JSONB → JSON`, `UUID → TEXT`, strips `gen_random_uuid()`). **RLS is Postgres-only** —
`tenant_session()` issues `set_config('app.current_tenant_id', ...)` only on a postgresql
bind; under SQLite tenant isolation is not DB-enforced.

---

## 6. The agent pipeline (LangGraph), node by node

Orchestrator: `apps/agents/src/orchestrator/graph.py`. A single `AgentState` TypedDict
drives all nodes. Node engines in `apps/agents/src/engines/`.

| Node | What it does | Calls |
| --- | --- | --- |
| `ingest` | Normalize incoming alert/incident into state. | — |
| `build_context` | Gather real telemetry (Prometheus/Loki) + knowledge. | LLM gateway |
| `investigate` | Investigation reasoning over evidence. | LLM gateway |
| `root_cause` | Produce grounded RCA + evidence refs + confidence. | LLM gateway |
| `impact_analysis` | Deterministic blast radius. | — |
| `decide` | Risk Engine + policy → auto vs human; builds the persisted action plan. | OPA (Risk Engine) |
| `await_human` | Human gate (LangGraph interrupt). | — |
| `execute` | Plan-level lock, hash re-check, dispatch. **Only node that calls MCP.** | MCP gateway / github_service |
| `verify` | Independent live verification (re-measures Prometheus, re-fetches PR). | Prometheus / GitHub |
| `close` | Close only on verified success. | — |
| `rollback` | Policy-checked, approval-aware rollback. | MCP gateway |
| `manual_handoff` | No viable plan → human. | — |
| `escalate` | Failed/inconclusive verification → escalate. | — |

**Engines:** `action_planner`, `risk_engine` (real OPA), `decision_engine`,
`confidence_engine`, `patch_validator`, `similarity_engine`, `correlation_engine`,
`github_file_fetcher` (grounded fetch).

**Grounded remediation:** a code fix is generated only after the LLM has seen the real,
current file bytes fetched from GitHub. If that fetch fails, `requires_manual_plan=true`
and no LLM is called. Every diff is validated against the real file before a PR opens.

---

## 7. Safety invariants (do not break)

These are load-bearing guarantees documented in ADRs
(`docs/architecture-decisions.md`). Read the relevant ADR before touching these paths.

1. **No autopilot flag.** There is no `AUTOPILOT_ENABLED`. Auto-execution requires an
   admin-created `RiskPolicy` row scoped to `action_pattern` + `environment` + `risk_tier`
   with `requires_approval=false`. **Critical-risk actions and any plan lacking a rollback
   strategy are hardcoded to always require human approval.** If OPA is unreachable, the
   system **fails closed** (everything needs approval).
2. **Two distinct policy layers (ADR-002).** Real OPA evaluation against `policies/*.rego`
   happens **upstream in the Risk Engine** (`apps/agents/src/engines/risk_engine.py`).
   `MCPGateway.evaluate_python_allowlist` is a **static Python allow-list**
   (defense-in-depth), *not* an OPA call. Never describe it as OPA.
3. **One canonical GitHub write path (ADR-004).** Real branch/commit/PR writes go through
   `apps/api/src/services/github_service.py` (`commit_remediation_to_github`), called
   directly from `approve_action`. `packages/mcp-servers/mcp-github` is a **simulation
   fixture only** and fail-closes in staging/prod. The direct path re-implements guardrails:
   plan-hash check (409 `ACTION_PLAN_CHANGED`), a `{repo}:{target_file}` resource lock
   (409 `RESOURCE_LOCKED`), and fail-loud audit.
4. **Execution is the single choke-point (ADR-003).** Execution Agent holds the plan-level
   resource lock (spanning all steps) and verifies the plan hash before dispatch. The
   gateway adds caller-independent defense-in-depth (hash re-verify + non-destructive
   lock-owner peek). Lock **acquisition** stays plan-level.
5. **Persisted approval anchor (ADR-005).** `approve_action` writes an `Approval` row
   binding `user_id` + `plan_hash` + `decided_at` in the same fail-loud commit as the
   audit event. Later executions compare against the *persisted* hash.
6. **Grounded remediation.** See §6. Verify independently re-fetches the PR before an
   incident may close.
7. **Hash-chained audit log.** `audit_events` is append-only:
   `hash[n] = SHA256(hash[n-1] || event_data)`, scoped per tenant. Audit-write failure on a
   remediation path raises (`AUDIT_WRITE_FAILED`) rather than being swallowed.
8. **`RISE_TEST_MODE=1` disables JWT signature verification** and is hard-blocked outside
   `local`/`test`/`dev`/`ci` by a startup guard in `apps/api/src/main.py`. A startup error
   there is the guard working.
9. **No synthetic faults.** Detectors skip honestly when a source is unavailable; none
   invent metrics or incidents (see §9).

---

## 8. Policy: two layers (OPA vs allow-list)

```
        ┌─────────────────────────────────────────────┐
        │ Risk Engine (apps/agents)                     │
        │  • real OPA HTTP call against policies/*.rego │
        │  • decides auto vs human, risk tier           │
        │  • FAILS CLOSED if OPA unreachable            │
        └───────────────┬───────────────────────────────┘
                        │ (upstream decision, not re-decided)
        ┌───────────────▼───────────────────────────────┐
        │ MCP Gateway (packages/rise-core)               │
        │  • static Python allow-list (defense-in-depth) │
        │  • plan-hash re-verify + lock-owner peek       │
        │  • NOT OPA — never describe it as OPA          │
        └───────────────────────────────────────────────┘
```

---

## 9. Telemetry & detection (real sources, no synthetic faults)

**Telemetry is read-through. Raw metrics live in Prometheus, logs in Loki; SQL holds only
`HealthSnapshot` aggregates + references.**

| Component | File | Behavior |
| --- | --- | --- |
| Telemetry poller | `apps/api/src/services/telemetry/poller.py` | Queries `PROMETHEUS_URL`; on failure persists honest `"unavailable"`. |
| Observability MCP | `packages/mcp-servers/mcp-observability/observability_server.py` | Real `query_prometheus`/`query_loki`/`query_alertmanager`; unreachable ⇒ explicit "source unavailable". |
| Verification | `apps/agents/src/nodes/verification.py` | Re-measures Prometheus after settle window; stale/unreachable ⇒ `recovered: false`. |

**Incident sources (all real):**
- Per-project `AlertRule` evaluated against live Prometheus
  (`apps/api/src/services/detection/monitor_loop.py:161`); Prometheus unreachable ⇒ rule
  **skipped honestly**, no incident.
- Optional HTTP health endpoint from `Project.health_config.url` polled for 5xx
  (`monitor_loop.py:183-204`).
- GitHub code-smell monitor over **real file bytes** (`apps/api/src/services/github_monitor.py`).
- Repo security scans over real fetched files (`repo_scan_runner.py`).
- Inbound signed webhooks (`apps/api/src/routers/webhooks.py`).

**Where synthetic/demo data is allowed (and clearly gated/labeled):**
- `eval/e2e/run_demo.py` — scripted demo driver (in-memory, labeled FIXTURE/LIVE).
- `packages/mcp-servers/mcp-kubernetes` — staging fixture only, local/test-gated,
  fail-closed elsewhere; marks `simulated: true`.
- `packages/mcp-servers/mcp-github` — simulation fixture only.
- Simulated security-response "no-op" actions (audited, labeled `simulated`).
- `scripts/seed_knowledge.py` — seeds the Qdrant knowledge base (not faults/metrics).

None of the above run in the production detection/telemetry path.

---

## 10. Project onboarding flow (incl. live website link)

A `Project` sits between tenant and incident. Onboarding is **repository-first**:

```mermaid
sequenceDiagram
  participant U as User (dashboard)
  participant API as FastAPI projects
  participant GH as GitHub API
  U->>API: POST /projects {name, env, description?, website_url?}
  API->>API: validate repo_url (if any) + website_url (http/https)
  API->>API: persist Project(health_config.url = website_url)
  U->>API: POST /projects/{id}/connect-repo {repo_url, default_branch=""}
  API->>GH: validate_repo_access (server-side token) + discover default branch
  API->>API: persist repo_url/branch, monitoring_enabled=true, queue initial scan
  API->>GH: (async) fetch real files, run checks, create findings/incidents
  U->>API: POST /projects/{id}/finalize
  API->>API: status = "monitoring"
```

- **GitHub repo is genuinely linked** and validated live
  (`apps/api/src/services/repo_scanner.py:599-754`); the real default branch is discovered
  (never assume `main`). Duplicate repos are rejected with `409 REPO_ALREADY_REGISTERED`.
- **The live website/health URL** (new) is optional at creation and stored as
  `Project.health_config.url`, which the detection loop already polls for 5xx. Monitored
  targets can also be expressed as per-project `AlertRule.metric` PromQL.
- **Prometheus/Loki/Alertmanager base URLs are global env vars**, not per-project; projects
  are scoped via the PromQL/labels in their rules and health queries.
- Secrets are **reference-only** (`apps/api/src/services/secret_refs.py`): RISE stores
  pointers (name, provider, ARN/vault path), never values.

---

## 11. Dashboard — design system & page-by-page

### 11.1 Design language

- **Light-Azure** primary `#155EEF` (hover `#1047C7`, light `#E8F0FE`); page `#F8FAFC`;
  card `#FFFFFF`; border `#CBD5E1`; text `#0F172A`; secondary `#475569`; success
  `#15803D`; warning `#B45309`; critical `#B42318`; info `#0369A1`; AI violet `#7C3AED`.
- Tokens live in `apps/dashboard/components/rise/tokens.ts` (`AZURE_PALETTE`,
  `SEVERITY_META`, `INCIDENT_STATUS_META`, `RISK_TIER_META`, `PROJECT_STATUS_META`,
  `resolveConfidence()` — renders **"Not computed"** for null/NaN and preserves a real `0`).
- Typography: Fraunces (display), Hanken Grotesk (interface), JetBrains Mono (technical).
- Shared components: `Navbar`, `CardSkeleton`, `EmptyState`, `AdminGate`, `IncidentCard`,
  `ApprovalAction`, `ConfidenceRing/Bar`, `AgentNode`, `Spine`, `LifecycleStage`,
  `ElevationSurface`, `StatusBadge`, `SeverityMarker`, `RiskTierBadge`.
- **Honesty contract is visible everywhere:** empty states say "Zero rows means zero
  detected — not missing data"; missing metrics render `—`/`Not computed`; unreachable
  telemetry shows "source unavailable… No logs fabricated"; approvals/errors surface the
  real backend response, never synthetic success.

**Global nav** (`components/navbar.tsx`): RISE brand + links **Platform `/`**,
Incidents, Reports, Knowledge, Policies, Projects, Integrations; active = `#E8F0FE`/
`#155EEF`. Right: optional live-status pill (only when realtime is measured), tenant id
(8 chars) + role badge + Sign Out (or Sign In + Console when logged out). `auth-guard.tsx`
public paths = `/`, `/login`, `/register`, `/design-system`; everything else redirects to
`/login` when unauthenticated.

### 11.2 Page-by-page

#### Marketing / Auth (public)
- **`/` — Landing** (`app/(marketing)/page.tsx`). Hero "It was fixed while you were
  asleep.", Three.js hero, sections Problem / How it Works (Detect→Investigate→Diagnose→
  Decide→Remediate→Verify) / Architecture / Safety / Tech Stack. CTAs → `/incidents`,
  `/login`. No API calls (static).
- **`/login`** — Supabase sign-in card; demo credentials banner (local dev); redirects to
  `/incidents` on success; links to register + reset. Uses `auth-context.login`.
- **`/register`** — Supabase sign-up (email/password) + "Continue with GitHub" OAuth.
- **`/auth/verify`** — Email verification states (verifying/success/error).
- **`/auth/reset-password`** — Request reset / set new password modes.

#### Projects (project-centric layer)
- **`/projects`** — List of repo-first projects with derived status pill (Not configured /
  Monitoring paused / Scan in progress / Queued / Scan failed / Monitoring active), open-
  incident count, short SHA, **Add Repository** + **Open**. Endpoints: `listProjects`.
- **`/projects/new`** — Onboarding form: Repository URL (github HTTPS or owner/repo),
  Project name (auto-derived), Environment, optional Description, **optional Live
  website / health URL**. Submits create → connect-repo (empty branch = auto-discover) →
  finalize. Endpoints: `createProject`, `connectProjectRepo`, `finalizeProject`.
- **`/projects/[id]`** — Project dashboard: header (Rescan / Pause-Resume / All projects),
  monitoring status strip, Repository + Health cards, project incidents (severity/status
  filters), scan history, findings. Polls every 5s while a scan is queued/in-progress.
  Endpoints: `getProject`, `listIncidents({projectId})`, `getProjectHealth`,
  `listRepoScans`, `listRepoFindings`, `getMonitoringStatus`, `rescanProject`,
  `pauseMonitoring`, `resumeMonitoring`.
- **`/projects/[id]/settings`** — Alert rules (metric + threshold, Add rule), Notification
  rules, and Secrets (references only). Endpoints: `listAlertRules`,
  `listNotificationRules`, `listProjectSecrets`, `createAlertRule`.
- **`/projects/[id]/logs`** — LogQL input + Run; Loki read-through; "Loki unavailable — No
  logs fabricated." Endpoint: `queryProjectLogs`.
- **`/projects/[id]/deployments`** — Deployment rows (version/status/author/SHA/start).
  Endpoint: `listProjectDeployments`.
- **`/projects/[id]/insights`** — Cached narrative (evidence-hashed, engineer can
  generate/refresh) + stat cards (incidents by status, firing alerts, security findings).
  Endpoints: `listIncidents`, `listProjectAlerts`, `listSecurityFindings`,
  `getProjectNarrative`, `generateProjectNarrative`.
- **`/projects/[id]/resources`** — Compute + Kubernetes resource lists, honest empty
  state. Endpoint: `getProjectResources`.
- **`/projects/[id]/metrics`** — Health-snapshot aggregates (Prometheus read-through).
  Endpoint: `getHealthHistory`.
- **`/projects/[id]/services`** — Services with auto-created badge. Endpoint:
  `listProjectServices`.
- **`/projects/[id]/security`** — Vulnerability findings; runtime impact shown only when
  observed. Endpoint: `listSecurityFindings`.

#### Incidents
- **`/incidents`** — "Active Incidents Console": status tabs (All/Open/Investigating/
  Awaiting Approval/Resolved/Closed), severity dropdown, search, Refresh, Trigger
  Incident (engineer). Live via Supabase `postgres_changes` with 30s polling fallback.
  Endpoints: `listIncidents`, `createIncident`.
- **`/incidents/[id]`** — Detail (2-column, 30s poll): agent investigation timeline; Root
  Cause & Evidence (confidence arc, evidence table, vector matches); GitHub source-evidence
  panel (live status, buggy snippet, read-only proposed diff); Recommended Action Plan
  (risk tier, rollback, approve/reject/modify); Impact & Blast Radius (ThreatRiskArc,
  affected services/users); Post-Fix Health Verification. Endpoints:
  `getIncidentDetail`, `deleteIncident`, `getGithubFilePreview`, `approveAction`,
  `rejectAction`, `modifyAction`.

#### Alerts
- **`/alerts/[alertId]`** — The recorded alert + its rule (condition, severity, sustained
  for, active, started/resolved). Explicitly does not infer impact/RCA beyond stored
  evidence. Endpoint: `getAlert`.

#### Knowledge
- **`/knowledge`** — "Incident Knowledge & Runbooks": debounced search, tag filter chips,
  card grid; Add Runbook (engineer). Endpoints: `searchKnowledge`, `createKnowledge`.

#### Policies (admin)
- **`/policies`** (wrapped in `AdminGate`) — "OPA Risk & Approval Policies": policy cards
  by risk tier with Requires Approval / Auto-Safe, New Risk Policy modal (critical forces
  approval). Endpoints: `listPolicies`, `createPolicy`.

#### Reports
- **`/reports`** — KPI cards (Avg MTTR, MTTR Reduction, Auto-Resolved %, Total Incidents)
  each showing `—` when no data; MTTR trend LineChart + Autonomy DonutChart with honest
  "No trend/autonomy data". Date-range filter. Endpoints: `getMttrReport`,
  `getAutonomyReport`.

#### Integrations (admin)
- **`/integrations`** (wrapped in `AdminGate`) — Catalog: GitHub, Slack, AWS CloudWatch,
  Prometheus Alertmanager; CONNECTED/NOT CONNECTED; connect/disconnect modals (backend-
  initiated OAuth; RISE stores no credentials). Endpoints: `listIntegrations`,
  `connectIntegration`, `disconnectIntegration`.

#### Design system
- **`/design-system`** (public, data-free) — Token/component gallery (typography,
  elevation, status/severity/risk, confidence incl. honest null/0, agent pipeline,
  approval/evidence). No API calls.

---

## 12. Backend API surface

Routers under `apps/api/src/routers/` (mounted under `/api/v1`):

- `auth`, `sessions` — JWT/Supabase session exchange, RBAC.
- `projects` — CRUD + onboarding (create/connect-repo/analyze/finalize/review), configs
  (deploy/runtime/health), secrets (reference-only), scans/findings, monitoring, alert
  rules, notification rules, logs, resources, services, deployments, metrics, insights,
  security findings.
- `incidents` — list/detail/create/delete, timeline, comments, reinvestigate.
- `actions` — decision, actions list, approve/reject/modify (persisted approval anchor).
- `verification`, `root_cause_impact`, `agent_runs` — RCA/impact/verification/step views.
- `alerts` — alert detail.
- `knowledge` — search/create (Qdrant-backed).
- `policies` — list/create/update risk policies.
- `reports` — MTTR + autonomy.
- `integrations` — list/connect/disconnect.
- `webhooks` — Alertmanager/CloudWatch/GitHub/Slack (signature-verified, dedup, publish to
  `stream:events`).
- `github_preview`, `audit`, `health` — GitHub file preview, audit chain, liveness.

Response envelope: `{ data, meta, error }` (`apps/api/src/middleware/envelope.py`).

---

## 13. Commands

Environment: `.env` auto-loaded; copy `.env.example` first. Platform: Windows/PowerShell.

```bash
# --- Python ---
poetry install
poetry run alembic upgrade head                       # migrations (db/migrations)
poetry run python scripts/seed_knowledge.py           # seed Qdrant
poetry run uvicorn apps.api.src.main:app --port 8000 --reload

# Tests (integration DESELECTED by default via addopts: -m 'not integration')
poetry run pytest                                     # unit suite only
poetry run pytest -m integration                      # needs live PG + Redis + Qdrant
poetry run pytest tests/test_risk_score.py            # one file
poetry run pytest -k "pattern"                        # by keyword

# Lint / format / type-check
poetry run ruff check .
poetry run black .
poetry run mypy .

# --- Frontend (from repo root) ---
pnpm install
pnpm dev              # next dev on :3000
pnpm build            # next build (CI gate)
pnpm lint             # next lint  (CI gate)
pnpm --filter rise-dashboard test    # vitest

# --- Backing services ---
docker-compose up -d  # postgres:16, redis:7, qdrant:1.9

# --- Eval & integrity ---
poetry run python eval/run_eval.py                              # orchestration certification
poetry run python scripts/verify_chain.py --tenant-id <uuid>    # audit hash-chain check
```

CI (`.github/workflows/ci.yml`) gates PRs on `poetry run pytest -q` + `pnpm lint` +
`pnpm build`.

---

## 14. Evaluation semantics (do not conflate)

`eval/run_eval.py` has three modes with deliberately distinct meanings:

- `--mode orchestration` (default): deterministic certification of the state-machine
  routing with LLM/IO mocked. Report as **"Orchestration Certification: X/Y"**, never as
  "RCA accuracy".
- `--mode rca`: live RCA benchmarking via `eval/rca_judge.py` against frozen
  `eval/golden_dataset/rca_scenarios.json`. Without `--live` it runs a fake-provider
  fixture labeled **`PILOT — NOT RELEASE ELIGIBLE`**.

A prior circular eval (mock responses echoing embedded ground-truth) was removed. Never
let a mock/fallback be labeled as a live result, and do not reintroduce a static
"RCA accuracy ≥ 80%" claim. See `docs/evaluation-methodology.md`.

---

## 15. Status: what is done

Verified against `docs/implementation-progress.md`, the code, and recent commits.

**Foundations**
- Python monorepo + shared kernel, FastAPI API, SQLAlchemy models + Alembic migrations
  (through `0010`–`0011`), SQLite dev fallback, Redis integration, Qdrant knowledge
  service, LLM gateway (multi-provider), real OPA evaluation upstream, static allow-list
  defense-in-depth, hash-chained audit.
- **Project-centric layer**: `Project` aggregate with composite `(tenant_id, project_id)`
  FK cross-tenant protection + RLS; onboarding API (`projects.py`, `repo_analyzer.py`,
  `secret_refs.py`); migrations `0010`–`0011`.
- **Real repo monitoring**: live repo access validation, default-branch discovery, HEAD
  polling, push-webhook scans, security scans over real bytes, grounded RootCause/Evidence
  from scanner output.
- **Detection**: per-project `monitor_loop` (AlertRules × live Prometheus + HTTP health
  poll); GitHub code-smell monitor; inbound signed webhooks.
- **Durable pipeline**: Redis stream `stream:events` with a real `event_consumer` worker
  (group + XACK-after-processing + reclaim + idempotency + DLQ + `PostgresSaver`).
- **Remediation honesty**: `approve_action` commits the grounded, validated LLM diff (never
  the templated patch); target file resolved from root-cause evidence; project-scoped
  verification re-measures Prometheus after settle window; stale/unreachable ⇒ failed +
  rollback. Operational (non-GitHub) actions execute through the Execution Agent with the
  persisted plan, re-verified hash, plan lock, and MCP dispatch.
- **Truthful reports / API**: MTTR no longer synthesized (`has_data`, optional
  percentages); incident-scoped agent steps; honest K8s tools; tenant-scoped GitHub
  preview; honest verification (inconclusive when health is missing); project onboarding
  honesty (`initial_scan_error`, cross-tenant membership 404).
- **Frontend**: full page set (24 pages), light-Azure design system, honest empty/error
  states, no demo-data fallback, no fabricated commit success, Axe contrast test pinned.
- **Deploy**: real GHCR build + atomic Helm rollout; deploy workflows fail closed without
  cluster secrets; canary not faked.
- **Tests**: large unit suite (most recent recorded: **982 passed, 2 skipped, 27
  deselected**), frontend vitest green, `pnpm lint` + `pnpm build` green (Next.js
  15.5.x), OPA policy tests green.

**Recently closed (commit log):** R1.1–R1.3, R2.3, R3.1–R3.5, R4.2, R5.1–R5.2, R6.* —
project-scoped monitoring, verification lifecycle, event consumer, migrations 0010–0011,
honest telemetry views, fail-closed k8s, secure GHCR/Helm rollout, dashboard Dockerfile +
Helm + CI.

---

## 16. Status: what is pending / open

Grouped by the roadmap's priority. **Note:** `docs/implementation-plan.md` predates
several closures above (durable workers, verification lifecycle, project scoping, and real
deployment workflows are now done); treat the items below as the still-relevant remainder.

### P0 — required before autonomous staging/production
1. **Baseline stabilization** — review remaining uncommitted worktree changes, establish a
   clean baseline, re-run all gates (unit/OPA/type/lint/build/migration/integration) freshly.
2. **Live integration validation** — run against disposable PostgreSQL/Redis/Qdrant:
   restricted-role RLS after transaction boundaries, concurrent audit-chain, migration
   upgrade/downgrade, Redis lock ownership. Wired into CI but not fully exercised locally
   (Docker engine availability dependent).
3. **Persisted-plan-only execution** — ensure every approval/execution path (dashboard +
   Slack) uses the exact persisted plan hash; fail closed in staging/prod without the anchor.
4. **End-to-end E2E harness** — full flow (signed alert → worker → graph → approval → exact
   execution → live verification → report) with real API + browser + backing services.
5. **RCA release gate** — independently authored, stratified, peer-reviewed dataset of
   **≥ 50 cases**; live RCA run with explicit provider/model metadata; shadow mode +
   stakeholder sign-off. Keep production autonomous execution blocked until gates pass.

### P1 — complete operational product
1. Observability tool surface / live observability adapter (formalize beyond MCP read-
   through, if required by deployment target).
2. Knowledge tool surface over the existing Qdrant service through the approved tool
   boundary.
3. Replace simulated security "no-op" actions with authorized provider integrations or
   explicit dry-run behavior.
4. Bind deployed Slack approval callbacks to a real tenant/action/plan-hash/actor/approval
   record.
5. Finish persistent integrations + connection-health reporting across GitHub, Slack,
   Kubernetes, AWS, Redis, PostgreSQL, Qdrant, OPA, LLM.
6. Worker deployment/autoscaling, queue/stream-lag monitoring, DLQ handling, runbooks.
7. Reconcile any remaining status documentation drift.

### P2 — extensions (post-release)
- Automated shadow-mode statistics and promotion/demotion.
- Reviewed human-feedback capture and offline confidence/risk recalibration.
- Export/version n8n workflows if n8n remains supported.
- Additional LLM adapters (e.g., Anthropic/Bedrock) only if needed.
- Multi-tenant operational exercises; live load/queue benchmarks.

### Known environment/toolchain notes
- Docker Desktop Linux engine must be running for integration/chaos/load tests.
- OPA binary/version required for policy tests (checksum-pinned).
- Live LLM provider credentials required for real RCA benchmarking.
- `pnpm audit` history flagged Next.js advisories (addressed by the Next.js 15.5.x
  upgrade); re-audit after fresh dependency install.

---

## 17. Prompt-ready brief (what to tell an LLM)

Paste this to give an LLM accurate context:

> **RISE (Resilient Incident & Remediation System Engine)** is an autonomous multi-agent
> AIOps platform. Stack: Python/FastAPI + LangGraph backend, Next.js 15/React 19 dashboard,
> PostgreSQL (RLS) + Redis (streams/locks) + Qdrant (vectors), provider-agnostic LLM
> gateway, OPA/Rego policy. Monorepo: `apps/api`, `apps/agents`, `apps/dashboard`,
> `packages/rise-core` (shared kernel), `packages/mcp-servers` (tool servers).
> **Pipeline:** ingest → build_context → investigate → root_cause → impact_analysis →
> decide → (await_human) → execute → verify → close | rollback | manual_handoff | escalate.
> Read-only nodes call the LLM gateway; only `execute` calls the MCP gateway.
> **Core principle:** never more confident than the evidence. **Safety invariants:** no
> autopilot flag; auto-execution only via admin `RiskPolicy` rows (critical-risk and
> no-rollback always human); real OPA in the Risk Engine fails closed; the MCP gateway's
> Python allow-list is defense-in-depth, not OPA; one canonical GitHub write path
> (`github_service.py`), `mcp-github` is a simulation fixture; plan-level resource lock +
> persisted approval anchor (`user + plan_hash + decided_at`); grounded remediation (LLM
> must see real file bytes, diffs validated); hash-chained per-tenant audit log;
> independent verification that re-measures Prometheus and re-fetches the PR, treating
> stale/unreachable telemetry as failure. Telemetry is read-through (Prometheus/Loki) with
> honest "unavailable" states; **no synthetic faults** in production (synthetic data exists
> only in the eval demo driver and local/test-gated MCP fixtures). **Onboarding** is
> repository-first: validate real GitHub repo + default branch, queue a real security scan,
> and optionally link a live website/health URL (`health_config.url`) polled for 5xx.
> **Eval:** orchestration certification (mocked, deterministic) is reported separately from
> the live RCA benchmark (pilot until ≥50 reviewed cases); never claim static RCA accuracy.
> **Dashboard** is light-Azure (`#155EEF`) with honest empty/error states: Projects (+ per-
> project Services/Deployments/Metrics/Logs/Resources/Security/Insights/Settings),
> Incidents + detail (RCA evidence, grounded diff, approve/reject/modify), Alerts, Reports,
> Knowledge, Policies (admin), Integrations (admin), Design system.

---

## 18. Recent change: website/health URL in onboarding

Added so a **real live website** can be linked to a project at creation time (previously
API-only via `PUT /projects/{id}/health-config`).

- `apps/api/src/routers/projects.py` — `ProjectCreateRequest.website_url` (optional);
  `_validate_website_url()` enforces absolute `http://`/`https://` with a host (else
  `422 VALIDATION_ERROR`); persisted as `health_config.url` in the same audited creation
  transaction.
- `apps/dashboard/app/projects/new/page.tsx` — "Live website / health URL (optional)"
  input with client-side validation and a hint ("The live endpoint RISE polls for 5xx
  while monitoring").
- `apps/dashboard/lib/api-client.ts` — `createProject` accepts `website_url`.
- `apps/api/tests/test_projects_api.py` — tests for persistence + invalid-scheme rejection.

**Effect:** the detection loop (`monitor_loop.py:184-204`) already polls
`health_config.url` and raises a SEV2 signal on 5xx, so a linked site now produces real
incidents on real failures — with an honest skip when the site is unreachable.

Verification: pytest `test_projects_api.py` → 8 passed; `ruff` clean; `eslint` exit 0;
`tsc --noEmit` exit 0.
