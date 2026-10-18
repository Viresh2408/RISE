"""Secret redaction for scanner output (never store or log raw secret values).

Every external-scanner finding passes through :func:`redact_findings`; the
builtin scanner redacts its own snippets at the source (repo_scanner.py).
Redaction is lossy by design: a "clean" redacted string proves no secret was
persisted, not that the match was unworthy of attention.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Mapping

# Reuse the repository's curated secret regexes so redaction always covers at
# least the same patterns the builtin scanner matches on.
from apps.api.src.services.repo_scanner import _SECRET_PATTERNS

_REDACTED = "[REDACTED]"

_COMPILED: list[re.Pattern[str]] = [
    re.compile(pattern) for _, pattern, _, _ in _SECRET_PATTERNS
]


def redact_text(value: str, extra_secrets: Iterable[str] = ()) -> str:
    """Redact known secret patterns plus any explicitly supplied values."""
    if not isinstance(value, str) or not value:
        return value
    for secret in extra_secrets:
        if secret and len(secret) >= 4 and secret in value:
            value = value.replace(secret, _REDACTED)
    for pattern in _COMPILED:
        value = pattern.sub(_REDACTED, value)
    return value


def redact_payload(obj: Any, extra_secrets: Iterable[str] = ()) -> Any:
    """Recursively redact every string in a JSON-shaped structure."""
    extras = list(extra_secrets)
    if isinstance(obj, Mapping):
        return {
            redact_text(str(k), extras) if isinstance(k, str) else k: redact_payload(
                v, extras
            )
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [redact_payload(item, extras) for item in obj]
    if isinstance(obj, tuple):
        return tuple(redact_payload(item, extras) for item in obj)
    if isinstance(obj, str):
        return redact_text(obj, extras)
    return obj


def redact_snippet(snippet: str, matched_value: str) -> str:
    """Redact one specific matched value inside a snippet, keeping line numbers."""
    if not snippet:
        return snippet
    if matched_value and matched_value in snippet:
        return snippet.replace(matched_value, _REDACTED)
    return redact_text(snippet)


def redact_findings(
    findings: "list[Any]", extra_secrets: list[str] | None = None
) -> "list[Any]":
    """Redact evidence/title/description of RawFinding objects in place; returns them."""
    extras = list(extra_secrets or [])
    for finding in findings:
        finding.evidence = redact_payload(finding.evidence, extras)
        finding.title = redact_text(finding.title, extras)
        finding.description = redact_text(finding.description, extras)
        finding.remediation = redact_text(finding.remediation, extras)
    return findings
