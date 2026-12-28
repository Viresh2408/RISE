"""Authentication and Authorization Dependencies for RISE API.

Implements:
- Supabase JWT verification (HS256 via SUPABASE_JWT_SECRET, RS256 via SUPABASE_JWKS_URL).
- UserContext model carrying user_id, roles, and tenant_id extracted from JWT claims.
- ROLE_HIERARCHY: maps a minimum required role to the full set of roles that satisfy it.
- get_current_user(): FastAPI dependency that verifies the Bearer JWT and returns UserContext.
- require_role(min_role): FastAPI dependency factory enforcing RBAC; raises 403 on failure.
- verify_webhook_signature(source): factory dependency that dispatches to the real
  per-source verifiers (SNS/Alertmanager/GitHub/Slack) in
  ``apps.api.src.services.ingestion.signature_verifier``; it is not a stub.

JWT Algorithm Note
------------------
Supabase can issue either HS256 JWTs (shared-secret, legacy default) or RS256 JWTs
(asymmetric).  Configure the matching verifier:

- HS256: set SUPABASE_JWT_SECRET (Supabase → Settings → API → JWT Secret).
- RS256: set SUPABASE_JWKS_URL (e.g. https://<project>.supabase.co/auth/v1/.well-known/jwks.json).

When both are configured the token header's ``alg`` selects the verifier: an RS256
token is verified against the JWKS URL and an HS256 token against the shared secret.
Any other algorithm (including ``none``) is rejected.  If the token's algorithm has
no matching configuration the request fails closed with 401 — a token is never
accepted without signature verification.

RISE_TEST_MODE Safety
---------------------
RISE_TEST_MODE=1 skips signature verification.  Its use is constrained by a startup
guard in main.py (_assert_safe_test_mode) that raises RuntimeError if ENVIRONMENT is
not one of: local, test, development, dev, ci.  Unit tests set SUPABASE_JWT_SECRET
directly instead of relying on RISE_TEST_MODE — this is the preferred approach.

Tenant-ID Claim Precedence (deterministic, documented)
-------------------------------------------------------
Tenant ID is extracted in this fixed order; the first non-empty value wins:
  1. app_metadata.tenant_id  — primary location for Supabase custom claims
  2. tenant_id               — top-level claim (used in test tokens / simple setups)
  Missing or malformed trusted tenant claims are rejected. End-user-writable
  user_metadata is never an authorization source.

If two locations carry conflicting values, app_metadata.tenant_id wins.
This order is tested explicitly in test_auth_rbac.py::TestTenantIdPrecedence.

Environment Variables:
    SUPABASE_JWT_SECRET  - HS256 secret from Supabase project settings (required for
                           projects issuing HS256 tokens; see JWT Algorithm Note above).
    SUPABASE_JWKS_URL    - RS256 JWKS endpoint (required for projects issuing RS256
                           tokens; see JWT Algorithm Note above).
    RISE_TEST_MODE       - Set to "1" ONLY in local/CI environments.  The startup guard
                           in main.py enforces this restriction automatically.
    ENVIRONMENT          - Deployment environment name read by the startup guard.
"""

from __future__ import annotations

import os
import logging
import threading
import uuid
from typing import Any, Callable, Optional

import jwt
from fastapi import Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

#: HS256 JWT secret from Supabase project → Settings → API → JWT Secret.
#: Used for HS256 tokens.  See JWT Algorithm Note in module docstring.
SUPABASE_JWT_SECRET: Optional[str] = (os.getenv("SUPABASE_JWT_SECRET") or "").strip() or None

#: RS256 JWKS endpoint (e.g. .../auth/v1/.well-known/jwks.json).
#: Used for RS256 tokens.  See JWT Algorithm Note in module docstring.
SUPABASE_JWKS_URL: Optional[str] = (os.getenv("SUPABASE_JWKS_URL") or "").strip() or None

#: When "1", signature verification is skipped.
#: ONLY safe in local/CI — enforced by main.py startup guard.
RISE_TEST_MODE: bool = os.getenv("RISE_TEST_MODE", "0") == "1"

# Supabase stores RISE custom claims inside app_metadata.
_ROLES_CLAIM_PARENT = "app_metadata"
_ALT_ROLES_CLAIM = "roles"  # Top-level fallback (supported in test tokens).

# ---------------------------------------------------------------------------
# Role Hierarchy
# ---------------------------------------------------------------------------

#: Maps a *minimum* required role to the complete set of roles that satisfy it.
#: E.g. require_role("engineer") allows engineer, approver, and admin — not viewer.
ROLE_HIERARCHY: dict[str, set[str]] = {
    "viewer":   {"viewer", "engineer", "approver", "admin"},
    "engineer": {"engineer", "approver", "admin"},
    "approver": {"approver", "admin"},
    "admin":    {"admin"},
}

