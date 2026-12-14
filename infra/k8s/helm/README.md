# RISE Helm Chart

Deployment packaging for the RISE API.

- `Chart.yaml` + `templates/`: API Deployment, Service, ServiceAccount, ConfigMap, HPA,
  optional ExternalSecret/ServiceMonitor, the durable graph worker Deployment
  (`worker.enabled`) with its metrics Service/ServiceMonitor, and optional canary
  Service/Ingress.
- `values.yaml`: dev-safe defaults.
- `values-staging.yaml`: staging overlay used by `.github/workflows/deploy-staging.yml`.
- `values-prod.yaml`: production overlay used by `.github/workflows/deploy-prod.yml`.

The chart mirrors the Kustomize manifests in `infra/k8s/base`. CI sets
`image.repository` and `image.tag` to the built commit SHA; the committed values use a
placeholder registry and tag.

Canary is disabled by default. The chart's canary Service/Ingress select
`track=canary` pods, but no canary Deployment is shipped yet, so enabling it would
create endpoints-less resources. Rollouts rely on `--wait --atomic` instead.

## Durable graph worker

Set `worker.enabled=true` (the staging and prod overlays do) to ship a second
Deployment, `rise-api-worker`, that runs:

```bash
python -m apps.agents.src.workers.run_worker
```

It consumes Redis `stream:events` with a PostgreSQL checkpointer. The API
Deployment receives `EVENT_CONSUMER_ENABLED=0` whenever the worker is enabled, so
the two never read the same consumer group. Worker metrics/health
(`rise_worker_up`, `rise_events_stream_*`) are served on port `worker.metrics.port`
(default `9100`), with a metrics Service and an optional ServiceMonitor when
`monitoring.prometheusServiceMonitor=true`.

Validate locally:

```bash
helm lint infra/k8s/helm -f infra/k8s/helm/values-staging.yaml
helm template rise infra/k8s/helm -f infra/k8s/helm/values-prod.yaml \
  --set image.repository=ghcr.io/acme/rise-api --set image.tag=dev
```
