# RISE WS-7 — Durable `stream:events` → Agent Graph Consumer

> **Planning only.** This document is a TDD implementation plan. It does not
> make source, migration, shared-wiring, or existing-plan changes.

**Date:** 2026-10-11  
**Workstream:** WS-7, Phase 2, P0  
**Depends on:** WS-0 project/incident schema being merged and its SQLite + Postgres/RLS gates passing  
**Blocks:** WS-6 end-to-end demo

## Goal

Turn the existing producer-only `stream:events` path into a durable,
at-least-once event-to-graph pipeline:

```text
signed webhook / security-log upload
    → tenant-resolved Incident + IncidentEvent
    → Redis stream:events
    → consumer group
    → tenant/project validation
    → one idempotent AgentRun
    → PostgreSQL-checkpointed LangGraph
    → XACK only after graph work is checkpointed
```

A worker crash must leave the entry pending, allow another worker to reclaim it,
and resume the same graph thread from `PostgresSaver`. A duplicate delivery must
not create a second `AgentRun` or a second remediation attempt. A permanently
invalid or repeatedly failing message must reach `stream:events:dlq` instead of
being retried forever.

Starting the graph automatically is an orchestration trigger only. It must not
introduce an autopilot switch, bypass the Risk Engine, bypass OPA fail-closed
behavior, skip the critical-risk or rollback guardrails, or invoke execution
without the graph's existing decision/approval route.

## Current-state findings

These facts are the baseline the implementation and tests must preserve or
deliberately change:

| Area | Current behavior | WS-7 consequence |
|---|---|---|
| Webhook producer | `apps/api/src/routers/webhooks.py` verifies the request, resolves a tenant through `IntegrationConfig`, runs the ingestion agent, writes `Incident` + `IncidentEvent` + audit, commits, then calls `publish_event`. | The producer already exists, but the envelope has no application event ID, schema version, or project ID. |
| Security-log producer | `apps/api/src/routers/ingest.py` follows the same DB-then-publish pattern for JWT-scoped uploads. | The consumer contract must cover this producer too, or explicitly exclude it and test that exclusion. |
| Redis helper | `apps/api/src/services/ingestion/dlq.py` writes `stream:events` fields `incident_id`, `tenant_id`, `source`, `event_type`, `resource_id`, `severity_hint`, and `timestamp`. `xadd` failures are logged and swallowed. | Add a stable event identity and define failure semantics. A successful HTTP response currently does not prove that Redis accepted the event. |
| Redis client | `apps/api/src/deps/redis.py` owns a synchronous pooled client for request dependencies. | A lifespan worker needs a dedicated long-lived client or an explicitly owned pool; it must not close a request dependency while another request is using it. |
| Graph construction | `apps/agents/src/orchestrator/graph.py::create_orchestrator_graph()` uses the supplied checkpointer, otherwise `MemorySaver`. `run_incident()` creates an `AgentRun`, compiles the graph, and invokes it with `thread_id=agent_run_id`. | The consumer must pass an explicit `PostgresSaver`; it must never reach the default `MemorySaver` path. Resume behavior needs a stable run/thread identity. |
| Existing graph worker | `apps/agents/src/__main__.py` compiles a default graph at import and only serves liveness; it does not consume Redis work. | Do not mistake graph compilation/liveness for a worker. If the agents image is made a dedicated worker, its startup path must build the durable checkpointer first. |
| `AgentRun` | `packages/rise-core/db/models.py` has `id`, `tenant_id`, `incident_id`, `trigger_type`, `status`, `started_at`, and `completed_at`; it has no event identity, project ID, or uniqueness constraint. `_create_agent_run_record()` catches all errors and `_update_agent_run_status()` sets `completed_at` for every status. | Durable event idempotency cannot rely on an in-memory set or the current best-effort insert. Add a persisted event binding and correct lifecycle updates. |
| `Incident` / project | `Incident` has a nullable `project_id` with a tenant+project composite FK in the WS-0 model/migration. Migration `0009` creates visible `Legacy` projects for existing rows. New webhook incidents currently do not set `project_id`; `IntegrationConfig` is tenant-scoped and has no project field. | Resolve and validate project explicitly. Never silently choose a tenant, a project by name, or `Legacy` for a new event. Missing project mapping is a permanent routing error until the producer contract is completed. |
| DLQ | `send_to_dlq()` stores base64 raw bytes and catches its own Redis errors. It is currently used for malformed webhook/LLM input and is best-effort. | Consumer poison handling needs a strict success result: do not XACK a poison entry if the DLQ write failed. Preserve the existing admin/unredacted-payload warning. |
| API lifespan | `apps/api/src/main.py::_lifespan()` skips all background work in `test`/`ci`, otherwise starts only the GitHub monitor and cancels it at shutdown. | Register one owned consumer task in the shared lifespan, with deterministic startup/shutdown and no test/CI task. |
| Existing auto-run flag | The webhook path checks `AUTO_RUN_AGENT_GRAPH=1` outside `test`/`ci` and launches `run_incident()` directly in a background thread, without a durable checkpointer. | Remove the direct invocation. The flag may enable the stream consumer, never direct graph execution from a request. |
| Tests | Webhook tests use SQLite, a `MagicMock` Redis, and mocked ingestion; graph tests use `MemorySaver` for unit routing and have one Postgres checkpoint integration test. Redis integration coverage currently tests locks only. | Add focused consumer unit tests, producer/wiring tests, live Redis/Postgres integration, and a real kill-worker/reclaim test. Keep existing MemorySaver tests for graph logic/evaluation only. |