VALID_ROLES = frozenset(ROLE_HIERARCHY.keys())

# ---------------------------------------------------------------------------
# User Context
# ---------------------------------------------------------------------------


class UserContext(BaseModel):
    """Authenticated user context extracted from a verified Supabase JWT."""

    user_id: str = Field(description="Subject claim (UUID) from the JWT.")
    roles: list[str] = Field(description="RISE RBAC roles assigned to this user.")
    tenant_id: str = Field(description="Tenant UUID resolved via documented precedence order.")


# ---------------------------------------------------------------------------
# Claim Extraction Helpers
# ---------------------------------------------------------------------------

_TENANT_FALLBACK = "00000000-0000-0000-0000-000000000001"


def _extract_roles(payload: dict) -> list[str]:
    """Extract RISE roles from JWT payload.

    Precedence:
      1. app_metadata.roles  — canonical location for Supabase custom claims.
      2. roles               — top-level claim (used in test tokens).
      3. ["viewer"]          — least-privilege default.
    """
    app_meta = payload.get(_ROLES_CLAIM_PARENT, {})
    if isinstance(app_meta, dict):
        roles = app_meta.get("roles", [])
        if roles:
            return list(roles)
    direct = payload.get(_ALT_ROLES_CLAIM, [])
    if direct:
        return list(direct)
    return ["viewer"]


def _extract_tenant_id(payload: dict) -> str:
    """Extract tenant_id from JWT payload using a fixed, deterministic precedence.

    Precedence order (first non-empty string wins):
      1. app_metadata.tenant_id  — primary custom-claim location in Supabase.
      2. tenant_id               — top-level claim (test tokens / simple setups).
      Missing claims return an internal sentinel that get_current_user rejects.
      user_metadata is end-user writable and cannot grant tenant access.

    If a malicious or malformed token carries different values in two of these
    locations, app_metadata always wins because it requires service-role
    privileges to write, whereas user_metadata is writable by the end user.

    This order is tested explicitly in TestTenantIdPrecedence.
    """
    # 1. app_metadata.tenant_id (highest trust — Supabase service-role controlled)
    app_meta = payload.get("app_metadata", {})
    if isinstance(app_meta, dict):
        val = app_meta.get("tenant_id", "")
        if val:
            return str(val)

    # 2. top-level tenant_id claim
    val = payload.get("tenant_id", "")
    if val:
        return str(val)

    # End users may edit user_metadata in Supabase. It is not an authorization
    # source, even when no higher-trust tenant claim was provided.
    return _TENANT_FALLBACK


# ---------------------------------------------------------------------------
# JWT Verification
# ---------------------------------------------------------------------------


def _verify_token_hs256(token: str, secret: str) -> dict:
    """Verify and decode a Supabase HS256 JWT.

    Audience verification is skipped because Supabase encodes the audience as
    "authenticated" or the project URL, which varies per project configuration
    and is not meaningful for RBAC enforcement.

    Clock-skew leeway of 30 seconds is applied to exp/iat to handle minor
    clock drift between the issuing Supabase server and this service.

    Raises:
        jwt.PyJWTError: if the token is expired, tampered, or otherwise invalid.
    """
    return jwt.decode(
        token,
        key=secret,
        algorithms=["HS256"],
        options={
            "verify_exp": True,
            "verify_iat": True,
            "verify_aud": False,  # Supabase audience value varies per project
            "leeway": 30,
        },
    )


def _decode_without_verification(token: str) -> dict:
    """Decode JWT claims without signature verification.

    Called ONLY when RISE_TEST_MODE=1.  The startup guard in main.py
    (_assert_safe_test_mode) guarantees this cannot execute in staging/prod.
    """
    return jwt.decode(
        token,
        options={"verify_signature": False},  # nosemgrep: python.jwt.security.unverified-jwt-decode.unverified-jwt-decode
        algorithms=["HS256", "RS256"],
    )


#: Cache of PyJWKClient instances keyed by JWKS URL.  Construction is guarded by
#: a lock; PyJWKClient itself caches keys internally for ``_JWKS_CACHE_LIFESPAN_SECONDS``.
_JWKS_CLIENTS: dict[str, jwt.PyJWKClient] = {}
_JWKS_CLIENTS_LOCK = threading.Lock()
_JWKS_CACHE_LIFESPAN_SECONDS = 300


def _get_jwks_client(jwks_url: str) -> jwt.PyJWKClient:
    """Return a cached PyJWKClient for *jwks_url*, creating it on first use."""
    client = _JWKS_CLIENTS.get(jwks_url)
    if client is None:
        with _JWKS_CLIENTS_LOCK:
            client = _JWKS_CLIENTS.get(jwks_url)
            if client is None:
                client = jwt.PyJWKClient(
                    jwks_url,
                    cache_keys=True,
                    lifespan=_JWKS_CACHE_LIFESPAN_SECONDS,
                )
                _JWKS_CLIENTS[jwks_url] = client
    return client


