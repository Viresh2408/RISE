---
description: Implement $ARGUMENTS strictly test-first (red, green, refactor cycles, smallest behavior first).
agent: tdd-engineer
---

Build $ARGUMENTS using strict TDD cycles. State each cycle explicitly, show the failing test first, then the minimal implementation, then verification of the repo tests.

When the work is driven by a security-scanner finding (from /security-scan or CI scan jobs), add a regression test for the underlying defect at the level the scanners' own tests use: parser/dedup/redaction/unit fixtures live in `apps/api/tests/test_security_scanners.py` with canned reports under `apps/api/tests/fixtures/security/canned/`. Keep synthetic secrets and fixtures inside `apps/api/tests/fixtures/security/**` (allowlisted via the repo-root .gitleaks.toml); never copy a real credential into a test.