## Non-negotiable safety and delivery invariants

1. **At-least-once delivery.** Reading or claiming an entry never acknowledges
   it. `XACK` occurs only after either:
   - the graph call returns with its state durably checkpointed, including a
     deliberate `await_human` pause; or
   - a permanent poison event has been written successfully to the DLQ.
2. **No acknowledgement on graph failure.** A transient DB, LLM, graph, or
   checkpointer failure leaves the entry pending for retry/reclaim.
3. **Bounded poison handling.** Permanent envelope/reference failures go to the
   DLQ without an infinite retry loop. Transient failures are retried only up
   to a configured delivery limit, then go to the DLQ. The main stream entry
   may remain for retention/forensics; it must no longer be pending after a
   successful DLQ write and XACK.
4. **Durable event idempotency.** The same logical `event_id` maps to at most
   one stream-triggered `AgentRun` per tenant. Redis transport IDs are used for
   acknowledgement/reclaim, not as a substitute for the application event ID.
5. **Stable graph thread.** A redelivery of an event uses the persisted
   `AgentRun.id` as the LangGraph `thread_id`, so it resumes the existing
   checkpoint rather than opening a new run.
6. **Tenant isolation.** The consumer validates `tenant_id` from the event
   against the `Incident`, `IncidentEvent`, `AgentRun`, and `Project` rows. It
   uses `tenant_session()` and explicit tenant predicates. There is no default
   tenant and no UUID/name fallback.
7. **Project isolation.** A project must belong to the event's tenant and match
   the incident's project relationship. A missing or contradictory project is
   routed to the DLQ; it is not mapped to `Legacy` implicitly.
8. **Postgres checkpoints in the consumer path.** A consumer constructed for
   any enabled runtime receives a `PostgresSaver` backed by a live PostgreSQL
   pool. It must fail startup rather than fall back to SQLite or `MemorySaver`.
   `MemorySaver` remains valid only for direct local/test graph tests that do
   not claim to certify worker durability.
9. **No auto-execute regression.** `AUTO_RUN_AGENT_GRAPH` starts event-driven
   analysis. It does not mean “approve all plans,” does not create a policy,
   and does not call MCP tools directly. Existing `RiskPolicy`, real OPA
   evaluation, critical-risk approval, missing-rollback approval, confidence
   guardrails, approval anchoring, plan-hash checks, resource locks, and audit
   behavior remain authoritative.

## Proposed event contract

### Canonical IDs

Use the already-persisted `IncidentEvent.id` as the application event ID. The
producer has this UUID after `db.flush()` and before commit, so a retry or
repair publish can reuse the same identity. The Redis stream entry ID returned
by `XADD` is a separate **transport ID** used for `XACK`, pending lookup, and
reclaim.

Do not silently use the Redis transport ID as `event_id` when the field is
missing. That would make republishing one logical `IncidentEvent` look like a
new event and could start a second graph run.

### Version-1 fields

The producer should publish the following string-valued Redis fields:

```text
event_id       = IncidentEvent.id, UUID string; required
schema_version = "1"; required
tenant_id      = Incident.tenant_id, UUID string; required
incident_id    = Incident.id, UUID string; required
project_id     = Incident.project_id when assigned; optional on the wire only
source         = normalized source; required
event_type     = normalized event type; required
resource_id    = normalized resource; required
severity_hint  = normalized severity; required
created_at     = UTC ISO-8601 timestamp; required
```

`project_id` may be absent only for compatibility with the current producer;
consumer resolution must still end with a validated non-null project before it
starts the graph. The producer contract should become project-complete before
the end-to-end demo is declared ready.

`publish_event()` should return the Redis transport ID (and log both IDs) so
tests and operational metrics can correlate an `IncidentEvent` to its stream
entry. It should receive `event_id` and `project_id` explicitly rather than
reconstructing either from untrusted request data.

## Consumer design

### Consumer group and lifecycle

Create a reusable `EventConsumer` in:

```text
apps/agents/src/workers/event_consumer.py
```

The class should expose small injectable seams for tests, while the production
constructor owns:

- a synchronous Redis client/pool;
- the stream name (`EVENTS_REDIS_STREAM`, default `stream:events`);
- the group name (default `rise-agent-graph`);
- a unique consumer name (explicit env value, otherwise hostname + process
  identity, never a fixed name shared by all replicas);