def _signing_key_for_token(token: str, jwks_url: str) -> Any:
    """Resolve the RS256 signing key for *token* from the JWKS endpoint.

    On an unknown ``kid`` (the normal symptom of provider key rotation) the
    cached key set is force-refreshed exactly once and the lookup retried.  If
    the key still cannot be resolved, the original ``PyJWKClientError`` is
    re-raised so the caller fails closed.
    """
    client = _get_jwks_client(jwks_url)
    try:
        return client.get_signing_key_from_jwt(token).key
    except jwt.PyJWKClientError:
        client.get_signing_keys(refresh=True)
        return client.get_signing_key_from_jwt(token).key


def _unauthorized(message: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail={"code": "UNAUTHORIZED", "message": message, "details": {}},
    )


def _verify_token_rs256(token: str, jwks_url: str) -> dict:
    """Verify and decode a Supabase RS256 JWT using the configured JWKS endpoint.

    The ``alg`` header is checked explicitly *before* decoding to prevent
    algorithm-confusion attacks (e.g. swapping RS256 for HS256/none).  Only
    RS256 is passed to ``jwt.decode`` as an accepted algorithm.

    Raises:
        jwt.PyJWTError: if the token is expired, tampered, or otherwise invalid.
        jwt.PyJWKClientError: if no signing key can be resolved for the token.
    """
    header = jwt.get_unverified_header(token)
    if header.get("alg") != "RS256":
        raise _unauthorized("JWT algorithm is not accepted for RS256 verification.")

    signing_key = _signing_key_for_token(token, jwks_url)
    return jwt.decode(
        token,
        key=signing_key,
        algorithms=["RS256"],
        options={
            "verify_exp": True,
            "verify_iat": True,
            "verify_aud": False,  # Supabase audience value varies per project
            "leeway": 30,
        },
    )


def _verify_token(token: str) -> dict:
    """Verify a JWT and return its decoded payload.

    Verification strategy (evaluated in order):

    1. RISE_TEST_MODE=1  — skip signature verification.  Only reachable in
       local/CI because main.py refuses to start otherwise.

    2. The token header's ``alg`` selects the verifier:
       - ``RS256`` — verified against SUPABASE_JWKS_URL.  Fails closed if the
         JWKS URL is not configured.
       - ``HS256`` — verified against SUPABASE_JWT_SECRET.  Fails closed if the
         secret is not configured.
       - anything else (including ``none``) — rejected.

    3. If the selected verifier is unconfigured — FAIL CLOSED.  Reject the
       request rather than accept an unverified token.  The startup guard in
       main.py (_validate_auth_configuration) refuses to boot when neither
       SUPABASE_JWT_SECRET nor SUPABASE_JWKS_URL is set, so this branch is
       defense-in-depth for a bypassed guard, never a dev shortcut.

    Raises:
        HTTPException 401: if the token is invalid, expired, malformed, uses an
            unsupported algorithm, or no matching verifier is configured.
    """
    test_mode = os.getenv("RISE_TEST_MODE", "1" if RISE_TEST_MODE else "0") == "1"
    if test_mode:
        try:
            return _decode_without_verification(token)
        except jwt.DecodeError as exc:
            raise _unauthorized(f"Malformed JWT: {exc}") from exc

    secret = (os.getenv("SUPABASE_JWT_SECRET", SUPABASE_JWT_SECRET or "") or "").strip()
    jwks_url = (os.getenv("SUPABASE_JWKS_URL", SUPABASE_JWKS_URL or "") or "").strip()

    try:
        header = jwt.get_unverified_header(token)
    except jwt.DecodeError as exc:
        raise _unauthorized(f"Malformed JWT: {exc}") from exc

    alg = header.get("alg")
    try:
        if alg == "RS256":
            if not jwks_url:
                logger.error(
                    "Received an RS256 token but SUPABASE_JWKS_URL is not configured. "
                    "Refusing to authenticate without signature verification."
                )
                raise _unauthorized(
                    "RS256 tokens are not accepted: SUPABASE_JWKS_URL is not configured."
                )
            return _verify_token_rs256(token, jwks_url)

        if alg == "HS256":
            if not secret:
                logger.error(
                    "Received an HS256 token but SUPABASE_JWT_SECRET is not configured. "
                    "Refusing to authenticate without signature verification."
                )
                raise _unauthorized(
                    "HS256 tokens are not accepted: SUPABASE_JWT_SECRET is not configured."
                )
            return _verify_token_hs256(token, secret)
    except HTTPException:
        raise
    except jwt.ExpiredSignatureError as exc:
        raise _unauthorized("Token has expired.") from exc
    except jwt.InvalidSignatureError as exc:
        raise _unauthorized("Token signature is invalid.") from exc
    except jwt.PyJWKClientError as exc:
        raise _unauthorized("Unable to resolve a signing key for this token.") from exc
    except jwt.InvalidAlgorithmError as exc:
        raise _unauthorized("JWT algorithm is not accepted.") from exc
    except jwt.DecodeError as exc:
        raise _unauthorized(f"Malformed JWT: {exc}") from exc
    except jwt.PyJWTError as exc:
        raise _unauthorized("Authentication failed.") from exc

    logger.error("Rejected JWT with unsupported algorithm %r.", alg)
    raise _unauthorized(f"Unsupported JWT algorithm: {alg!r}.")


