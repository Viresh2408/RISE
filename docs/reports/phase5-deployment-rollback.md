# Phase 5 — Deployment, Rollback & Recovery Instructions

**Status: NOT TESTED** against a live cluster. Instructions below are derived from `.github/workflows/deploy-staging.yml`, `.github/workflows/deploy-prod.yml`, `.github/workflows/ci.yml`, and `infra/k8s/helm/`.

## Prerequisites (fail closed)
- Secrets configured per environment: `STAGING_KUBE_CONFIG` / `PROD_KUBE_CONFIG`, `STAGING_DATABASE_URL` / `PROD_DATABASE_URL`, `GEMINI_API_KEY` (rotated), container registry credentials.
- CRITICAL defect D1 resolved: EKS endpoint is private-only (`infra/terraform/modules/eks/main.tf`) with KMS envelope encryption for Kubernetes secrets. CI `kubectl` must reach it via VPN, bastion, or self-hosted runner inside the VPC; GitHub-hosted runners cannot reach a private endpoint directly.
- `trivy.yaml` skips `apps/api/tests/fixtures/security/vuln-repo` only (intentional insecure fixture used by security-scanner tests); all production IaC is scanned with 0 CRITICAL/HIGH findings.
- CI gates green locally: `poetry run python scripts/run_unit_tests.py -q`, `pnpm lint`, `pnpm build`, `opa test policies/ -v`, `trivy config` + `trivy fs --scanners vuln,misconfig`, exact `semgrep p/security-audit`, `gitleaks`, and fixed OSV CRITICAL/HIGH gate (dependency CVE waivers expire 2027-01-31).

## Staging Deployment
```bash
poetry run alembic upgrade head
helm lint infra/k8s/helm -f infra/k8s/helm/values-staging.yaml
helm upgrade --install rise-staging infra/k8s/helm \
  --namespace rise-staging --create-namespace \
  -f infra/k8s/helm/values-staging.yaml \
  --set image.repository="$API_IMAGE" --set image.tag="$IMAGE_TAG" \
  --set dashboard.image.repository="$DASHBOARD_IMAGE" --set dashboard.image.tag="$IMAGE_TAG" \
  --wait --atomic --timeout 10m
kubectl -n rise-staging rollout status deployment/rise-api --timeout=10m
kubectl -n rise-staging rollout status deployment/rise-dashboard --timeout=10m
```

## Production Deployment
Same sequence with `values-prod.yaml`, release `rise-prod`, namespace `rise-prod`, `--timeout 15m`, and `rollout status --timeout=15m`. Both workflows exit 1 if kubeconfig or database URL secrets are missing — no silent skip.

## Pre-deploy validation (local, reproducible)
```bash
poetry run python scripts/run_unit_tests.py -q
pnpm lint && pnpm build
opa test policies/ -v
helm lint infra/k8s/helm -f infra/k8s/helm/values-prod.yaml
helm template rise-prod infra/k8s/helm -f infra/k8s/helm/values-prod.yaml --namespace rise-prod > prod.yaml
kubeconform -strict -kubernetes-version 1.30.0 \
  -schema-location=default \
  '-schema-location=https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/{{ .Group }}/{{ .ResourceKind }}_{{ .ResourceAPIVersion }}.json' \
  prod.yaml
```

## Rollback / Recovery
1. `--atomic` on `helm upgrade` automatically rolls back the failed release if install/upgrade fails or `--wait` times out.
2. Manual rollback to previous revision:
   ```bash
   helm history rise-prod -n rise-prod
   helm rollback rise-prod <previous-revision> -n rise-prod --wait --timeout 15m
   kubectl -n rise-prod rollout status deployment/rise-api --timeout=15m
   kubectl -n rise-prod rollout status deployment/rise-dashboard --timeout=15m
   ```
3. Database migrations are forward-only (`alembic upgrade head`); do **not** auto-downgrade on rollback. Verify schema compatibility with the previous image before rolling back, and restore from PITR backup only for destructive data loss.
4. Audit integrity check after any incident/remediation:
   ```bash
   poetry run python scripts/verify_chain.py --tenant-id <uuid>
   ```
5. Emergency stop-auto-remediation: deactivate all `RiskPolicy` rows (`active = false`) or make OPA unreachable — the system **fails closed** (everything requires human approval). There is no autopilot flag.

**Rollback drill: NOT TESTED** — must be executed on staging before production sign-off.