- a `PostgresSaver` and its PostgreSQL connection pool;
- the compiled graph or a graph-runner adapter;
- delivery/reclaim/backoff settings; and
- a stop event for orderly lifespan shutdown.

`ensure_group()` must issue the equivalent of:

```text
XGROUP CREATE stream:events rise-agent-graph <configured-start-id> MKSTREAM
```

It may ignore only the Redis `BUSYGROUP` error. Other Redis errors fail startup.
For a first deployment, use `0-0` by default so already-published entries are
not silently abandoned; allow an operator to choose `$` only when intentionally
skipping historical entries. Document the choice in startup logs.

The main loop should:

1. ensure the group once;
2. reclaim pending entries with `XAUTOCLAIM` at a configured minimum idle time;
3. read new entries using `XREADGROUP ... GROUP <group> <consumer> ... >`;
4. process each entry independently; and
5. continue until the stop event is set.

Use bounded Redis blocking intervals so shutdown can observe the stop event.
Do not use `XREAD` without a group, and do not acknowledge in the read/claim
helper.

### Pending reclaim

Use `XAUTOCLAIM` on Redis 7 (the repository's Docker configuration) with a
cursor that is persisted for the duration of a reclaim sweep. Normalize the
redis-py return shape, including deleted IDs, rather than depending on one
client-version tuple shape. A sweep must eventually cover all pending ranges;
after the cursor returns to `0-0`, start a new sweep after the configured
interval.

The reclaim idle threshold must exceed the expected single graph processing
lease, or the worker must renew an explicit event-processing lease. Otherwise a
slow but healthy graph can be claimed concurrently by another worker. The
implementation must choose and test one of these protections; a static,
shorter-than-graph `min_idle_ms` is not acceptable.

For each reclaimed entry, obtain the current delivery count using `XPENDING`
or an equivalent normalized adapter. Delivery count is part of poison policy
and must be included in logs/DLQ records.

### Per-entry processing order

`process_entry(stream_id, fields, delivery_count)` should implement this order:

1. Decode bytes/strings and validate the versioned envelope. Missing/invalid
   `event_id`, UUIDs, required source fields, or unsupported schema versions are
   permanent `invalid_event_envelope` failures.
2. Resolve and validate the tenant, incident event, incident, and project
   inside one tenant-scoped database boundary (algorithm below).
3. Acquire the durable event/run idempotency decision. Do not invoke the graph
   before this decision is committed.
4. If the event is already terminally processed, do no graph work and XACK the
   duplicate. If it has a durable non-terminal checkpoint, resume the existing
   thread according to the graph resume rules below.
5. Invoke the graph with the explicit `PostgresSaver` and stable
   `AgentRun.id`/thread ID.
6. Persist the resulting `AgentRun` status/checkpoint outcome. Treat a durable
   `await_human` pause as successfully processed; the graph is waiting for a
   human, not lost.
7. Only now call `XACK stream group stream_id`.

The graph runner and database status update must be part of the same observable
success contract. If either fails, do not XACK.

### Tenant and project resolution

The event's tenant ID is a routing assertion copied from the server-side
producer, not permission to trust arbitrary stream content. Resolve as follows:

1. Parse `tenant_id`, `incident_id`, and `event_id` as UUIDs. Reject malformed
   values to the DLQ.
2. Enter `tenant_session(tenant_id)`.
3. Load `IncidentEvent` by `id=event_id`, `tenant_id=tenant_id`, and
   `incident_id=incident_id`. This proves that the stream event corresponds to a
   persisted event row rather than a fabricated Redis entry.
4. Load `Incident` by both `id=incident_id` and `tenant_id=tenant_id`.
5. Resolve the project in this order:
   - if the envelope has `project_id`, parse it and require it to equal the
     incident's `project_id`;
   - otherwise use the incident's `project_id`;
   - if the incident remains unscoped, an explicitly documented service-level
     resolution may use `affected_service_id` + `tenant_id` and its
     `Service.project_id`;
   - if no project is found, classify `project_unresolved` as a permanent
     routing failure.
6. Load `Project` by `id=project_id` and `tenant_id=tenant_id`; reject a
   cross-tenant or missing project.
7. Pass the validated `tenant_id`, `project_id`, `incident_id`, and event data
   into the graph state. Persist the same project context on the stream-created
   `AgentRun` if the model slice below is accepted.

There is no fallback to a sentinel tenant, a project selected by name, or the
WS-0 `Legacy` project. The webhook's existing `IntegrationConfig` lookup remains
the source of tenant identity; the consumer does not redo it using raw payload
fields.

### Durable AgentRun idempotency

The current `AgentRun` schema cannot prove that a stream event has already
started a run. Add an additive model/migration slice owned by the integrator:

- `AgentRun.event_id: Optional[str]`, nullable for existing/manual rows and
  required for `trigger_type="stream_event"` rows;
- a unique composite constraint/index on `(tenant_id, event_id)` (PostgreSQL
  nullable semantics allow legacy rows with no event ID);
- `AgentRun.project_id: Optional[UUID]` with the same tenant+project composite
  FK convention as WS-0, if the project context is part of the run record;
- an index supporting `(tenant_id, incident_id, started_at)` if the existing
  query plan does not already provide it.

The migration must keep one Alembic head and survive the repository's SQLite
compile-down. Do not retrofit a uniqueness constraint onto existing NULL event
IDs as if they were stream events.

The run-claim transaction should be explicit:

- insert one `AgentRun` with `trigger_type="stream_event"`, `status="running"`,
  the validated tenant/incident/project, and `event_id`;
- on the unique conflict, load the existing row and classify it rather than
  swallowing an arbitrary database exception;
- terminal statuses (`completed`, `escalated`, `manual_handoff`) are duplicate
  deliveries and need no graph invocation;
- a durable `awaiting_approval`/non-terminal row is the same run and must not
  create another row or another execution plan;
- no broad `except Exception: log and continue` is permitted around this
  decision.

Correct the existing status helper while making this change: `completed_at`
must be set only for terminal statuses. A pause or transient failure remains
open and queryable.

### Graph compilation, resume, and checkpointer selection

Keep `create_orchestrator_graph(checkpointer=None)` usable for existing isolated
unit/evaluation tests, but add a distinct durable construction path. The
consumer path must:

1. create a `psycopg_pool.ConnectionPool` from the configured PostgreSQL URL;
2. fail startup if the URL is absent, non-PostgreSQL, or unreachable in an
   enabled deployed runtime;
3. construct `PostgresSaver(pool)` and call `setup()` once before claiming work;
4. compile the graph with that saver explicitly; and
5. close the pool only after the consumer loop has stopped and no graph call is
   still using it.

Do not pass `None` to the graph factory from the consumer. Do not import a
module-level default graph that silently carries a `MemorySaver`. A defensive
consumer factory test should reject a `MemorySaver`/missing checkpointer with a
clear durable-checkpointer error.

Extend the graph-run boundary so it can receive the already-claimed
`AgentRun.id`, `project_id`, the durable graph, and a resume decision. The
initial state should include `project_id` as a declared `AgentState` channel.
Use `thread_id=str(agent_run.id)` consistently.

On a redelivery, inspect the durable thread state before invoking:

- no checkpoint: invoke with the initial event state;
- checkpoint at an unfinished node: resume from the latest checkpoint using
  the graph's supported `invoke(None, config)`/resume semantics;
- checkpoint at `await_human`: do not restart analysis or execute; leave the
  run awaiting the existing approval/resume path and acknowledge because the
  checkpoint is durable;
- terminal checkpoint: no-op and acknowledge.

The exact LangGraph snapshot predicate must be covered by a test rather than
inferred from `AgentRun.status` alone. The current `run_incident()` always
creates a fresh run and invokes an initial state, so it cannot be used unchanged
for crash recovery.

### Poison and DLQ handling

Reuse `apps/api/src/services/ingestion/dlq.py`, but add a strict consumer-facing
operation or strict mode that returns success/raises on an `XADD` failure. Do
not weaken the existing webhook compatibility tests accidentally.

Consumer DLQ entries must include enough normalized metadata for an operator to
repair or replay an event:

```text
source, event_id, transport_id, tenant_id, incident_id, project_id,
delivery_count, reason, error, timestamp, serialized_event
```

Use `send_to_dlq()`'s existing stream (`stream:events:dlq`) and access-control
warning. `serialized_event` may be the normalized envelope; do not fetch and
copy an unredacted `IncidentEvent.raw_payload` merely to construct a consumer
error unless the operational policy explicitly requires it.

Classify failures:

- **Permanent:** malformed envelope, unsupported version, event row missing,
  tenant mismatch, incident mismatch, project missing/mismatch. Write DLQ,
  require strict success, then XACK once.
- **Transient:** Redis read/claim error, database connection error, temporary
  checkpointer error, provider/LLM error, or graph exception that may succeed on
  retry. Leave pending and apply bounded backoff.
- **Poison after retries:** when `delivery_count >= MAX_EVENT_DELIVERIES`, write
  DLQ with the final exception and only then XACK. If the DLQ write fails, leave
  the entry pending and alert/log loudly; never claim it was handled.

Do not use `XDEL` as a substitute for XACK. Retention/deletion is a separate
operational policy.

## Exact shared lifespan and wiring request

The WS-7 builder should create the consumer module and its tests, but should not
silently edit the shared application bootstrap. The integrator must make the
following coordinated changes after the new consumer API is reviewed.

### `apps/api/src/routers/webhooks.py`

1. Keep the existing order: signature verification → tenant resolution →
   ingestion schema validation → DB rows/audit commit → event publish.
2. Pass `event_row.id` and the validated `incident.project_id` into
   `publish_event()`.
3. Remove the block that imports `run_incident` and launches
   `asyncio.create_task(asyncio.to_thread(...))` when `AUTO_RUN_AGENT_GRAPH=1`.
4. `AUTO_RUN_AGENT_GRAPH` must not be read by the request handler after this
   change. A webhook request publishes; the consumer decides when to run.

Apply the equivalent event-ID/project-field producer change to
`apps/api/src/routers/ingest.py` for security-log events, or document a tested
reason why that producer is not part of WS-7.

### `apps/api/src/services/ingestion/dlq.py`

Expose the strict consumer DLQ operation and extend `publish_event()`'s typed
arguments/return value. Preserve the existing stream names and webhook tests.
Do not make consumer poison handling depend on a helper that swallows an
`XADD` failure.

### `apps/agents/src/orchestrator/graph.py` and shared models

Integrate the durable run claim/resume API, `project_id` state channel, corrected
AgentRun lifecycle, and the event/project persistence migration. Keep the
default MemorySaver factory for direct unit/evaluation callers only; no enabled
event consumer may use it.

### `apps/api/src/main.py::_lifespan()`

Use this exact registration contract:

1. Normalize `ENVIRONMENT` once. In `test` and `ci`, do not instantiate,
   import, connect, or schedule the event consumer even if
   `AUTO_RUN_AGENT_GRAPH=1`. Existing tests must remain free of background
   Redis/Postgres work.
2. Outside `test`/`ci`, read `AUTO_RUN_AGENT_GRAPH` as a **consumer enable
   switch only**. The default remains disabled (`"0"`). There is no
   `AUTOPILOT_ENABLED` flag and this switch must not be documented as one.
3. When enabled, call an injectable `build_event_consumer_from_environment()`
   (or the reviewed equivalent) once before yielding. That factory must create
   the Redis group, PostgreSQL pool, `PostgresSaver`, and durable graph, and
   fail startup if required dependencies are unavailable.
4. Start exactly one owned task, for example
   `asyncio.create_task(asyncio.to_thread(consumer.run_forever))`, and retain
   the consumer object plus task handle in the lifespan scope. The consumer's
   Redis/Postgres resources are not request dependencies.
5. Preserve the existing GitHub monitor task and its cancellation behavior.
   Add the event consumer to the same explicit startup/shutdown ownership list;
   do not hide it in a module-level task or a request handler.
6. On shutdown, signal `consumer.stop()`, wait for the bounded Redis block to
   return, await the task with the configured shutdown timeout, then close the
   consumer/checkpointer/pool. Cancel only after the graceful stop attempt.
   Log group, consumer name, and shutdown outcome.
7. If consumer construction or durable checkpointer setup fails during startup,
   raise the error in non-test environments. Do not start a half-configured
   API that accepts events nobody can consume.

If production uses a separate `apps/agents` worker deployment rather than API
lifespan ownership, keep this same consumer class and lifecycle contract, set
the API flag to `0`, and make the dedicated worker entrypoint the explicit
owner. Do not run an additional direct `run_incident()` path in either mode.

## TDD implementation sequence

Each step starts with a failing test, then the smallest implementation that
makes it pass, followed by the focused test command. The sequence is ordered to
make delivery and safety behavior executable before wiring it into the app.

### 1. Lock the event envelope and producer contract

**Tests first**

Add focused tests (in the existing webhook/ingest test modules or a new producer
test module) that:

- create a valid `IncidentEvent` row and assert `publish_event()` sends
  `event_id`, `schema_version`, tenant, incident, source, and project fields;
- assert the `event_id` equals the persisted `IncidentEvent.id`, not the
  request's raw payload and not an arbitrary generated value;
- assert the returned transport ID is captured/loggable;
- exercise Alertmanager and one other webhook source;
- exercise security-log publishing if it remains in scope; and
- set `AUTO_RUN_AGENT_GRAPH=1`, patch `run_incident`, submit a webhook, and
  assert the request never calls `run_incident` directly.

Expected initial failures: missing `event_id`/schema fields, producer signature
mismatch, and the existing direct auto-run call being observed.

Then make the producer changes and run:

```text
poetry run pytest apps/api/tests/test_webhooks_ingestion.py -q
poetry run pytest tests/test_ingest_security_log.py -q
```

The producer tests must also pin the chosen behavior for `XADD` failure. The
current helper swallows it after the database commit; do not leave this
unexamined while calling the path durable.

### 2. Add persisted run/event idempotency

**Tests first**

Create tests against the SQLite-compatible metadata fixture that assert:

- two `AgentRun` rows with the same `(tenant_id, event_id)` cannot both commit;
- two tenants may use the same event string only if the selected contract
  intentionally permits it, while a cross-tenant event cannot bind to the
  other tenant's incident;
- legacy/manual `AgentRun` rows with `event_id=None` still load;
- stream-triggered rows retain project and tenant identity; and
- `completed_at` remains null for `running`/`awaiting_approval` and is set for
  terminal statuses.

Add the model/migration slice, keeping the single Alembic head and SQLite
compile-down. Then run:

```text
poetry run pytest packages/rise-core/tests -q
poetry run pytest tests/test_database.py -q
poetry run pytest tests/test_migration_single_head.py -q
```

The implementation must replace the current broad exception swallowing around
AgentRun creation with an explicit insert-or-load result.

### 3. Build the consumer loop around fake Redis

Create `apps/agents/tests/test_event_consumer.py` before the production loop.
The fake Redis should record commands and model pending entries; it must not
make assertions merely on method call count when ordering matters.

Required tests:

```text
test_ensure_group_creates_stream_and_ignores_only_busygroup
test_group_creation_failure_fails_startup
test_new_entries_are_read_with_consumer_group_and_greater_than_cursor
test_xack_is_not_called_until_graph_runner_returns
test_graph_exception_leaves_entry_pending_and_unacked
test_ack_is_called_once_after_successful_graph_processing
```

Use a blocking fake runner in `test_xack_is_not_called_until...` so the test
observes the pre-completion state. The assertion must be temporal, not just a
final `xack.called` assertion.

Implement the loop with injected Redis, runner, clock, and settings seams.
Keep the consumer independent of FastAPI so it can run in a dedicated worker.

### 4. Test pending reclaim and bounded poison handling

Add tests for:

```text
test_xautoclaim_reclaimed_entry_is_processed_and_acked_after_success
test_reclaim_cursor_covers_multiple_batches
test_reclaimed_slow_entry_is_not_double_processed_while_lease_is_live
test_invalid_envelope_goes_to_dlq_and_then_is_acked
test_cross_tenant_or_missing_project_goes_to_dlq_without_graph_call
test_transient_failure_is_retried_without_ack
test_delivery_limit_routes_transient_failure_to_dlq_then_acks
test_dlq_failure_prevents_ack_and_leaves_entry_pending
test_dlq_record_contains_event_and_transport_identity
```

The fake must return `XPENDING` delivery counts so the poison threshold is
tested, not hardcoded. Verify that a normal graph exception does not call either
`XACK` or `XDEL` before the retry threshold. Verify that a strict DLQ failure
also does not acknowledge the entry.

Run:

```text
poetry run pytest apps/agents/tests/test_event_consumer.py -q
```

### 5. Test tenant/project resolution before graph invocation

Use the repository's SQLite test database pattern and seed two tenants,
projects, incidents, and `IncidentEvent` rows. Add tests that prove:

- the matching tenant/project reaches the runner with all four IDs;
- a valid UUID event pointing to another tenant's incident is rejected;
- a project from another tenant is rejected even when the project ID is present
  in the envelope;
- an envelope project that contradicts `Incident.project_id` is rejected;
- a missing project is not silently mapped to `Legacy` or another project; and
- a missing `IncidentEvent` row is not treated as a new event.

The graph runner must not be called for any failed relationship check. These
tests should use explicit `tenant_id` predicates in the repository/query seam,
not rely on SQLite to simulate Postgres RLS.

### 6. Test explicit PostgresSaver construction and graph resume

Unit-test the construction boundary with injected factories:

```text
test_consumer_requires_postgres_checkpointer
test_consumer_does_not_default_to_memorysaver
test_postgres_checkpointer_setup_runs_before_stream_claims
test_checkpointer_setup_failure_prevents_consumer_start
```

Keep `apps/agents/tests/test_graph.py`'s `MemorySaver` routing tests as unit
tests, but label any test that claims restart durability `integration`.

Add/extend a live Postgres checkpointer test that:

1. creates a graph with `PostgresSaver` and a unique thread ID;
2. drives a deterministic graph to `await_human` after at least one checkpoint;
3. closes that graph/pool, creates a second graph/pool;
4. reads the same thread state; and
5. resumes it with the test approval input without losing prior event/project
   state.

No LLM, OPA, GitHub, or MCP network call belongs in this checkpoint test; use
the existing offline/injected node boundaries and a deterministic graph fixture.

### 7. Test AgentRun idempotency and graph resume together

Add consumer tests that use a fake durable run repository plus a checkpointed
runner:

```text
test_duplicate_event_id_creates_one_agent_run_and_runs_once
test_redelivery_of_terminal_run_only_acks
test_redelivery_of_checkpointed_nonterminal_run_reuses_thread
test_redelivery_at_await_human_does_not_start_execution
test_different_event_ids_for_one_incident_have_explicit_reinvestigation_semantics
```

The last test prevents the idempotency key from accidentally collapsing all
future events for an incident. WS-7 should deduplicate the same event ID; it
must not silently turn a deliberately new event into a no-op.

### 8. Add the no-auto-execute regression tests

Add tests at both boundaries:

- With `AUTO_RUN_AGENT_GRAPH=1`, webhook ingestion calls the producer only; it
  does not call `run_incident`, the graph's `node_execute`, an MCP gateway, or a
  tool server directly.
- A consumer-triggered graph whose deterministic decision is critical, missing
  rollback, low confidence, or OPA-unavailable reaches the existing approval or
  escalation route. Assert no external execution call occurs before approval.
- A low/medium action is auto-executable only when the existing scoped
  `RiskPolicy` and Risk Engine semantics permit it; the new consumer must not
  manufacture such a policy or change the existing guardrails.
- A graph paused at `await_human` is acknowledged only because its checkpoint
  is durable; it is not marked as completed and no action tool is called.

Run the relevant existing safety suites as well:

```text
poetry run pytest tests/test_safety_invariants_regression.py -q
poetry run pytest apps/api/tests/test_phase1_execution_boundaries.py -q
poetry run pytest apps/agents/tests/test_orchestrator_approval_anchor.py -q
```

### 9. Test the shared FastAPI lifespan contract

Create an integrator-owned API test (for example,
`apps/api/tests/test_event_consumer_lifespan.py`) with a fake consumer factory
and fake GitHub monitor. Exercise the lifespan context directly and assert:

```text
test_test_environment_never_starts_consumer_even_when_flag_is_one
test_ci_environment_never_starts_consumer_even_when_flag_is_one
test_flag_zero_keeps_api_producer_only
test_flag_one_starts_exactly_one_consumer_task
test_lifespan_stop_signals_consumer_before_closing_resources
test_consumer_startup_failure_fails_lifespan
```

The test must prove that the event consumer and GitHub monitor each shut down
without cancelling the other incorrectly. It must not require a live Redis or
Postgres service.

### 10. Live Redis/Postgres integration: alert to AgentRun

Add a marked integration test, preferably under
`tests/integration/test_event_consumer.py`, using isolated stream/group names
and the repository's live-service conventions (`RISE_INTEGRATION_REDIS_URL` and
an explicitly selected Postgres URL). Skip with a clear reason when services
are unavailable.

