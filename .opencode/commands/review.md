---
description: Review uncommitted changes (working tree + staged) with the code-reviewer subagent.
agent: code-reviewer
---

Review my current changes in this repository. Start from `git status` and `git diff` (and `git diff --cached` if the staging area is involved). Produce: summary, blocking issues with file:line, non-blocking suggestions, test gaps, and questions.

If the diff touches dependency manifests (requirements*/pyproject/poetry/pnpm), commit-level credentials, or k8s/IaC configuration, name it explicitly in "blocking issues" (`security: requires /security-scan`) instead of inventing CVE/severity claims from memory.

$ARGUMENTS

