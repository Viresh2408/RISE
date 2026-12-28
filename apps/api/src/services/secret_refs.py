"""Secret-reference registry (WS-1).

RISE NEVER holds secret values or ciphertext. This module enforces the
reference-only contract shared with ``IntegrationConfig.credential_ref``:
a secret is a pointer (name + provider + ARN / vault path / env-var name).
Resolution happens at use-time from the external provider / environment.

Any payload containing a value-like key (``value``, ``secret``, ``ciphertext``,
``password``, ``token``) is REJECTED — never stored, never logged, never
returned.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

_FORBIDDEN_KEYS = frozenset({
    "value", "secret", "secret_value", "secretvalue", "ciphertext",
    "cipher_text", "encrypted", "password", "passwd", "token", "apikey",
    "api_key", "private_key", "client_secret",
})

_ALLOWED_PROVIDERS = frozenset({
    "aws_secrets_manager", "vault", "env", "gcp_secret_manager",
    "azure_key_vault", "doppler", "infisical",
})


class SecretValueRejected(ValueError):
    """Raised when a caller tries to register a secret VALUE (not a reference)."""

    code = "SECRET_VALUE_FORBIDDEN"


def validate_secret_ref(payload: dict[str, Any]) -> dict[str, str]:
    """Validate a reference-only secret payload; return the clean triple.

    Raises SecretValueRejected if any value-like key is present (even empty),
    ValueError on missing/unknown fields. Never logs the payload.
    """
    lowered = {str(k).lower() for k in payload.keys()}
    leaked = lowered & _FORBIDDEN_KEYS
    if leaked:
        raise SecretValueRejected(
            "Secret values are never accepted; register a reference only "
            "(key + provider + ARN/vault-path/env-var-name)."
        )
    key = str(payload.get("key") or "").strip()
    provider = str(payload.get("provider") or "").strip()
    reference = str(payload.get("reference") or "").strip()
    if not key or not provider or not reference:
        raise ValueError("Secret reference requires non-empty key, provider, reference.")
    if provider not in _ALLOWED_PROVIDERS:
        raise ValueError(f"Unknown secret provider: {provider}")
    if len(reference) > 2048:
        raise ValueError("Secret reference too long.")
    return {"key": key, "provider": provider, "reference": reference}


def redact_for_log(payload: dict[str, Any]) -> dict[str, str]:
    """Return a log-safe view: key/provider names only, never references."""
    return {"key": "***", "provider": str(payload.get("provider", "***"))}