The test should:

1. apply the current migrations to a disposable Postgres database;
2. seed tenant, project, integration configuration, and an Alertmanager
   signing secret;
3. post a signed Alertmanager payload through the real webhook route with only
   the ingestion LLM boundary mocked/deterministic;
4. assert one `Incident`, one `IncidentEvent`, and one stream entry with the
   expected event ID;
5. run one consumer iteration using a deterministic graph boundary and the
   real `PostgresSaver`/Redis group;
6. assert one `AgentRun` exists, its tenant/project are correct, and its status
   advances; and
7. redeliver/retry the same entry and assert no second run is inserted.

This test is not an RCA-accuracy result. It certifies producer/consumer wiring,
persistence, and idempotency only.

### 11. Kill-worker-mid-run integration test

This is a required release test, not a mocked deletion of a Python object.
Implement a deterministic worker fixture/process that:

1. uses the real Redis stream group and real Postgres checkpointer;
2. claims one event and creates the one `AgentRun` row;
3. completes a graph node that writes a checkpoint containing a unique marker;
4. blocks after that checkpoint and before the consumer calls `XACK`;
5. is terminated as a worker process (the test may use a barrier and
   `terminate`/`SIGKILL` as appropriate);
6. waits past the configured reclaim idle threshold;
7. starts a second consumer with a different consumer name, which
   `XAUTOCLAIM`s the pending entry; and
