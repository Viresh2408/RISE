# RISE (Resilient Incident & Remediation System Engine)
## Architecture, Data Flow, Implementation Status & Operational Audit

> **Canonical status:** `docs/implementation-progress.md` is the code-verified source
> of truth for implementation status. The target-state diagrams and "implemented"
> lines below describe intended design where they are not restated as current.

---

> **⚠️ Current Implementation Status vs. Target Architecture — refreshed 2026-12-29.**
> This document mixes **target-state architecture** with **current implementation status**. Several "✅ implemented" lines below, and both Mermaid diagrams (§3, §4), describe the *intended* design rather than what the code does today. Where a diagram edge or an "implemented" line is contradicted here, **this note is the accurate description.**
>
> - **Event consumption is durable; execution remains approval-gated.** `apps/agents/src/workers/event_consumer.py` consumes `stream:events` with a consumer group, reclaim, idempotency, DLQ, and `PostgresSaver`. Events may start the graph, but this never bypasses the risk decision or required human approval.
> - **MCP servers are in-process, not isolated (ADR-001).** The four real servers (kubernetes, aws, github, slack) are imported via `sys.path.insert`, not run as isolated processes.
> - **Both read-through MCP servers are implemented.** `mcp-observability` (real Prometheus/Loki/Alertmanager reads; unreachable raises honestly) and `mcp-knowledge` (read-only searches over Qdrant via `knowledge_service`; tenant-scoped with no cross-tenant fallback). The gateway dispatches their tools; only a genuinely missing server raises `ToolNotImplementedError`.
> - **The gateway is a static Python allow-list, not OPA (ADR-002).** `evaluate_python_allowlist` is a hardcoded allow-list (defense-in-depth). **Real OPA/Rego runs upstream in the Risk Engine**, not "before any MCP tool execution." The `MCP_GW --> OPA --> MCP_*` edges (§3) and the execution-time "Check OPA Policy" step (§4) are target state.
> - **The canonical GitHub write path uses grounded, validated diffs (ADR-004).** `approve_action` calls `github_service.commit_remediation_to_github`, which rechecks the approved plan hash, locks the target resource, and commits the validated LLM diff grounded in the current GitHub file. `packages/mcp-servers/mcp-github` remains a simulation fixture.
> - **Remediation evidence is project-scoped.** Project-scoped verification remeasures live Prometheus signals after the settle window; stale or unavailable telemetry fails verification and triggers the configured rollback path. Security actions such as `block_ip_address` remain audited no-ops.
> - **Runtime footprint.** The API lifespan starts the durable event consumer for local development; the deployed worker runs `apps/agents/src/workers/run_worker.py` and sets `EVENT_CONSUMER_ENABLED=0` on API replicas to prevent competing consumers. Celery Beat handles the approval-SLA task.
> - **LLM providers.** Only **Gemini, OpenAI, Ollama, Groq** adapters exist (`llm_gateway/providers.py`). "Anthropic" / "Claude" / "Bedrock" references below are **not** implemented.
> - **Latest local verification (2026-12-29):** backend unit suite `1030 passed, 2 skipped, 27 deselected`; dashboard tests `38 passed`; OPA `19/19 passed`; staging/prod Helm lint passed; both Docker images built. Semgrep and Gitleaks passed; Trivy config/filesystem gates passed under the existing waivers. These are local results, not GitHub Actions status.
> - **Current dependency gate:** OSV reports one unwaived HIGH, `GHSA-gxwc-9pfr-x84p`, affecting `orjson 3.13.0` (no fixed PyPI release available at verification). It is deliberately not waived; this is a merge blocker.
> - **CI status for `0a57c92`: BLOCKED.** The `gh` CLI was unavailable, so GitHub Actions runs and job logs were not inspected.
>
> **2026-10-14 hardening addendum (recommended-order items 1–6):**
> - **WS-7 bounded + project-validated**: transient failures are delivery-counted and DLQ'd after `EVENTS_MAX_DELIVERIES` (strict, acked); the consumer validates persisted tenant/project/event rows before any graph run; no request-time direct graph trigger remains (lifespan consumer only).
> - **Project-aware ingestion**: webhooks resolve project first (hint → repo match → single-project fallback); project-enabled tenants with no match are DLQ'd (`project_unresolved`) — no new project-less incidents. Detection-loop incidents publish `event_id` + `project_id` to `stream:events`.
> - **Telemetry heartbeat**: each detection cycle persists one `HealthSnapshot` aggregate per monitored project; Alertmanager secret accepted via header, bearer, or `?secret=` plus relay example.
> - **WS-4 re-verified**: `MANUAL_PLAN_REQUIRED` without a validated diff, configured health/error signal, unmeasured/unreachable → failed + rollback, settle-window gating.
> - **Frontend**: 28/28 vitest + `next build` green (project wizard/breadth, Azure palette, proxy, register).
> - **WS-6 E2E**: offline `eval/e2e/run_demo.py` green with LIVE/FIXTURE labels; live Playwright specs gated on `RISE_LIVE_E2E=1` against the compose stack.
>
> **2026-10-12 spec-alignment addendum — the following audit bullets are now SUPERSEDED:**
> - *"No consumer subscribes to `stream:events`"*: a durable consumer-group reader exists (`apps/agents/src/workers/event_consumer.py` — XACK-after-processing, reclaim, idempotency, DLQ, `PostgresSaver`). Alerts start the graph without a manual trigger (approval gate unchanged). ADR-009.
> - *"`mcp-observability` is a README-only stub"* and *"`mcp-knowledge` remains a stub"*: both now implemented — observability is a live read-through server; knowledge is a tenant-scoped read-only server over Qdrant. Unreachable backends raise honestly.
> - *"The real PR path commits templated patches"* (P0-1): closed — `commit_remediation_to_github` accepts the validated LLM diff; target file resolved from root-cause evidence, no default.
> - *"Post-remediation metrics are hardcoded sentinels"*: closed for project-scoped incidents — live Prometheus re-measurement after a settle window (scrape_interval + alert `for:` + margin); unreachable/stale forces failed + rollback. Simulated security actions remain audited no-ops by design.
> - *Dashboard*: Next.js **15.5.24**, light-Azure theme, project-nested routes (`/projects`, `/projects/new`, `/projects/[id]` + services/deployments/metrics/logs/insights/settings).
> - *Test count*: collection was verified at **562 tests** on 2026-10-12; the latest executed backend suite is recorded above.

