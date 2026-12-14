# Infrastructure & Operations

Terraform, Kubernetes, and n8n workflow manifests for RISE.

## Status: what is real vs. reference scaffolding

This directory mixes **working** artifacts with **reference scaffolding** — illustrative
structure that was never provisioned against a live account/cluster. Treat anything marked
_reference scaffolding_ as a documented design placeholder, **not** deployable IaC.

| Path | Status | Notes |
|------|--------|-------|
| `terraform/envs/dev/` | Working (plan-able) | Full `main.tf` / `variables.tf` / `providers.tf` / `outputs.tf` + `terraform.tfvars`. |
| `terraform/envs/prod/` | Working (plan-able) | Full module wiring; no `terraform.tfvars` committed (supply your own). |
| `terraform/modules/{vpc,eks,iam_roles}/` | Working (plan-able) | Reusable modules consumed by dev/prod. |
| `terraform/envs/staging/` | **Reference scaffolding** | No `.tf`; clone `dev/` to instantiate. |
| `k8s/base/` | Working manifests | ServiceAccount, ConfigMap, API Deployment/Service/HPA, and the durable graph worker Deployment + metrics Service. Render with `kubectl kustomize infra/k8s/base`. |
| `k8s/overlays/staging/` | Working manifests | Namespace, image, replicas, HPA patch, IRSA annotation; no canary. |
| `k8s/overlays/prod/` | Working manifests | Base + prod patches. Canary Ingress is intentionally omitted until a `track=canary` workload exists. |
| `k8s/helm/` | Working chart | `Chart.yaml`, `templates/`, `values.yaml`, `values-staging.yaml`, `values-prod.yaml`, optional worker Deployment/Service/ServiceMonitor. Validated with `helm lint` in the deploy workflows. |
| `k8s/external-secrets/` | **Reference scaffolding** | README only. |
| `monitoring/` | Working config | Prometheus alerts, Grafana dashboards (JSON), Langfuse config. |
| `n8n-workflows/` | **Reference scaffolding** | READMEs only — no exported workflow JSON. |

## CI/CD interaction

- `.github/workflows/ci.yml` and `security-scan.yml` are **real gates** (pytest, pnpm
  build, Trivy, Semgrep).
- `.github/workflows/deploy-staging.yml` runs the pytest gate, builds and pushes the API
  image to GHCR, then rolls out `infra/k8s/helm` with `values-staging.yaml` using
  `helm upgrade --install --wait --atomic`. It requires the `STAGING_KUBE_CONFIG`
  Environment secret and fails closed without it.
- `.github/workflows/deploy-prod.yml` is manual, gated by the `production` Environment
  reviewers, and performs the same build/push then an atomic Helm rollout with
  `values-prod.yaml`. It requires `PROD_KUBE_CONFIG` and `PROD_DATABASE_URL` secrets.
- Canary traffic splitting is **not** wired: it needs a `track=canary` workload the chart
  does not ship, so `canary.enabled` is false in both values overlays. Rollout safety
  comes from Helm `--atomic` plus `kubectl rollout status`, not a fabricated canary gate.

To turn a reference-scaffolding item into working IaC, finish the noted missing files and
validate against a real account/cluster before relying on it.