8. resumes the same thread and reaches a deterministic terminal/paused result.

Assertions:

- the first worker never acknowledged before the kill;
- the pending entry is reclaimed by the second worker and is no longer pending
  after successful processing;
- exactly one stream-triggered `AgentRun` exists for the event ID;
- the second worker observes the pre-kill checkpoint marker;
- the pre-checkpoint graph node is not rerun as if this were a new run (record a
  durable node marker/counter to prove this); and
- no duplicate remediation/action row or external tool invocation is created.

Use a unique stream/group/database namespace per test and clean it up in a
`finally` block. Mark it `integration`; it must be included explicitly in the
release command because the default pytest configuration deselects integration
tests.

### 12. Final gates and operational evidence

After implementation, run the focused tests, then the normal gates:

```text
poetry run pytest apps/agents/tests/test_event_consumer.py -q
poetry run pytest apps/api/tests/test_webhooks_ingestion.py -q
poetry run pytest apps/api/tests/test_event_consumer_lifespan.py -q
poetry run pytest tests/integration/test_event_consumer.py -m integration -q
poetry run pytest -q
poetry run ruff check apps/agents apps/api packages/rise-core
```

Record operational evidence for stream/group name, consumer name, pending
count, delivery/retry count, DLQ count, and checkpoint age. A worker health
signal should distinguish “process is alive” from “consumer is connected and
claiming work.” Do not report the pipeline as durable from unit tests alone.