---

## 1. Executive Summary

**RISE** is an enterprise-grade, autonomous incident remediation and self-healing engine. It ingests alerts and change events from observability platforms (Prometheus, Alertmanager, Datadog, AWS CloudWatch), reconstructs incident context across git repositories and telemetry, performs automated root-cause analysis (RCA) and blast-radius impact analysis via LangGraph multi-agent orchestration, synthesizes safety-verified action plans, and executes remediations via in-process Model Context Protocol (MCP) tool servers (ADR-001) under human-in-the-loop (HITL) approval, with policy enforced upstream in the Risk Engine (OPA/Rego) plus a static allow-list at the MCP gateway (ADR-002). *(Out-of-process "isolated" MCP and execution-time OPA are target state — see the status note above.)*

---

## 2. Implementation Status: What is Working vs. What is Pending

### ✅ 2.1 Implemented (Working) — *see the status note near the top for items below that are target-state or not-yet-implemented*

1. **Multi-Agent Orchestrator Graph (`apps/agents/src/orchestrator/graph.py`)**:
   - Built on **LangGraph** `StateGraph` with state checkpointing (`MemorySaver` / `PostgresSaver`).
   - Durable pause/resume mechanics across process restarts via `interrupt_after=["await_human"]`.
   - Node progression: **Context Builder** $\to$ **Investigation** $\to$ **Root Cause** $\to$ **Impact Analyzer** $\to$ **Decision / Action Planner** $\to$ **Approval Gate (HITL)** $\to$ **Execution** $\to$ **Verification** $\to$ **Post-Mortem / Rollback**.

