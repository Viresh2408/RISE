# RISE Helm Chart

Deployment packaging for the RISE API.

- `Chart.yaml` + `templates/`: Deployment, Service, ServiceAccount, ConfigMap, HPA,
  optional ExternalSecret/ServiceMonitor, and optional canary Service/Ingress.
- `values.yaml`: dev-safe defaults.
- `values-staging.yaml`: staging overlay used by `.github/workflows/deploy-staging.yml`.
- `values-prod.yaml`: production overlay used by `.github/workflows/deploy-prod.yml`.

The chart mirrors the Kustomize manifests in `infra/k8s/base`. CI sets
`image.repository` and `image.tag` to the built commit SHA; the committed values use a
placeholder registry and tag.

Canary is disabled by default. The chart's canary Service/Ingress select
`track=canary` pods, but no canary Deployment is shipped yet, so enabling it would
create endpoints-less resources. Rollouts rely on `--wait --atomic` instead.

Validate locally:

```bash
helm lint infra/k8s/helm -f infra/k8s/helm/values-staging.yaml
helm template rise infra/k8s/helm -f infra/k8s/helm/values-prod.yaml \
  --set image.repository=ghcr.io/acme/rise-api --set image.tag=dev
```
