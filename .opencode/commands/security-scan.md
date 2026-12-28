---
description: Run Gitleaks + Semgrep + Trivy + OSV-Scanner on the repo and report findings honestly.
agent: general
---

Run the external security scanners over the current working tree of this repository and report results. This is the on-demand local counterpart of `.github/workflows/security-scan.yml` (which gates merges in CI).

Steps:
1. Confirm all four binaries first: `gitleaks version`, `osv-scanner version`, `trivy version`, `semgrep --version`. If any is missing, say which one and continue with the rest — never fabricate results for a missing scanner.
2. Run from the repo root, writing reports to a temp directory (never into the repo):
   - `gitleaks detect --no-git --source . --config .gitleaks.toml --report-format json --report-path <tmp>/gitleaks.json --redact --exit-code 0`
   - `osv-scanner scan --format json --output <tmp>/osv.json .` (exit code 1 = findings, not an error)
   - `trivy fs --scanners vuln,misconfig --format json <tmp>/trivy.json --skip-dirs node_modules,vendor .`
   - `semgrep scan --config p/security-audit --json --metrics=off .`
3. Summarize into one table: scanner | state (ok/unavailable/error/timeout) | findings | top findings by severity (CRITICAL/HIGH first). For dependency vulnerabilities merge exact duplicates across Trivy and OSV (same ecosystem+package+vuln-id/alias) and count them once.
4. Rules for honest output:
   - Never print a raw secret value; the scanners and this command must only ever relay `[REDACTED]`.
   - Distinguish "no findings" from "scanner failed/unrun": a scanner that did not produce a report must be listed as failed, never folded into a clean result.
   - OSV/trivy need network; if unreachable, report the dependency scans as unavailable, not clean.
5. Do not stage, commit, push, or revert anything. Do not edit files unless explicitly asked afterwards; suggestions stay suggestions with file:line references.

$ARGUMENTS