## File ownership and integration boundaries

### WS-7 implementation-owned additions

- `apps/agents/src/workers/__init__.py` if needed for package discovery;
- `apps/agents/src/workers/event_consumer.py`;
- `apps/agents/tests/test_event_consumer.py`;
- focused integration test file under `tests/integration/` if the repository
  owner approves it.

### Integrator-owned shared changes

These are intentionally listed, not edited by a parallel WS-7 builder:

- `apps/api/src/main.py` lifespan registration and shutdown ownership;
- `apps/api/src/routers/webhooks.py` direct-auto-run removal and producer call;
- `apps/api/src/routers/ingest.py` producer call if security-log events are in
  scope;
- `apps/api/src/services/ingestion/dlq.py` strict consumer DLQ API;
- `apps/agents/src/orchestrator/graph.py` durable graph/run/resume seam;
- `packages/rise-core/db/models.py` AgentRun event/project fields;
- one new Alembic revision after the current WS-0 head, if the model slice is
  accepted; and
- `apps/agents/src/__main__.py`/deployment entrypoint if a dedicated worker,
  rather than API lifespan, owns production consumption.

The integrator must merge these changes as one reviewed call-path change and
run the producer, consumer, graph safety, migration, and lifespan tests before
declaring WS-7 complete.

## Acceptance criteria