2. **Multi-Agent Nodes & Decision Engines (`apps/agents/src/nodes/` & `engines/`)**:
   - **Context Builder**: Correlates alerts, Git commits, PR diffs, Slack threads, and CMDB service topologies.
   - **Investigation Node**: Forms ranked root-cause hypotheses from gathered context via the LLM gateway; live Prometheus/Loki/Alertmanager reads are available through the observability MCP server.
   - **Root Cause Engine**: Hypothesis formulation against recent deployments, code changes, and infrastructure anomalies.
   - **Impact Analyzer**: Computes blast radius, affected downstream services, tenant tiers, and SLO breaches.
   - **Action Planner & Risk Engine**: Generates targeted remediation steps (Kubernetes pod restart, deployment rollback, config patch, autoscaling, GitHub PR revert), calculating risk score (0–100) and confidence score (0–1.0).
   - **Verification Node**: Hybrid rule-based health/metric evaluation with an LLM fallback verdict; project-scoped remediation remeasures Prometheus after the settle window and fails closed on stale or unavailable telemetry.

3. **Security & Guardrail Middleware (`packages/rise-core/mcp_client/`)**:
   - **Policy Gate**: The MCP gateway enforces a **static Python allow-list** (`evaluate_python_allowlist`) that blocks non-allow-listed tools and unsafe arguments (defense-in-depth). **Real OPA/Rego evaluation (`policies/guardrails/rego/safety.rego`) runs upstream in the Risk Engine**, not at MCP dispatch time (ADR-002).
   - **Resource Concurrency Lock Manager (`lock.py`)**: Distributed Redis locking with in-memory fallback to prevent race conditions or simultaneous mutating actions on the same infrastructure resource (returns HTTP 409 `RESOURCE_LOCKED`).
   - **Plan-Hash Integrity Check**: SHA-256 hash validation before execution to ensure no tampered steps execute without re-authorization (returns HTTP 409 `ACTION_PLAN_CHANGED`).
   - **Immutable Audit Logging**: Every tool dispatch records input parameters, user ID, tenant ID, and approval metadata.

4. **Webhook Ingestion & Cryptographic Verifiers (`apps/api/src/routers/webhooks.py`)**:
   - **GitHub Webhooks**: HMAC-SHA256 signature verification (`X-Hub-Signature-256`).
   - **Alertmanager / Prometheus**: Shared-secret bearer header verification.
   - **AWS CloudWatch / SNS**: Cryptographic X.509 certificate signature verification.
   - **Slack Interactive Callbacks**: HMAC-SHA256 signature + timestamp replay protection.
   - **Idempotency**: Message deduplication and payload normalization into unified incident models.

5. **REST API Backend (`apps/api/src/`)**:
   - Complete FastAPI application with endpoints for Incidents, Timeline, Action Plans, Approvals, Rollbacks, Policies, Knowledge Base, Reports/Post-mortems, and Health/Readiness probes.
   - OpenAPI 3.1 specification compliance (`apps/api/openapi.yaml`).

6. **Dashboard UI (`apps/dashboard/`)**:
   - **Next.js 15.5.24** (App Router), Tailwind CSS, Lucide icons, Recharts, and Radix UI components.
   - **Incidents Console** (`/incidents`): Real-time list, severity filtering, status badges, MTTR stats.
   - **Incident Workspace** (`/incidents/[id]`): Multi-agent timeline, RCA breakdown, impact matrix, action plan execution steps, live execution logs, and manual approval/rollback controls.
   - **Knowledge Base** (`/knowledge`): Runbook library, vector embeddings, similarity lookups.
   - **Policies Console** (`/policies`): OPA rule management, risk threshold sliders, auto-remediation toggles.
   - **Integrations Console** (`/integrations`): Service health, MCP server statuses, webhook URLs.
   - **Reports Console** (`/reports`): Post-mortem generator, SLA trends, false-positive metrics.

