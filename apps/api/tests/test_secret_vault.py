"""WS-1 — secret reference-only contract (Review Focus class)."""

from __future__ import annotations

import pytest

from apps.api.src.services.secret_refs import (
    SecretValueRejected, redact_for_log, validate_secret_ref,
)


def test_valid_reference_accepted():
    clean = validate_secret_ref({"key": "DB_PASSWORD", "provider": "env",
                                 "reference": "DB_PASSWORD"})
    assert clean == {"key": "DB_PASSWORD", "provider": "env", "reference": "DB_PASSWORD"}


@pytest.mark.parametrize("smuggled", [
    {"key": "K", "provider": "env", "reference": "K", "value": "s3cr3t"},
    {"key": "K", "provider": "env", "reference": "K", "ciphertext": "aGVsbG8="},
    {"key": "K", "provider": "env", "reference": "K", "secret_value": "x"},
    {"key": "K", "provider": "env", "reference": "K", "password": "x"},
    {"key": "K", "provider": "env", "reference": "K", "token": "x"},
])
def test_value_like_keys_rejected(smuggled):
    """Secret/env VALUES never sent to RISE: any value-like key is rejected."""
    with pytest.raises(SecretValueRejected):
        validate_secret_ref(smuggled)


def test_missing_fields_rejected():
    with pytest.raises(ValueError):
        validate_secret_ref({"key": "K", "provider": "env", "reference": ""})


def test_unknown_provider_rejected():
    with pytest.raises(ValueError):
        validate_secret_ref({"key": "K", "provider": "sticky-note", "reference": "desk"})


def test_redact_never_leaks_reference():
    safe = redact_for_log({"key": "K", "provider": "env", "reference": "arn:xxx"})
    assert "arn:xxx" not in str(safe) and "s3cr3t" not in str(safe)
