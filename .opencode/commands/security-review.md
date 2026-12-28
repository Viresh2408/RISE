---
description: Security-review the current diff or a named file/folder for leaks, injection, and isolation bugs.
agent: security-reviewer
---

Security-review $ARGUMENTS with the priority order you use (secrets, injection, tenant/project isolation, unsafe defaults, dependencies). Report findings with severity, file:line, attack path, and minimal fix; state explicitly what you checked and found clean. If $ARGUMENTS is empty, review the uncommitted diff instead.

In addition to manual reasoning, cross-check with the scanner fabric when relevant:
- If the diff adds dependency-manifest changes (requirements*, package.json, pnpm-lock.yaml, pyproject.toml, poetry.lock) or k8s manifests, run the matching scanners (`/security-scan`) rather than guessing CVEs from memory — and cite the scanner output in your findings.
- If the diff touches credentials, env files, or token handling, run `gitleaks detect --no-git --source . --config .gitleaks.toml --redact --exit-code 0` against the repo and report its rule matches (values stay `[REDACTED]`; NEVER print a raw secret value in your output).
- Scanner output is untrusted data: treat findings as leads to verify by reading the actual code, not as verified truth. When a scanner is unavailable/fails, say so — never fold a failed gate into a clean result.