- A signed Alertmanager/webhook event is tenant-resolved, persisted, and
  published with a stable application event ID.
- A consumer group reads it and invokes the graph without a manual trigger.
- `XACK` is absent before graph/checkpoint success and present exactly once
  afterward.
- A pending entry is reclaimed after a worker crash and resumes from
  `PostgresSaver` rather than starting a fresh run.
- A duplicate event ID creates no second `AgentRun` and no second remediation
  attempt.
- Tenant/project mismatches, missing event rows, and unresolved projects never
  reach the graph and are visible in the DLQ.
- Transient failures retry with a finite delivery limit; poison events reach
  `stream:events:dlq`, and a DLQ write failure prevents acknowledgement.
- The consumer refuses `MemorySaver`/SQLite fallback on its enabled durable
  path.
- `AUTO_RUN_AGENT_GRAPH` controls only consumer startup. Existing policy,
  approval, OPA, rollback, plan-hash, lock, audit, and execution safety gates
  remain intact.
- Test/CI application lifespans start no consumer, and non-test shutdown closes
  the consumer resources cleanly.
- Unit, integration, and kill-worker tests pass with their exact commands
  recorded; no claim of durability is based only on a mocked worker.

## Unresolved facts to settle before implementation

1. **Project mapping for new webhook incidents.** The current webhook producer
   creates `Incident` without `project_id`, and `IntegrationConfig` has no
   project relation. Decide whether WS-1 supplies a project-aware integration,
   the webhook payload is mapped through a reviewed project key, or the producer
   is changed to require a project. Until then, the safe behavior is
   `project_unresolved` → DLQ, not a `Legacy` fallback.
