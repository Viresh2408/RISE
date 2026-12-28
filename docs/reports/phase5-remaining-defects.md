# Phase 5 — Remaining Defect List

Severity key: **CRITICAL** = blocks production; **HIGH** = must fix or risk-accept before launch; **MEDIUM** = track/fix in hardening.

## Open Defects

| # | Severity | Status | Defect | Location / Evidence |
|:--|:---|:---|:---|:---|
| D2 | CRITICAL | BLOCKED | `GEMINI_API_KEY` rotation not verifiable from repo after prior `?key=` query-string exposure. | `plan.md:426`; `.env` (value never printed). |
| D3 | HIGH | RISK ACCEPTED (waived to 2027-01-31) | 29 vulnerable dependency package/version entries (8 CRITICAL, 8 HIGH, 12 MODERATE, 1 LOW) in `poetry.lock`/`pnpm-lock.yaml`; major upgrades deferred. Time-boxed CI waivers + fixed OSV severity gate verified; named owner assignment still required before production clearance. | `phase5-dependency-risk-acceptance.md`; `.trivyignore.yaml`; `osv-scanner.toml`; `security-scan.yml`. |
| D11 | MEDIUM | FAIL | 4 strict-rubric RCA benchmark failures (scenarios 7, 13, 17, 20) — diagnoses are grounded and hallucination-free but miss rubric mechanism substrings. No further rubric loosening applied; requires independent human peer review or improved model prompt/constraint. | `eval/artifacts/9f19bf88/rca-benchmark-report.json`. |
| D12 | HIGH | BLOCKED | Full E2E prod workflow with real GitHub repo, website health monitoring drill, live integration/chaos/pentest suites, rollback drill, and performance metrics not executed (no Docker daemon, stack, or cluster). | `phase5-e2e-and-performance.md`. |
| D13 | MEDIUM | BLOCKED | 27 integration tests deselected by default; 2 unit skips (`PG_TEST_URL` concurrency audit-chain test + placeholder E2E harness). | `scripts/run_unit_tests.py -q` skip/exclusion report. |

## Fixed During This Pass

| # | Severity | Fix | Evidence |
|:--|:---|:---|:---|
| D1 | CRITICAL | EKS endpoint private-only (`endpoint_public_access = false`, `public_access_cidrs = []`); CI `kubectl` must run via VPN/bastion/self-hosted runner inside the VPC. | `infra/terraform/modules/eks/main.tf:44-61`; Trivy CRITICAL 6 → 0. |
| D4 | HIGH | Added rotating KMS keys and EKS `encryption_config` for secrets; S3 `aws:kms` with CMK in dev/staging; disabled `map_public_ip_on_launch` on public subnets. | `infra/terraform/modules/eks/main.tf`, `infra/terraform/modules/vpc/main.tf:26`, `infra/terraform/envs/{dev,staging}/main.tf`; Trivy HIGH Terraform findings → 0. |
| D5 | MEDIUM | Justified inline `nosemgrep` on 4 `hashes.SHA1()` verifications: AWS SNS `SignatureVersion 1` mandates SHA1withRSA; changing it breaks real SNS webhooks. | `apps/agents/src/nodes/signature_verifier.py`, `apps/api/src/services/ingestion/signature_verifier.py`. |
| D6 | MEDIUM | Justified inline `nosemgrep` on 4 `sqlalchemy.text` calls using only hardcoded whitelisted table/column names with bound parameters for all values. | `db/migrations/versions/0009_backfill_project_scope.py`, `packages/rise-core/db/session.py`. |
| D7 | MEDIUM | Removed `(token: %s)` and `lock_token` argument from both lock-acquisition log lines. | `packages/rise-core/mcp_client/lock.py:64,84`; 114 unit tests PASS. |
| D8 | MEDIUM | Justified inline `nosemgrep` on `RISE_TEST_MODE=1`-guarded `jwt.decode(..., verify_signature=False)`; startup guard in `apps/api/src/main.py` blocks test mode in staging/prod. | `apps/api/src/deps/auth.py:206-216`. |
| D9 | MEDIUM | Ran `opa fmt -w policies/`; `opa fmt --fail` exit 0 and `opa test policies/ -v` 19/19 PASS. | `policies/*.rego`. |
| D10 | HIGH | Added `readOnlyRootFilesystem: true` + `/tmp` emptyDir to Helm, base, and staging/prod overlay Deployments; added non-root `USER 10001` to sample-app Dockerfile; `trivy.yaml` skips intentional `vuln-repo` fixture. | `infra/k8s/helm/templates/*deployment.yaml`, `infra/k8s/base/*deployment.yaml`, `infra/k8s/overlays/{staging,prod}/deployment.yaml`, `infra/sample-app/Dockerfile`, `trivy.yaml`. |
| — | MEDIUM | Duplicate `app` label in `worker-servicemonitor.yaml` (kubeconform strict error). | `infra/k8s/helm/templates/worker-servicemonitor.yaml`. |
| — | MEDIUM | RCA scenario 4 (and 12/13) equivalent-phrasing rubric false negatives + regression tests. | `eval/golden_dataset/rca_scenarios.json`, `tests/test_rca_judge.py`. |
| — | HIGH | RCA 12 rate-limited ERRORs: provider error propagation, retry/backoff/pacing, bounded concurrency. | `eval/rca_judge.py`, `eval/run_eval.py`, `packages/rise-core/llm_gateway/`. |
| — | MEDIUM | `PROJECT_GUIDE.md` accidental truncation restored from HEAD. | `git checkout HEAD -- PROJECT_GUIDE.md`. |

**Current static security gate status:** `trivy config --severity HIGH,CRITICAL --exit-code 1 .` → exit 0; `semgrep scan --config p/python --config p/secrets --error` → exit 0; `gitleaks detect --redact --exit-code 2` → exit 0.