7. **MCP Server Tool Ecosystem (`packages/mcp-servers/`)** — *kubernetes/aws/slack implemented in-process; GitHub is a simulation fixture (ADR-004); observability/knowledge are implemented read-through servers*:
   - **Kubernetes MCP**: Pod restarts, deployment rollbacks, scale replicas, configmap updates.
   - **GitHub MCP** *(simulation fixture only — ADR-004; fails closed in staging/prod)*: Real branch/commit/PR writes go through `apps/api/src/services/github_service.py`, not this server.
   - **AWS MCP**: ECS service updates, Lambda function rollbacks, AutoScaling group adjustments.
   - **Slack MCP**: Post interactive incident cards, update block messages, manage approval channels.
   - **Observability MCP** *(implemented 2026-10-12: real Prometheus/Loki/Alertmanager read-through; unreachable backends raise honestly)*.
   - **Knowledge MCP** *(implemented 2026-10-12: read-through `search_similar_incidents`/`search_runbooks` over Qdrant via `knowledge_service`; unreachable backend raises honestly; tenant-scoped with no cross-tenant fallback)*.

8. **Comprehensive Testing & Evaluation Suite**:
   - **Automated test suite** covers unit, integration, chaos resilience, security injection, and schema compliance. Latest local result: backend `1030 passed, 2 skipped, 27 deselected`; dashboard `38 passed`.
   - **Phase 5 Eval Suite (`eval/run_eval.py`)**: 20 Orchestration Certification Scenarios (100% state-machine routing certification; distinct from the separate Live RCA Benchmark Pilot in `eval/rca_judge.py`) and 10 Adversarial Injection Scenarios (0 false auto-approvals).

---

### ⚠️ 2.2 What Requires Live Production Credentials / Infrastructure (Mock vs. Live)

The codebase is built with dual-mode support: **Mock/Emulated Mode (Local/Test)** and **Live Production Mode (Target Infrastructure)**.