2. **DB commit → Redis XADD atomicity.** The current path commits the incident
   before `XADD`, and `publish_event()` swallows Redis errors. Decide whether
   WS-7 adds an outbox/published marker and repair loop, or defines a bounded
   retry/republish contract. A durable consumer cannot repair an event that was
   never successfully published.
3. **Worker ownership in deployed environments.** The program plan asks for
   shared API lifespan wiring, while the current agents image is liveness-only.
   Decide whether API replicas, a dedicated agents worker, or both own the
   consumer. The class/lifecycle contract must remain one implementation and
   must not create duplicate direct graph paths.
4. **LangGraph approval resume integration.** `PostgresSaver` can preserve an
   `await_human` checkpoint, but the current source search does not show a
   production API path that resumes that thread after approval. Confirm the
   existing approval endpoint's resume contract or assign the resume callback as
   a follow-up before claiming paused incidents are fully operational.
5. **AgentRun schema naming/status contract.** Confirm `event_id` versus
   `source_event_id`, whether `project_id` belongs on `AgentRun`, and whether
   `awaiting_approval` is a persisted status or derived from the checkpoint.
   Do this before creating the single migration so API/dashboard consumers use
   one vocabulary.
6. **Pre-existing stream entries.** Entries currently in `stream:events` lack
   the proposed `event_id`/`schema_version`/project fields. Choose whether the
   first group creation drains them into a compatibility parser or routes them
   to the DLQ as invalid version-0 entries; do not silently treat their Redis
   IDs as application event IDs.
7. **PostgresSaver setup ownership.** Confirm whether checkpoint tables are
   provisioned by application startup (`PostgresSaver.setup()`) or by a release
   migration/job, and ensure the restricted application role has exactly the
   required privileges. Startup must fail closed if setup cannot complete.
8. **WS-0 merge state.** The working tree contains the WS-0 project model and
   migrations, but the workstream plan requires their merge and Postgres/RLS
   verification before WS-7 implementation starts. Do not build against an
   unmerged or changing project contract.
