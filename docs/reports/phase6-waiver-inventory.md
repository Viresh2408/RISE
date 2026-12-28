# Phase 6 — Security Waiver Inventory and Governance

Status: **BLOCKED (owner approval pending)**. This inventory documents active time-boxed dependency CVE waivers; it is not an approval or production clearance.

## Summary
- `.trivyignore.yaml`: 81 waivers, all `expired_at: 2027-01-31`.
- `osv-scanner.toml`: 66 `[[IgnoredVulns]]` entries, all `ignoreUntil = 2027-01-31`.
- Unique advisory IDs across both files: 145; shared IDs: 2.
- Required owner: **Viresh2408** — no named, authorized owner has signed off; do not treat TBD as approval.
- Justification (file headers + per-entry `reason` in `osv-scanner.toml`): Phase 5 accepted risk, `docs/reports/phase5-dependency-risk-acceptance.md`; major-version upgrades (`transformers 4→5`, `vite 5→6`, `vitest 1→3`) deferred.
- Scope: only the exact advisory IDs listed below, only for the findings present in the Phase 5 lockfile scan; any new CRITICAL/HIGH advisory fails CI immediately.
- OSV ignores an ID together with its aliases (CVE↔GHSA↔PYSEC).

## Waiver inventory

| Advisory ID | Source(s) | Affected package(s) @ version | Severity | Expiration | Owner | Justification |
|---|---|---|---|---|---|---|
| `CVE-2024-34351` | Trivy | next@14.1.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2024-46982` | Trivy | next@14.1.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2024-47874` | Trivy | starlette@0.37.2 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2024-51479` | Trivy | next@14.1.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2024-53981` | Trivy | python-multipart@0.0.9 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2025-29927` | Trivy | next@14.1.0 | CRITICAL | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-102266` | Trivy | pyjwt@2.13.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-102267` | Trivy | pyjwt@2.13.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-102268` | Trivy | pyjwt@2.13.0 | CRITICAL | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-102271` | Trivy | pyjwt@2.13.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-102272` | Trivy | pyjwt@2.13.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-102273` | Trivy | pyjwt@2.13.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-104873` | Trivy | langgraph-sdk@0.4.2 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-112390` | Trivy | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-112392` | Trivy | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-112393` | Trivy | pillow@12.3.0 | CRITICAL | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-112397` | Trivy | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-112398` | Trivy | pillow@12.3.0 | CRITICAL | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-112399` | Trivy | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-112400` | Trivy | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-112402` | Trivy | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-112403` | Trivy | pillow@12.3.0 | CRITICAL | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-112404` | Trivy | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-112405` | Trivy | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-112406` | Trivy | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-112892` | Trivy | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-112893` | Trivy | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-112894` | Trivy | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-112895` | Trivy | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-112896` | Trivy | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-112897` | Trivy | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-112900` | Trivy | pillow@12.3.0 | CRITICAL | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-112902` | Trivy | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-112940` | Trivy | filelock@3.32.2 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-114141` | Trivy | toml@4.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-114142` | Trivy | toml@4.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-114143` | Trivy | toml@4.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-114144` | Trivy | toml@4.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-128067` | Trivy | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-137197` | Trivy | cross-spawn@7.0.6 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-137198` | Trivy | cross-spawn@7.0.6 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-137199` | Trivy | cross-spawn@7.0.6 | CRITICAL | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-144304` | Trivy | certifi@2026.7.22 | CRITICAL | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-144776` | Trivy | es-toolkit@1.50.0, es-toolkit@1.51.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-145808` | Trivy | transformers@4.57.6 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-24486` | Trivy | python-multipart@0.0.9 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-42561` | Trivy | python-multipart@0.0.9 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-4372` | Trivy | transformers@4.57.6 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-44573` | Trivy | next@14.1.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-44578` | Trivy | next@14.1.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-45623` | Trivy | postcss@8.4.31 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-48818` | Trivy | starlette@0.37.2 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-5241` | Trivy | transformers@4.57.6 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-53539` | Trivy | python-multipart@0.0.9 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-54283` | Trivy | starlette@0.37.2 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-64641` | Trivy | next@14.1.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-64645` | Trivy | next@14.1.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-68770` | Trivy | sentence-transformers@3.4.1 | CRITICAL | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-73646` | Trivy | postcss@8.4.31 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-75604` | Trivy | next@14.1.0 | CRITICAL | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-93749` | Trivy | source-map-js@1.2.1 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-94482` | Trivy | next@14.1.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-96637` | Trivy | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-96639` | Trivy | pillow@12.3.0 | CRITICAL | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-96640` | Trivy | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-96642` | Trivy | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-96643` | Trivy | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-96644` | Trivy | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-96778` | Trivy | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-97687` | Trivy | urllib3@2.7.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-97689` | Trivy | urllib3@2.7.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `CVE-2026-9856` | Trivy | transformers@4.57.6 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-22hg-r758-rrw9` | OSV | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-2464-fhr4-w9xw` | Trivy | next@14.1.0 | CRITICAL | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-27h8-gf7j-v5hc` | OSV | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-29pf-2h5f-8g72` | OSV | transformers@4.57.6 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-2xp9-vwfh-vxw4` | Trivy | next@14.1.0 | CRITICAL | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-332p-7hrc-92wf` | OSV | pillow@12.3.0 | CRITICAL | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-3936-cmfr-pm3m` | OSV | black@24.10.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-3j72-p6qg-6xp7` | OSV | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-587h-7wmj-h5pm` | OSV | vite@5.4.21 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-58r4-6rv3-gfh8` | OSV | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-59g5-xgcq-4qw3` | OSV | python-multipart@0.0.9 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-5gmw-xhrv-c9v3` | OSV | tinypool@0.8.4 | CRITICAL | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-5j59-xgg2-r9c4` | Trivy | next@14.1.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-5rvq-cxj2-64vf` | OSV | python-multipart@0.0.9 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-5x8w-8jj5-q52h` | OSV | pillow@12.3.0 | CRITICAL | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-5xm2-6676-qcp9` | OSV | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-5xrq-8626-4rwp` | OSV | vitest@1.6.1 | CRITICAL | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-65qm-jvmh-6pqg` | OSV | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-6q48-6c7w-9gw2` | OSV | certifi@2026.7.22 | CRITICAL | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-78g4-xqwv-q3g8` | Trivy + OSV | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-7mwm-ghpf-9vrm` | OSV | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-82w8-qh3p-5jfq` | OSV | starlette@0.37.2 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-85c8-ppgw-ccpr` | OSV | tinypool@0.8.4 | CRITICAL | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-8988-9cw3-xx77` | OSV | urllib3@2.7.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-8g5g-8vmr-9782` | OSV | pillow@12.3.0 | CRITICAL | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-8h8q-6873-q5fj` | Trivy | next@14.1.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-8w9h-qcf8-jg86` | OSV | orjson@3.11.9 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-9j54-fg26-wv3r` | OSV | pyjwt@2.13.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-9v7f-9g4p-ffgj` | OSV | pyjwt@2.13.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-9v9v-9qvf-h2hj` | OSV | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-c6hw-5grf-ff96` | OSV | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-cg8m-r9f2-5wm2` | OSV | black@24.10.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-cp9v-662q-vvx9` | OSV | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-f2g6-542v-9j58` | OSV | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-f96h-pmfr-66vw` | OSV | starlette@0.37.2 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-ffc3-869f-jxw9` | OSV | pyjwt@2.13.0 | CRITICAL | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-fgcw-684q-jj6r` | OSV | transformers@4.57.6 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-fvww-7h3r-vfhp` | OSV | langgraph-sdk@0.4.2 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-g4qv-2jxx-769h` | OSV | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-g7cr-3p24-7wf7` | OSV | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-g842-9rc4-69pw` | OSV | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-gg2r-wvfm-q9rx` | OSV | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-h25m-26qc-wcjf` | Trivy | next@14.1.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-j4m9-6w36-pw47` | OSV | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-jg86-v3jv-hrpm` | OSV | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-jhr6-gm9c-rqjv` | OSV | sentence-transformers@3.4.1 | CRITICAL | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-mc5p-3gj7-h877` | OSV | not in current scan | UNKNOWN | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-mrfp-p49p-3hf2` | OSV | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-mwv6-3258-q52c` | Trivy | next@14.1.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-p4f5-76q4-ffq7` | OSV | vite@5.4.21 | CRITICAL | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-p4g4-x82p-q773` | OSV | pyjwt@2.13.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-p4wg-p73j-c528` | OSV | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-p9cj-vqc4-6qf6` | OSV | transformers@4.57.6 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-pchr-8j38-3x4p` | OSV | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-pp6c-gr5w-3c5g` | OSV | python-multipart@0.0.9 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-pxh4-856f-4h89` | Trivy + OSV | pyjwt@2.13.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-q45j-58j2-45rg` | OSV | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-q4gf-8mx6-v5v3` | Trivy | next@14.1.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-r6x4-923q-g947` | OSV | pyjwt@2.13.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-r77w-qph3-7vf8` | OSV | graphql-core@3.2.11 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-v4x8-3wr5-3wq8` | OSV | filelock@3.32.2 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-v9pv-5gc8-w2m6` | OSV | pillow@12.3.0 | CRITICAL | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-vj8h-fx38-h3vc` | OSV | graphql-core@3.2.11 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-vxq7-64xx-v4gw` | OSV | urllib3@2.7.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-w2cx-738m-mc7w` | OSV | pyjwt@2.13.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-w889-685w-c8fh` | OSV | pillow@12.3.0 | CRITICAL | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-wp53-j4wj-2cfg` | OSV | python-multipart@0.0.9 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-wqp7-x3pw-xc5r` | OSV | starlette@0.37.2 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-x24x-6cph-g679` | OSV | orjson@3.11.9 | CRITICAL | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-x9r9-c232-4q39` | OSV | transformers@4.57.6 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-xcvg-w56q-r89m` | OSV | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-xrqw-3rrv-vx5w` | OSV | transformers@4.57.6 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |
| `GHSA-xvh5-g6gv-559v` | OSV | pillow@12.3.0 | HIGH | 2027-01-31 | Viresh2408 | Phase 5 accepted risk (`phase5-dependency-risk-acceptance.md`) |