# ---------------------------------------------------------------------------
# FastAPI Dependencies
# ---------------------------------------------------------------------------


async def get_current_user(
    authorization: Optional[str] = Header(None),
) -> UserContext:
    """FastAPI dependency: extract and verify the Bearer JWT, return UserContext.

    Raises:
        HTTPException 401: missing header, invalid token, or expired token.
    """
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "UNAUTHORIZED",
                "message": "Missing or invalid authorization token",
                "details": {},
            },
        )

    raw_token = authorization.split(" ", 1)[1].strip()
    if not raw_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "UNAUTHORIZED",
                "message": "Bearer token is empty",
                "details": {},
            },
        )

    payload = _verify_token(raw_token)

    user_id: str = payload.get("sub", "")
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "UNAUTHORIZED",
                "message": "JWT is missing 'sub' claim",
                "details": {},
            },
        )

    roles = _extract_roles(payload)
    tenant_id = _extract_tenant_id(payload)
    if tenant_id == _TENANT_FALLBACK:
        raise HTTPException(401, detail={"code": "UNAUTHORIZED", "message": "A trusted tenant claim is required", "details": {}})
    try:
        tenant_id = str(uuid.UUID(tenant_id))
    except (ValueError, TypeError) as exc:
        raise HTTPException(401, detail={"code": "UNAUTHORIZED", "message": "Invalid tenant identity", "details": {}}) from exc

    return UserContext(user_id=user_id, roles=roles, tenant_id=tenant_id)


def require_role(min_role: str) -> Callable:
    """FastAPI dependency factory: enforce RBAC minimum role.

    Usage::

        @router.post("/some-endpoint")
        async def handler(user: UserContext = Depends(require_role("approver"))):
            ...

    Args:
        min_role: The minimum RISE role required.  One of: viewer, engineer,
                  approver, admin.  Any role higher in the hierarchy also passes.

    Returns:
        A FastAPI dependency callable that yields the authenticated UserContext.

    Raises:
        ValueError: at decoration time if min_role is not a known role.
        HTTPException 403: at request time if the user's roles do not satisfy
                           the minimum, with details.required_min_role and
                           details.user_roles fields for debugging.
    """
    if min_role not in ROLE_HIERARCHY:
        raise ValueError(
            f"Unknown role '{min_role}'. Valid roles: {sorted(ROLE_HIERARCHY.keys())}"
        )

    allowed_roles: set[str] = ROLE_HIERARCHY[min_role]

    async def _role_checker(
        user: UserContext = Depends(get_current_user),
    ) -> UserContext:
        user_roles = set(user.roles)
        if not (user_roles & allowed_roles):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "FORBIDDEN",
                    "message": (
                        f"Insufficient permissions. Required role: {min_role}+ "
                        f"(your roles: {sorted(user_roles)})"
                    ),
                    "details": {
                        "required_min_role": min_role,
                        "user_roles": sorted(user_roles),
                    },
                },
            )
        return user

    _role_checker.__name__ = f"require_role_{min_role}"
    return _role_checker


def verify_webhook_signature(source: str) -> Callable:
    """FastAPI dependency for webhook signature verification.

    Delegates to the dedicated verifiers in
    `apps.api.src.services.ingestion.signature_verifier`.

    Args:
        source: One of 'cloudwatch', 'alertmanager', 'github', 'slack'.
    """
    from apps.api.src.services.ingestion.signature_verifier import (
        get_alertmanager_verifier,
        get_github_verifier,
        get_slack_verifier,
        get_sns_verifier,
    )

    verifiers = {
        "cloudwatch": get_sns_verifier,
        "alertmanager": get_alertmanager_verifier,
        "github": get_github_verifier,
        "slack": get_slack_verifier,
    }

    verifier_getter = verifiers.get(source)

    async def _verifier(request: Request) -> bool:
        if verifier_getter:
            verifier = verifier_getter()
            body = await request.body()
            await verifier.verify(request, body)
        return True

    _verifier.__name__ = f"verify_webhook_{source}"
    return _verifier
