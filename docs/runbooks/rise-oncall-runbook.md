# RISE On-Call Runbook — System Diagnostics & Emergency Procedures

## 1. Scope & Purpose
This runbook covers operational procedures when **RISE itself is misbehaving, degraded, or down** (e.g. LLM Gateway failures, queue backup, worker crashes, OPA policy unreachability).

## 2. Emergency Emergency-Disable / Policy Kill-Switch
If RISE's Execution Agent is taking unintended automated actions or misbehaving:

### Instant Emergency Lock Down (Revert to 100% Shadow Mode)
Run the emergency policy deactivation API command or script:
```bash
# Deactivate all auto-approval policies via Admin API
curl -X DELETE http://api.rise.internal/policies/pol-001 -H "Authorization: Bearer $ADMIN_JWT"

# Alternatively, set active=false on the policy row
curl -X PUT http://api.rise.internal/policies/pol-001 -H "Authorization: Bearer $ADMIN_JWT" -H "Content-Type: application/json" -d '{"requires_approval": true}'
```
This immediately forces `requires_approval = True` for ALL actions system-wide.

## 3. High Queue Depth / Stuck Agent Pipeline

The durable graph consumer reads Redis `stream:events` in its own Deployment,
`rise-api-worker` (`python -m apps.agents.src.workers.run_worker`). The API sets
`EVENT_CONSUMER_ENABLED=0` when that worker is deployed, so only the worker
should own the `rise-graph-workers` consumer group.

1. Worker health + backlog (Prometheus): `rise_worker_up`,
   `rise_events_stream_pending`, `rise_events_stream_length`. Alerts
   `RiseGraphWorkerDown`, `RiseEventsStreamPendingHigh`, `RiseEventsStreamBacklog`.
2. Worker logs: `kubectl -n rise-prod logs deployment/rise-api-worker --tail=200`
   Look for `PostgresSaver` setup failures (worker refuses MemorySaver in
   deployed envs) and repeated `Worker poll failed`.
3. Inspect the stream/group:
   ```bash
   kubectl -n rise-prod exec deployment/rise-api-worker -- \
     python -c "import redis,os;r=redis.Redis.from_url(os.environ['REDIS_URL']);print(r.xlen('stream:events'), r.xpending('stream:events','rise-graph-workers'))"
   ```
4. Scale the worker if graph throughput (not just backlog drain) is the limit:
   `kubectl -n rise-prod scale deployment/rise-api-worker --replicas=4`.
   Multiple replicas are safe: XACK-after-processing + consumer group.
5. Celery SLA/beat queue (separate image `apps/api/Dockerfile.worker`):
   `kubectl exec -it deployment/rise-worker -- redis-cli llen agent_jobs`.
   Run only **one** replica of that image because it embeds beat.
6. Poison entries are moved to the DLQ after `EVENTS_MAX_DELIVERIES` (default
   5) and acked. Inspect the DLQ via `apps/api/src/services/ingestion/dlq.py`
   helpers before replaying; never ack-on-failure.
7. Paused/awaiting-human runs resume via the approval path, not this consumer;
   check `AgentRun`/checkpoint tables if a run appears stuck after approval.

## 4. LLM Provider Failover Diagnostics
1. Check primary provider status: `kubectl logs deployment/rise-worker | grep "LLM Gateway"`
2. Force fallback provider: update ConfigMap `LLM_PROVIDER=openai` (or `ollama` for local fallback).

## 5. Secrets & Credential Rotation
Follow `docs/runbooks/secret-rotation.md` for rotating GitHub App keys, Slack tokens, or AWS IAM credentials.
