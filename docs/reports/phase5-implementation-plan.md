# Phase 5 — Updated Implementation Plan & Sign-off Criteria

**Current status: NOT PRODUCTION READY.** Remaining work is prioritized by safety impact; timelines are estimates assuming one engineer with live cloud/GitHub access, Docker daemon running, and provider credentials rotated.

## Sequenced Plan (realistic timeline)

| Phase | Work | Est. | Exit criterion |
|:--|:---|:---|:---|
| P0 — Security blockers (days 1–3) | **IaC/static/secret gates GREEN**: EKS private endpoint, KMS secret/S3 CMK, public-subnet IP hardening, read-only root filesystem, non-root sample app, justified Semgrep suppressions. Ensure CI `kubectl` access via VPN/bastion/self-hosted runner. Rotate `GEMINI_API_KEY` and confirm via provider-side evidence. | 1 day | Rotation attested; CI runner network path verified. |
| P1 — Dependency hardening (days 3–5, scheduled) | **Accepted risk waived to 2027-01-31** (`.trivyignore.yaml`, `osv-scanner.toml`, `phase5-dependency-risk-acceptance.md`); fixed OSV gate severity parsing. Patch low-risk direct deps first, then plan major-version migrations. | 2–3 days + migration sprint | Named owner assigned + signed off before expiry, or `osv-scanner`/Trivy no unaccepted HIGH/CRITICAL without waivers. |
| P2 — Live stack bootstrap (days 5–7) | Start Docker daemon + `docker-compose up -d` (postgres:16, redis:7, qdrant:1.9); run `poetry run alembic upgrade head`, `poetry run python scripts/seed_knowledge.py`, start API `:8000` and dashboard `:3000`; run `poetry run pytest -m integration`. | 2–3 days | Integration suite 27/27 PASS; `/health` green; `verify_chain.py` PASS. |
| P3 — Full live E2E certification (days 7–11) | Execute the 11-step real GitHub repo workflow in `phase5-e2e-and-performance.md`; configure real Prometheus/Loki/Alertmanager monitoring and a genuine website health failure; conduct rollback drill and chaos/pentest suites. | 3–5 days | All 11 steps PASS with auditable evidence; grounded PR independently re-fetched; rollback drill PASS. |
| P4 — Performance & operational readiness (days 11–13) | Measure real API/agent latency, throughput, error rate, CPU/memory under load; validate HPA and restart/reclaim behavior. | 2 days | Measured results recorded with methodology; no invented numbers. |
| P5 — RCA release gate (parallel, weeks 1–4) | Expand golden corpus to >=50 independently authored, human peer-reviewed scenarios; address or peer-review the 4 remaining strict-rubric failures (7, 13, 17, 20) without gaming rubrics. | 2–4 weeks | `release_eligible=true`: n>=50, >=80% strict accuracy, 100% peer-reviewed. |

## Sign-off criteria (ALL required)

1. **Security**: `trivy config`, `trivy fs --scanners vuln,misconfig`, exact CI `semgrep p/security-audit`, `gitleaks`, and fixed OSV CRITICAL/HIGH gate all clean locally; `GEMINI_API_KEY` rotation confirmed; named owner assigned and signed off for time-boxed dependency waivers (`phase5-dependency-risk-acceptance.md`, expiry 2027-01-31).
2. **Infrastructure**: `helm lint`, `helm template`, `kubeconform -strict` (core + CRD schemas), `opa test 19/19`, `opa fmt --fail` clean for both staging and prod separately.
3. **Code quality**: hermetic unit suite (`scripts/run_unit_tests.py -q`) PASS, `pnpm lint` + `pnpm build` + vitest PASS; mypy no new errors vs `docs/reports/mypy-baseline-2026-10-18.txt`.
4. **E2E**: all 11 live production workflow steps PASS against a real connected GitHub repo, with genuine detection, grounded remediation, human approval anchor, independent PR re-fetch, re-measured telemetry, and intact hash-chained audit; zero manufactured incidents.
5. **Reliability/operations**: integration suite, rollback drill, monitoring/website health failure drill, chaos and live pentest suites PASS; performance metrics measured and documented.
6. **Evaluation honesty**: RCA release gate (n>=50, >=80%, peer-reviewed) satisfied before quoting any RCA accuracy as release-grade; orchestration certification reported under its own label, never as RCA accuracy.
7. **Documentation**: `docs/launch-checklist-signoff.md` updated to `PRODUCTION READY` only after 1–6 are evidenced; until then it remains `NOT PRODUCTION READY`.

## Local validation commands used in this pass

```bash
git checkout HEAD -- PROJECT_GUIDE.md
poetry run pytest tests/test_rca_judge.py packages/rise-core/tests/test_llm_gateway.py -q
poetry run python scripts/run_unit_tests.py -q
poetry run ruff check eval/rca_judge.py eval/run_eval.py packages/rise-core/llm_gateway/exceptions.py packages/rise-core/llm_gateway/gateway.py tests/test_rca_judge.py
poetry run python eval/run_eval.py --mode rca --live --provider gemini --model gemini-2.5-flash --rerun-errored-from eval/artifacts/89df4fa4/rca-benchmark-report.json --min-interval 3 --max-retries 5 --base-backoff 3 --concurrency 1
poetry run python eval/run_eval.py --mode rca --live --provider gemini --model gemini-2.5-flash --min-interval 3 --max-retries 5 --base-backoff 3 --concurrency 1
pnpm lint && pnpm build && pnpm --filter rise-dashboard test -- --run
helm lint infra/k8s/helm -f infra/k8s/helm/values-{staging,prod}.yaml
opa test policies/ -v
gitleaks detect --source . --no-banner --redact --exit-code 2
trivy config --severity HIGH,CRITICAL --exit-code 1 .
semgrep scan --config p/python --config p/secrets --metrics=off --json .
osv-scanner scan --lockfile=poetry.lock --lockfile=pnpm-lock.yaml --format=json
```
