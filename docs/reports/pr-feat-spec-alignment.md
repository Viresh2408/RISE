# PR: `feat/spec-alignment` readiness follow-up

## Summary

This branch closes the deterministic verification regression, prevents the
dashboard Docker build from copying local build state, adds the Playwright E2E
runner, makes RCA rate-limit retries and reporting reliable, and forces waiver
sign-off to remain human-owned. The API image now resolves CPU-only Torch on
Linux, avoiding the prior CUDA/NVIDIA dependency graph.

No authorization, RLS, OPA fail-closed behavior, plan-hash validation, or
human-approval gate was relaxed.

## Verification

| Check | Result |
| --- | --- |
| Backend unit suite | `1030 passed, 2 skipped, 27 deselected` |
| RCA judge + LLM gateway targeted tests | `37 passed` |
| Waiver inventory/sign-off safeguards | `2 passed` |
| Dashboard tests | `38 passed` |
| Dashboard lint | `0 errors`, 1 existing Next.js custom-font warning |
| Dashboard production build | Passed; 16 static pages, 25 route entries |
| OPA | `opa fmt --fail` clean; `19/19` policy tests passed |
| Helm | Staging and production lint passed; both manifests rendered |
| Docker | Dashboard and API image builds passed; API image Torch smoke passed as `2.13.0+cpu` |
| API dependency install | CPU-only install stage `276.4 s`, versus the prior CUDA-enabled `927.8 s`; no NVIDIA/CUDA wheels installed |
| Semgrep `p/security-audit` | Passed, 0 findings |
| Gitleaks | Passed, no leaks in 42 commits |
| Trivy config | Passed, 0 misconfigurations in 30 detected configuration files |
| Trivy filesystem gate | Passed with 0 unwaived CRITICAL/HIGH findings; configured waivers applied |
| OSV CRITICAL/HIGH gate | **FAIL**: one unwaived HIGH, `GHSA-gxwc-9pfr-x84p` in `orjson 3.13.0` |
| GitHub Actions on `0a57c92` | **BLOCKED**: `gh` CLI unavailable; Actions runs/logs were not inspected |

### `orjson` advisory decision (rechecked 2026-12-31)

OSV identifies `GHSA-gxwc-9pfr-x84p` (aliases `CVE-2026-111186` and
`PYSEC-2026-4404`) as a HIGH CWE-122 heap-buffer-overflow affecting
`orjson 3.12.0` through `3.13.0`, with no fixed event/version in the advisory.
The trigger is compact `orjson.dumps()` serialization of a list/tuple where
encoded strings consume space reserved for subsequent numbers. The reported
impact includes process crash, disclosure of prior heap data, and potential
code execution. No RISE-specific attacker path was established.

Live PyPI metadata on 2026-12-31 reports `3.13.0` as latest; there is no later
version to upgrade to. RISE source has no direct `orjson` import, but this is
not an unused dependency: installed `langgraph-sdk` imports it for HTTP and
stream serialization, LangGraph's Postgres store uses it to encode/decode
values, and LangSmith includes an adapter. Their constraints require
`orjson >=3.11.5`; removing it without replacing/upgrading those runtime
packages would break the runtime.

There is also a material correction to the earlier status: OSV currently lists
the existing CRITICAL `GHSA-x24x-6cph-g679` as affecting `3.10.6` through
`3.13.0`. It is suppressed by the existing time-boxed waiver; `3.13.0` is not
shown as its fixed version. Other legacy `orjson` advisories also list
`3.13.0` as last affected. Therefore no currently published version in the
required range avoids both the new HIGH and the known CRITICAL advisory set.
Downgrading is not a safe mitigation.

**Chosen path:** no code or lockfile change, and no waiver applied. Keep the
OSV gate failing until upstream provides a fixed release and the lockfile is
rescanned. For explicit human consideration only, the following short-dated
entry is a proposal—not an active waiver or approval:

```toml
# PROPOSED ONLY — do not copy into osv-scanner.toml without explicit approval.
# Owner: [blank] | Sign-off: [blank]
[[IgnoredVulns]]
id = "GHSA-gxwc-9pfr-x84p"
ignoreUntil = 2027-01-15
reason = "Proposed temporary acceptance pending an upstream-fixed orjson release; remove immediately when fixed and re-scan."
```

The proposed expiration is 2027-01-15 (15 days from this review date). No
owner or sign-off is supplied. The proposal has not been added to scanner
configuration, so it does not change the failing gate.

The 145 existing waiver IDs still match `.trivyignore.yaml` and
`osv-scanner.toml` (81 Trivy, 66 OSV; all expire `2027-01-31`). Owner and
sign-off fields remain blank. Their inventory is not an approval.

## Remaining actions before production clearance

1. Inspect the GitHub Actions run for `0a57c92` and the PR after CI access is
   available; do not treat local validation as CI status.
2. Update `orjson` only when an upstream-fixed release is available, regenerate
   `poetry.lock`, rerun tests and all dependency scans, and confirm the OSV gate
   is green without adding an unapproved waiver.
3. Have an authorized owner review and sign the existing time-boxed waivers.
4. Rotate provider credentials externally and provide them to the live test
   process through secure environment configuration; no rotation is claimed.
5. Run the live certification against an authorized staging target, including
   the approved remediation, independent verification, resolution/rollback,
   and production-like performance measurements. Human approval remains
   required by the workflow.
6. Review and merge only after these blockers are resolved. This branch has
   not been pushed to `main` or merged.

## Live verification commands

Configure rotated credentials and target URLs securely in the process
environment first; do not put secret values in repository files. The
certification runner reads `.env.live-certification` by default, or the path
named by `RISE_LIVE_ENV_FILE`.

```powershell
poetry run python eval/run_phase6_live_certification.py
poetry run python eval/run_eval.py --mode rca --live --provider gemini --model gemini-2.5-flash --concurrency 1 --min-interval 5 --max-retries 6 --base-backoff 2
```

The phase-6 certification harness intentionally reports remediation steps as
blocked pending human approval; it does not bypass approval or assert that a
full production remediation lifecycle has completed. The RCA command is a
live benchmark and consumes provider quota. For the separate live-gated
dashboard browser smoke test:

```powershell
$env:RISE_LIVE_E2E='1'; pnpm --filter rise-dashboard test:e2e
```

If Playwright Chromium is not installed, run
`pnpm --filter rise-dashboard exec playwright install chromium` first.