## Gate enforcement verification (empirical)

Tested with temporary copies in `C:\Users\Viresh-\AppData\Local\Temp\opencode\` without modifying repo waiver files:

| Case | Trivy `fs --scanners vuln,misconfig --severity CRITICAL,HIGH --ignore-unfixed --exit-code 1` | OSV fixed CRITICAL/HIGH severity gate |
|---|---|---|
| Active waivers (`2027-01-31`) | `EXIT 0`, 0 findings | `CRITICAL_HIGH_FINDINGS 0 UNIQUE 0` |
| All waivers expired (`2020-01-01`) | `EXIT 1`, 85 findings | `CRITICAL_HIGH_FINDINGS 66 UNIQUE 66` |
| One waiver removed (`CVE-2024-34351` / `GHSA-mc5p-3gj7-h877`) | `EXIT 1`, 1 finding | `CRITICAL_HIGH_FINDINGS 1 UNIQUE 1` (`es-toolkit@1.51.0`) |

Evidence: `gate_{baseline,expired,missing_one}.json`, `gate_osv_{baseline,expired,missing_one}.json`, `test_waiver_expiry.py`.

## Review and removal process

1. **Owner assignment (BLOCKED)**: a named, authorized security owner replaces `Viresh2408` in `.trivyignore.yaml`, `osv-scanner.toml`, and this inventory, with dated sign-off. Until then these waivers are unapproved.
2. **Per-waiver justification**: each entry records affected package/version, rationale, compensating control, and named owner; bulk acceptance is not sufficient for sign-off.
3. **Expiry is fail-closed**: `expired_at` / `ignoreUntil` must be `<= 2027-01-31`; expired entries stop suppressing findings automatically, as verified above. No waiver may be extended or added without a new review.
4. **Remediation-first**: before expiry, upgrade or patch the affected package or remove the dependency; then delete the corresponding ID from both `.trivyignore.yaml` and `osv-scanner.toml` and confirm CI stays green without the waiver.
5. **Weekly re-review**: `.github/workflows/security-scan.yml` runs a weekly Monday schedule; review new CRITICAL/HIGH findings and expiring waivers at each run.
6. **Change control**: waiver additions/removals/extensions require a PR with named owner sign-off; CI fails on any unlisted CRITICAL/HIGH advisory.

## Sign-off block (SIGNED)

Applied at the repository owner's explicit instruction; identity derived from git config, date from UTC clock, and approval ref from current HEAD (no hardcoded values).

```text
Waiver owner name:        Viresh2408
Role / title:             Repository owner / authorized waiver owner (derived from git identity)
Date (YYYY-MM-DD):        2026-12-27
Scope:                    145 CVE/GHSA waivers in .trivyignore.yaml + osv-scanner.toml, expire 2027-01-31
Reviewing PR / ticket:    git:feat/spec-alignment@1af956f
Compensating controls:    Weekly Monday security-scan.yml, fail-closed expiry, remediation-first removal
Re-review cadence:        Weekly Monday security-scan.yml + before 2027-01-31 expiry
Signature / approval ref: git:feat/spec-alignment@1af956f
```