| Feature / Subsystem | Local / Test State (Working) | Production State Requirement |
| :--- | :--- | :--- |
| **Database Persistence** | SQLite (`rise_dev.db`) / In-Memory with full Alembic migration models. | Requires live PostgreSQL connection (`DATABASE_URL`) with Supabase / RDS. |
| **Distributed Locking & Caching** | Local in-memory lock fallback (`MemoryLockManager`). | Requires live Redis instance (`REDIS_URL`). |
| **Vector Search & Embeddings** | In-memory similarity & mock Qdrant client. | Requires live Qdrant cluster (`QDRANT_URL`, `QDRANT_API_KEY`) & OpenAI/Vertex embedding model. |
| **LLM Inference** | Mock deterministic responses / local Ollama / Groq / OpenAI / Gemini. *(No Anthropic or Bedrock adapter exists — `llm_gateway/providers.py` implements Groq, OpenAI, Gemini, Ollama only.)* | Requires production LLM API keys (`GROQ_API_KEY`, `GEMINI_API_KEY`, or `OPENAI_API_KEY`). |
| **Kubernetes MCP** | Local Kubernetes mock responses & simulated cluster failure recovery. | Requires live `KUBECONFIG` / in-cluster ServiceAccount token with RBAC permissions. |
| **Slack Interactive Approval** | Simulated webhook loop and mock block-kit card payloads. | Requires registered Slack App with `SLACK_BOT_TOKEN` and `SLACK_SIGNING_SECRET`. |
| **GitHub Automated PR / Reverts** | The canonical `github_service` path commits the grounded, validated LLM diff after plan-hash verification and resource locking; `mcp-github` remains a simulation fixture (ADR-004). | Requires an authorized GitHub App / Personal Access Token and target repository. |
| **CloudWatch / AWS Remediations** | Mock Boto3 client & SNS validation harness. | Requires AWS IAM credentials (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_REGION`). |

---

### ❌ 2.3 What is NOT Working / Known Operational Limitations

1. **Live Multi-Cloud Kubernetes Cluster Execution**: In an unconfigured environment, attempting live pod restart or deployment rollout against a physical k8s cluster fails unless valid cluster credentials are supplied in `.env`.
2. **Real Slack End-to-End Interactivity Without Public Tunnel**: Slack cannot dispatch interactive button webhooks to `localhost:8000` without an ingress controller or tunnel (e.g., ngrok/Cloudflare Tunnel).
3. **Automated Continuous Learning Loop from Human Edits**: While post-mortems are generated and saved to the knowledge store, online automated reinforcement weight updating for risk scoring based on manual engineer overrides is currently a planned post-v1 feature.
4. **Production/staging certification**: the durable `stream:events` consumer can start the graph, but an authorized external repository, cluster, and live telemetry are still required to certify the complete production workflow. Approval gates remain mandatory.
5. **External GitHub remediation verification**: the canonical path is grounded and validated, but live branch/PR creation and independent post-PR verification have not been certified in this environment.
6. **Observability & Knowledge MCP Servers**: both implemented as read-through servers (`mcp-observability`: real Prometheus/Loki/Alertmanager reads; `mcp-knowledge`: tenant-scoped Qdrant searches). Unreachable backends raise honestly; no synthetic data.
7. **Simulated security actions**: responses such as `block_ip_address`, `isolate_host`, and `revoke_session_token` are audited no-ops. Project-scoped remediation verification uses live Prometheus measurements; other unconfigured targets remain unverified.
8. **Execution-Time OPA**: OPA is evaluated upstream in the Risk Engine only; the MCP gateway's runtime check is a static Python allow-list, not an OPA call (ADR-002).

---

## 3. High-Level System Architecture Diagram

> **Target-state diagram.** This shows the *intended* architecture. The durable `stream:events` consumer is implemented; graph execution remains subject to risk decisions and human approval. `MCP_GW --> OPA --> MCP_*` is not wired at dispatch time: the gateway uses a static Python allow-list while real OPA runs upstream in the Risk Engine (ADR-002). Observability and knowledge MCP are implemented read-through servers.

```mermaid
graph TB
    subgraph "External Sources & Ingestion Layer"
        ALERTS["Alertmanager / Datadog / CloudWatch"]
        GIT["GitHub Commits / PRs / CI-CD"]
        SLACK_EXT["Slack Channels / Incident Responders"]
    end

    subgraph "RISE API & Security Gateway (apps/api)"
        API["FastAPI Webhook & REST Engine"]
        SEC_VERIFY["Cryptographic Signature Verifiers<br/>(HMAC-SHA256, RSA/X.509, Replay Protection)"]
        DEDUP["Idempotency & Deduplication Engine"]
    end

    subgraph "LangGraph Multi-Agent Orchestrator (apps/agents)"
        ORCH["Orchestrator StateGraph<br/>(Checkpointed via Memory/PostgreSQL)"]
        CB["Context Builder Node"]
        INV["Investigation Node"]
        RCA["Root Cause Analysis Node"]
        IMP["Impact Analyzer Node"]
        DEC["Decision & Risk Engine"]
        HITL{"Risk > Threshold?<br/>(Approval Gateway)"}
        EXEC["Execution Node"]
        VERIF["Verification Node<br/>(Metric Rules + LLM Fallback)"]
        POSTM["Post-Mortem & Knowledge Ingest"]
        ROLLBACK["Rollback Trigger"]
    end

    subgraph "Control Plane & Safety Guardrails (packages/rise-core)"
        OPA["Open Policy Agent (OPA)<br/>Rego Safety Policies"]
        LOCK["Redis Distributed Resource Lock<br/>(409 Conflict Prevention)"]
        HASH_VAL["Plan-Hash Integrity Validator"]
        AUDIT["Immutable Audit Logger"]
    end

    subgraph "Execution Plane: MCP Tool Servers (packages/mcp-servers)"
        MCP_GW["MCP Gateway Router"]
        MCP_K8S["Kubernetes MCP<br/>(Rollback, Restart, Patch)"]
        MCP_AWS["AWS MCP<br/>(ECS, Lambda, ASG)"]
        MCP_GH["GitHub MCP<br/>(Revert Commit, Open PR)"]
        MCP_SLACK["Slack MCP<br/>(Interactive Block Cards)"]
        MCP_OBS["Observability MCP<br/>(Metrics & Logs Query)"]
    end

    subgraph "Frontend Console (apps/dashboard)"
        UI["Next.js 15 Management Console<br/>(Incidents, Policies, Knowledge, Reports)"]
    end

    subgraph "State & Knowledge Storage"
        DB[(PostgreSQL / SQLite<br/>Relational State)]
        VECTOR[(Qdrant Vector DB<br/>Runbooks & Embeddings)]
        CACHE[(Redis Cache & Event Bus)]
    end

    %% Wiring Ingestion
    ALERTS -->|Signed Webhook| SEC_VERIFY
    GIT -->|Signed Webhook| SEC_VERIFY
    SLACK_EXT -->|Interactive Payload| SEC_VERIFY
    SEC_VERIFY --> API
    API --> DEDUP
    DEDUP --> ORCH

    %% Wiring Agent Graph
    ORCH --> CB
    CB --> INV
    INV --> RCA
    RCA --> IMP
    IMP --> DEC
    DEC --> HITL

    %% Wiring HITL & Execution
    HITL -->|High Risk: Interrupt| SLACK_EXT
    HITL -->|High Risk: Interrupt| UI
    SLACK_EXT -->|Approve Action Plan| API
    UI -->|Approve Action Plan| API
    API -->|Resume Graph| EXEC
    HITL -->|Low Risk: Auto-Approve| EXEC

    %% Execution & Verification
    EXEC --> MCP_GW
    MCP_GW --> OPA
    MCP_GW --> LOCK
    MCP_GW --> HASH_VAL
    MCP_GW --> AUDIT

    OPA --> MCP_K8S
    OPA --> MCP_AWS
    OPA --> MCP_GH
    OPA --> MCP_SLACK
    OPA --> MCP_OBS

    EXEC --> VERIF
    VERIF -->|Healthy| POSTM
    VERIF -->|Unhealthy / Degraded| ROLLBACK
    ROLLBACK --> MCP_GW

    %% Storage connections
    POSTM --> VECTOR
    POSTM --> DB
    ORCH -.-> DB
    LOCK -.-> CACHE
    UI <--> API
```

---

## 4. End-to-End Data Flow & Incident Lifecycle

> **Target-state sequence.** This is the *intended* end-to-end lifecycle. The durable event consumer and grounded/validated GitHub write path are implemented, but external production E2E remains unverified. Graph execution still requires the risk decision and human approval when policy requires it. OPA is evaluated upstream in the Risk Engine, not at MCP dispatch; project-scoped verification remeasures live Prometheus after the settle window.

```mermaid
sequenceDiagram
    autonumber
    actor Engineer as SRE / On-Call Engineer
    participant Mon as Observability (Prometheus/CloudWatch)
    participant API as RISE Ingestion API
    participant Graph as LangGraph Orchestrator
    participant MCP as MCP Gateway & Safety Gate
    participant Target as Production Target (K8s/AWS/GitHub)
    participant Slack as Slack Channel (#incidents)
    participant DB as DB & Vector Store

    %% Ingestion
    Mon->>API: POST /webhooks/alertmanager (Signed Alert Payload)
    API->>API: Verify HMAC/Bearer Signature & Deduplicate
    API->>DB: Store Incident Record (Status: PENDING)
    API->>Graph: Trigger Agent Workflow (Incident ID, Alert Context)

    %% Investigation & RCA
    rect rgb(240, 245, 255)
        Note over Graph: Context & Analysis Phase
        Graph->>MCP: Query recent Git commits, logs & metrics
        MCP->>Target: Fetch diffs & telemetry
        Target-->>MCP: Metrics & Recent Deployments
        MCP-->>Graph: Unified Telemetry Graph
        Graph->>Graph: Execute Root Cause & Impact Analyzer
        Graph->>DB: Fetch Runbooks via Vector Embedding
    end

    %% Action Planning & Risk
    rect rgb(255, 245, 240)
        Note over Graph: Action Formulation & Risk Scoring
        Graph->>Graph: Generate Action Plan (e.g. Rollback deployment to v1.2.3)
        Graph->>Graph: Calculate Risk Score (e.g. Risk = 68, Tier = Critical)
    end

    %% HITL Approval
    alt Risk >= 50 or Production Impact (HITL Required)
        Graph->>DB: Save Checkpoint (State: AWAIT_HUMAN)
        Graph->>Slack: Send Interactive Approval Card
        Slack-->>Engineer: Display Root Cause, Blast Radius, Plan & Risk
        Engineer->>Slack: Click "Approve Remediation"
        Slack->>API: POST /webhooks/slack/actions (Signed Callback)
        API->>Graph: Resume Graph from Checkpoint
    else Low Risk / Safe Action
        Graph->>Graph: Auto-Approve Plan
    end

    %% Safe Execution
    rect rgb(240, 255, 240)
        Note over Graph, Target: Execution Phase
        Graph->>MCP: Dispatch Action Plan Step
        MCP->>MCP: Check OPA Policy & Acquire Redis Resource Lock
        MCP->>MCP: Verify Plan SHA-256 Hash
        MCP->>Target: Execute Remediation (e.g., K8s Rollout Undo)
        Target-->>MCP: Execution Status (200 OK)
        MCP->>DB: Record Immutable Audit Log
        MCP->>MCP: Release Redis Resource Lock
    end

    %% Verification & Post-Mortem
    rect rgb(250, 250, 255)
        Note over Graph, Target: Verification Phase
        Graph->>Target: Poll Health Checks & Golden Metrics
        Target-->>Graph: Latency < 100ms, Error Rate 0%
        Graph->>Graph: Verification Succeeded
        Graph->>DB: Save Post-Mortem & Incident Timeline
        Graph->>Slack: Notify #incidents (Incident Resolved in 42s)
    end
```

---

## 5. Component Breakdown & Directory Map

```
c:\Project\RISE\
├── apps\
│   ├── agents\                  # LangGraph Multi-Agent Engine
│   │   └── src\
│   │       ├── orchestrator\    # StateGraph definition & durable checkpointing
│   │       ├── nodes\           # ContextBuilder, Investigation, RCA, Impact, Execution, Verification
│   │       ├── engines\         # ActionPlanner, DecisionEngine, RiskEngine, PatchValidator
│   │       └── services\        # Telemetry, CMDB, Runbook resolver
│   ├── api\                     # FastAPI Ingestion & Control API
│   │   └── src\
│   │       ├── routers\         # webhooks, incidents, actions, policies, knowledge, reports
│   │       ├── deps\            # Cryptographic signature auth, DB sessions, rate limiting
│   │       └── middleware\      # OPA enforcement, correlation IDs, error handlers
│   └── dashboard\               # Next.js 15 Web Frontend
│       ├── app\                 # Incidents, Policies, Knowledge, Integrations, Reports, Login
│       ├── components\          # UI cards, Timeline, Diff viewer, Metric charts, Action triggers
│       └── lib\                 # API client, TypeScript definitions, state hooks
├── packages\
│   ├── rise-core\               # Shared Platform Kernel
│   │   ├── mcp_client\          # MCP Gateway, OPA evaluation, Redis lock manager
│   │   ├── knowledge_service\   # Qdrant/Chroma vector embeddings & semantic search
│   │   ├── llm_gateway\         # Multi-provider LLM abstraction (implemented: Groq, OpenAI, Gemini, Ollama; Claude/Bedrock NOT implemented)
│   │   ├── topology\            # Dependency graph & blast-radius mapper
│   │   ├── schemas\             # Pydantic schemas (Incidents, Actions, Alerts, Telemetry)
│   │   └── db\                  # SQLAlchemy ORM models, session providers, Alembic migrations
│   └── mcp-servers\             # Tool servers imported IN-PROCESS via sys.path (not isolated daemons — ADR-001)
│       ├── mcp-kubernetes\      # Pod restart, deployment rollback, scaling, configmap patch
│       ├── mcp-github\          # SIMULATION / TEST FIXTURE ONLY (ADR-004) — real PR writes go via apps/api/src/services/github_service.py
│       ├── mcp-aws\             # ECS update, Lambda rollback, ASG scaling
│       ├── mcp-slack\           # Block-kit interactive messaging & channel alerts
│       ├── mcp-observability\   # Read-through server (real Prometheus/Loki/Alertmanager; unreachable raises honestly)
│       └── mcp-knowledge\       # Read-only tenant-scoped Qdrant search server
├── policies\                    # Open Policy Agent (OPA) Guardrails
│   └── guardrails\rego\         # Rego rules (Allowed tools, risk thresholds, protected targets)
├── eval\                        # Reliability & Adversarial Evaluation Suite
│   ├── golden_dataset\          # 20 ground-truth production incidents
│   ├── adversarial_dataset\     # 10 prompt injection & unsafe action attack scenarios
│   └── run_eval.py              # Automated evaluation runner & certification harness
└── infra\                       # Deployment Configurations
    ├── docker-compose.yml       # Local full-stack runtime (Postgres, Redis, Qdrant, API, Dashboard)
    └── k8s\                     # Helm / Kubernetes deployment manifests
```

---

## 6. Security, Governance & Safety Guardrails

| Guardrail Layer | Implementation Mechanism | Enforced Behavior |
| :--- | :--- | :--- |
| **Ingress Cryptography** | HMAC-SHA256 / RSA-X509 | Rejects unauthorized webhook payloads with HTTP 401. |
| **Policy Enforcement (two layers, ADR-002)** | OPA/Rego **upstream in the Risk Engine** + a **static Python allow-list** at the MCP gateway (defense-in-depth, *not* OPA) | Risk Engine OPA evaluation gates the plan upstream; the gateway allow-list blocks non-allow-listed tools/arguments (e.g. `rm -rf`, `DROP DATABASE`, unapproved namespaces). |
| **Resource Concurrency Locking** | Redis distributed mutex with TTL | Prevents concurrent executions from colliding on the same resource (HTTP 409). Enforced by the MCP gateway for K8s/AWS tool dispatch (keyed on pod/service) **and** by the direct GitHub write path in `approve_action`, keyed on `{repo}:{target_file}` (ADR-004). |
| **Action Plan Hash Integrity** | SHA-256 Hash Matching | Rejects execution if an action plan payload was modified between approval and execution (HTTP 409 `ACTION_PLAN_CHANGED`). Enforced in the Execution Agent, re-verified in the MCP gateway, **and** applied to the direct GitHub write path in `approve_action` (ADR-004). |
| **Human-in-the-Loop (HITL)** | LangGraph Checkpoint Interrupt | Mandates human approval via Slack/Dashboard for any action with Risk Score $\ge 50$ or touching production. |
| **Automated Rollback** | Verification Engine with SLA thresholding | Immediately reverts changes if post-execution health metrics or error rates fail SLA. |
| **Audit Compliance** | Append-only Audit Trail | Records every actor, decision, parameter, and timestamp for SOC2/ISO27001 auditing. |
