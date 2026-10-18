"""External security scanner integration for RISE repository scanning.

Public entrypoint: :func:`collect.collect_external_findings` — run enabled
scanners (gitleaks, semgrep, trivy, osv-scanner) over a fetched file set and
normalize results into the builtin ``RawFinding`` schema so they flow through
the existing fingerprint-dedup and incident pipeline unchanged.

Design constraints (do not weaken):
- Every finding's evidence is redacted before persistence; raw secret values
  never reach the database, API responses, or logs.
- Scanner subprocesses run with hard timeouts and bounded output capture.
- Scanner output is untrusted data: parsed defensively, never executed.
- Unavailable binaries are reported honestly; they never fabricate results.
"""

from __future__ import annotations

from apps.api.src.services.security_scanners.adapters import (
    AdapterResult,
    parse_gitleaks_report,
    parse_osv_report,
    parse_semgrep_report,
    parse_trivy_report,
    run_gitleaks,
    run_osv_scanner,
    run_semgrep,
    run_trivy,
)
from apps.api.src.services.security_scanners.collect import (
    collect_external_findings,
    merge_dependency_vulns,
    scan_is_incomplete,
)
from apps.api.src.services.security_scanners.redaction import (
    redact_findings,
    redact_payload,
    redact_text,
)

__all__ = [
    "AdapterResult",
    "collect_external_findings",
    "merge_dependency_vulns",
    "parse_gitleaks_report",
    "parse_osv_report",
    "parse_semgrep_report",
    "parse_trivy_report",
    "redact_findings",
    "redact_payload",
    "redact_text",
    "run_gitleaks",
    "run_osv_scanner",
    "run_semgrep",
    "run_trivy",
    "scan_is_incomplete",
]
