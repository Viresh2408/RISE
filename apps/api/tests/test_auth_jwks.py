"""Unit tests for RS256/JWKS JWT verification in deps/auth.py.

Covers the two behaviours called out by the Phase 2 auth-hardening task:
  * key rotation — an unknown ``kid`` forces exactly one JWKS cache refresh and
    the retried lookup succeeds;
  * invalid ``kid`` / ``alg`` rejection — tokens are never accepted when the
    signing key cannot be resolved or the algorithm has no matching verifier.

PyJWKClient is replaced with a small in-memory fake so no network access or
real Supabase project is required.
"""

from __future__ import annotations

from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException

from apps.api.src.deps import auth

JWKS_URL = "https://example.supabase.co/auth/v1/.well-known/jwks.json"
TENANT_ID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


def _rsa_key_pair():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return private_key, private_key.public_key()


def _mint(private_key, kid: str = "key-1") -> str:
    return jwt.encode(
        {"sub": "user-1", "tenant_id": TENANT_ID, "roles": ["approver"]},
        private_key,
        algorithm="RS256",
        headers={"kid": kid},
    )


class _FakeJWKClient:
    """Minimal stand-in for jwt.PyJWKClient backed by an in-memory key map."""

    def __init__(self, keys_by_kid: dict[str, object]) -> None:
        self.keys = keys_by_kid
        self.refresh_calls = 0

    def get_signing_key_from_jwt(self, token: str):
        kid = jwt.get_unverified_header(token).get("kid")
        if kid not in self.keys:
            raise jwt.PyJWKClientError(f"Unable to find a signing key that matches: {kid!r}")
        return SimpleNamespace(key=self.keys[kid])

    def get_signing_keys(self, refresh: bool = False):
        if refresh:
            self.refresh_calls += 1
        return [SimpleNamespace(key=key) for key in self.keys.values()]


class _RotatingJWKClient:
    """Fails the first lookup (stale cache), succeeds after a forced refresh."""

    def __init__(self, new_kid: str, new_key: object) -> None:
        self.new_kid = new_kid
        self.new_key = new_key
        self.refreshed = False
        self.refresh_calls = 0

    def get_signing_key_from_jwt(self, token: str):
        kid = jwt.get_unverified_header(token).get("kid")
        if kid == self.new_kid and self.refreshed:
            return SimpleNamespace(key=self.new_key)
        raise jwt.PyJWKClientError(f"Unable to find a signing key that matches: {kid!r}")

    def get_signing_keys(self, refresh: bool = False):
        if refresh:
            self.refresh_calls += 1
            self.refreshed = True
        return []


@pytest.fixture(autouse=True)
def _clear_jwks_cache():
    auth._JWKS_CLIENTS.clear()
    yield
    auth._JWKS_CLIENTS.clear()


@pytest.fixture
def rs256_env(monkeypatch):
    monkeypatch.setenv("RISE_TEST_MODE", "0")
    monkeypatch.delenv("SUPABASE_JWT_SECRET", raising=False)
    monkeypatch.setenv("SUPABASE_JWKS_URL", JWKS_URL)
    # Module-level constants are captured from .env at import time; clear the
    # fallback so deleting the env var actually disables that verifier.
    monkeypatch.setattr(auth, "SUPABASE_JWT_SECRET", None)


def test_rs256_token_with_known_kid_is_accepted(rs256_env):
    private_key, public_key = _rsa_key_pair()
    auth._JWKS_CLIENTS[JWKS_URL] = _FakeJWKClient({"key-1": public_key})

    payload = auth._verify_token(_mint(private_key, "key-1"))

    assert payload["sub"] == "user-1"
    assert payload["tenant_id"] == TENANT_ID


def test_unknown_kid_refreshes_once_then_succeeds(rs256_env):
    private_key, public_key = _rsa_key_pair()
    client = _RotatingJWKClient("key-rotated", public_key)
    auth._JWKS_CLIENTS[JWKS_URL] = client

    payload = auth._verify_token(_mint(private_key, "key-rotated"))

    assert payload["sub"] == "user-1"
    assert client.refresh_calls == 1


def test_unknown_kid_is_rejected_after_refresh(rs256_env):
    private_key, _ = _rsa_key_pair()
    client = _FakeJWKClient({})
    auth._JWKS_CLIENTS[JWKS_URL] = client

    with pytest.raises(HTTPException) as excinfo:
        auth._verify_token(_mint(private_key, "unknown-kid"))

    assert excinfo.value.status_code == 401
    assert excinfo.value.detail["code"] == "UNAUTHORIZED"
    assert client.refresh_calls == 1


def test_rs256_token_rejected_when_jwks_not_configured(monkeypatch):
    private_key, _ = _rsa_key_pair()
    monkeypatch.setenv("RISE_TEST_MODE", "0")
    monkeypatch.delenv("SUPABASE_JWT_SECRET", raising=False)
    monkeypatch.delenv("SUPABASE_JWKS_URL", raising=False)
    monkeypatch.setattr(auth, "SUPABASE_JWT_SECRET", None)
    monkeypatch.setattr(auth, "SUPABASE_JWKS_URL", None)

    with pytest.raises(HTTPException) as excinfo:
        auth._verify_token(_mint(private_key))

    assert excinfo.value.status_code == 401
    assert "SUPABASE_JWKS_URL is not configured" in excinfo.value.detail["message"]


def test_rs256_verifier_rejects_non_rs256_algorithm(rs256_env):
    hs256_token = jwt.encode(
        {"sub": "user-1", "tenant_id": TENANT_ID},
        "some-shared-secret",
        algorithm="HS256",
    )

    with pytest.raises(HTTPException) as excinfo:
        auth._verify_token_rs256(hs256_token, JWKS_URL)

    assert excinfo.value.status_code == 401
    assert "RS256 verification" in excinfo.value.detail["message"]


def test_hs256_token_rejected_when_only_jwks_configured(rs256_env):
    hs256_token = jwt.encode(
        {"sub": "user-1", "tenant_id": TENANT_ID},
        "some-shared-secret",
        algorithm="HS256",
    )

    with pytest.raises(HTTPException) as excinfo:
        auth._verify_token(hs256_token)

    assert excinfo.value.status_code == 401
    assert "SUPABASE_JWT_SECRET is not configured" in excinfo.value.detail["message"]
