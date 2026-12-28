import sys
import os
from pathlib import Path

root_dir = Path(__file__).resolve().parents[3]
rise_core_dir = root_dir / "packages" / "rise-core"
if str(root_dir) not in sys.path:
    sys.path.insert(0, str(root_dir))
if str(rise_core_dir) not in sys.path:
    sys.path.insert(0, str(rise_core_dir))

from dotenv import load_dotenv
env_path = root_dir / ".env"
if env_path.exists():
    load_dotenv(dotenv_path=env_path, override=False)



def _assert_safe_test_mode() -> None:
    """Refuse to start if RISE_TEST_MODE=1 outside a local/test environment.

    RISE_TEST_MODE skips Supabase JWT signature verification entirely.  It
    exists solely for unit tests and must *never* reach staging or production.

    Safe environments (case-insensitive):
        local, test, development, dev, ci

    Any other ENVIRONMENT value (staging, production, prod, release, …) causes
    a hard RuntimeError at import time so the process exits before accepting
    a single request.

    Environment variables read:
        RISE_TEST_MODE  – "1" to enable test mode (default "0").
        ENVIRONMENT     – deployment environment name (default "local").
    """
    test_mode = os.getenv("RISE_TEST_MODE", "0") == "1"
    if not test_mode:
        return  # nothing to check

    _SAFE_ENVIRONMENTS = {"local", "test", "development", "dev", "ci"}
    environment = os.getenv("ENVIRONMENT", "local").lower().strip()

    if environment not in _SAFE_ENVIRONMENTS:
        raise RuntimeError(
            f"SECURITY VIOLATION: RISE_TEST_MODE=1 is set but ENVIRONMENT='{environment}' "
            f"is not a recognised safe environment ({', '.join(sorted(_SAFE_ENVIRONMENTS))}). "
            "JWT signature verification is disabled — refusing to start. "
            "Unset RISE_TEST_MODE before deploying to non-local environments."
        )


import hashlib
import json
import time

_CACHE_DIR = root_dir / ".cache"
_PROBE_CACHE_FILE = _CACHE_DIR / "github_scope_probe.json"
_DEFAULT_PROBE_TTL_SECONDS = 3600  # 1 hour TTL default


def _get_cached_scope_probe(token: str, owner: str, repo: str, ttl_seconds: int) -> bool:
    """Check if a valid, non-expired scope probe result exists in cache for this token and repo."""
    try:
        if not _PROBE_CACHE_FILE.is_file():
            return False
        with open(_PROBE_CACHE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        if (
            data.get("token_hash") == token_hash
            and data.get("repo") == f"{owner}/{repo}"
            and data.get("is_valid") is True
        ):
            cached_time = data.get("timestamp", 0)
            if time.time() - cached_time < ttl_seconds:
                return True
    except Exception:
        pass
    return False


def _save_cached_scope_probe(token: str, owner: str, repo: str) -> None:
    """Save successful scope probe outcome to local durable cache."""
    try:
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        cache_data = {
            "token_hash": token_hash,
            "repo": f"{owner}/{repo}",
            "is_valid": True,
            "timestamp": time.time(),
        }
        with open(_PROBE_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(cache_data, f, indent=2)
    except Exception:
        pass


def _validate_github_configuration() -> None:
    """Validate GitHub integration credentials and write scopes on startup to fail loudly if misconfigured."""
    environment = os.getenv("ENVIRONMENT", "local").lower().strip()
    token = os.getenv("GITHUB_TOKEN", "").strip()
    owner = os.getenv("GITHUB_OWNER", "Viresh2408")
    repo = os.getenv("GITHUB_REPO", "RISE")

    # In production/staging (or when GITHUB_TOKEN is provided), ensure integration credentials and write scopes are valid
    is_prod_env = environment in ("production", "prod", "staging")
    has_token = bool(token and len(token) > 10 and not token.startswith("your_"))

    # Only GITHUB_TOKEN is consumed by repo_scanner, github_service, and
    # verification. Do not accept GITHUB_APP_ID/PRIVATE_KEY alone until
    # installation-token minting is implemented.
    if is_prod_env and not has_token:
        raise RuntimeError(
            f"CONFIGURATION ERROR: ENVIRONMENT='{environment}' requires a valid GITHUB_TOKEN credential. "
            "GitHub App installation-token minting is not implemented yet. "
            "Failing startup loudly to prevent runtime failure during incident remediation."
        )

    if has_token:
        # Skip the network probe in local/dev/test environments to avoid blocking
        # startup with synchronous httpx calls. The probe only matters in
        # staging/production where a misconfigured token would block real incident
        # remediation. Local developers have already proven the token works.
        if not is_prod_env:
            return
        try:
            import httpx
            resp = httpx.get(
                f"https://api.github.com/repos/{owner}/{repo}",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/vnd.github+json",
                    "User-Agent": "RISE-Startup-Validator",
                },
                timeout=5.0,
            )
            if resp.status_code == 401:
                raise RuntimeError(
                    "CONFIGURATION ERROR: GITHUB_TOKEN is invalid or expired (HTTP 401 Unauthorized from GitHub API)."
                )
            if resp.status_code == 404:
                raise RuntimeError(
                    f"CONFIGURATION ERROR: Repository {owner}/{repo} was not found or GITHUB_TOKEN has no access (HTTP 404)."
                )

            # Inspect X-OAuth-Scopes header (present on OAuth and classic tokens)
            oauth_scopes = resp.headers.get("x-oauth-scopes", "")
            if oauth_scopes:
                scopes_list = [s.strip() for s in oauth_scopes.split(",")]
                has_write_scope = any(s in ("repo", "public_repo", "write:discussion") for s in scopes_list)
                if not has_write_scope:
                    raise RuntimeError(
                        f"CONFIGURATION ERROR: GITHUB_TOKEN lacks required repository write scope. "
                        f"Found X-OAuth-Scopes: '{oauth_scopes}'. Required: 'repo' or 'public_repo' to open PRs and push commits."
                    )
            else:
                # Fine-grained PATs do not return x-oauth-scopes header, and GET /repos permissions reflects user role
                # rather than fine-grained token-level restrictions.
                # Check cache first to avoid unbounded real GitHub API probe calls on every restart/redeploy.
                ttl_seconds = int(os.getenv("GITHUB_SCOPE_PROBE_TTL_SECONDS", str(_DEFAULT_PROBE_TTL_SECONDS)))
                if _get_cached_scope_probe(token, owner, repo, ttl_seconds):
                    return

                # Send a probe to POST /repos/{owner}/{repo}/pulls to definitively verify pull_requests:write permission.
                probe_resp = httpx.post(
                    f"https://api.github.com/repos/{owner}/{repo}/pulls",
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Accept": "application/vnd.github+json",
                        "User-Agent": "RISE-Startup-Validator",
                    },
                    json={
                        "title": "RISE startup scope verification probe",
                        "head": "rise-startup-scope-probe-nonexistent",
                        "base": "main",
                    },
                    timeout=5.0,
                )
                if probe_resp.status_code == 403:
                    raise RuntimeError(
                        f"CONFIGURATION ERROR: GITHUB_TOKEN fine-grained PAT lacks 'pull_requests:write' permission. "
                        f"GitHub rejected POST /repos/{owner}/{repo}/pulls with HTTP 403 Forbidden: {probe_resp.text}. "
                        "Refusing to start."
                    )
                if probe_resp.status_code in (422, 201):
                    # Verify 422 specifically confirms validation on head branch
                    if probe_resp.status_code == 422:
                        probe_data = probe_resp.json() if probe_resp.content else {}
                        errors = probe_data.get("errors", [])
                        is_head_err = any(isinstance(e, dict) and e.get("field") == "head" for e in errors)
                        msg = probe_data.get("message", "")
                        if not is_head_err and "Validation Failed" not in msg and "head" not in str(probe_data):
                            raise RuntimeError(
                                f"CONFIGURATION ERROR: GITHUB_TOKEN probe returned unexpected 422 error: {probe_resp.text}"
                            )
                    # Cache successful probe result
                    _save_cached_scope_probe(token, owner, repo)
                else:
                    raise RuntimeError(
                        f"CONFIGURATION ERROR: Unexpected response from GitHub pulls endpoint (HTTP {probe_resp.status_code}): {probe_resp.text}"
                    )
        except RuntimeError:
            raise
        except Exception as e:
            if is_prod_env:
                raise RuntimeError(
                    f"CONFIGURATION ERROR: Failed to verify GitHub credentials on startup: {e}"
                ) from e


def _validate_mcp_configuration() -> None:
    """Validate MCP transport configuration on startup.

    Production and staging startup must reject write-enabled mocked MCP transports.
    Until out-of-process MCP isolation exists, autonomous production remediation is blocked.
    """
    environment = os.getenv("ENVIRONMENT", "local").lower().strip()
    is_prod_env = environment in ("production", "prod", "staging")

    if is_prod_env:
        if os.getenv("RISE_ALLOW_MCP_TEST_MOCKS", "0") == "1":
            raise RuntimeError(
                f"SECURITY VIOLATION: RISE_ALLOW_MCP_TEST_MOCKS=1 is forbidden in ENVIRONMENT='{environment}'. "
                "Write-enabled mocked MCP transports cannot run in staging or production."
            )


def _validate_auth_configuration() -> None:
    """Refuse to start if JWT signatures cannot be verified.

    Fail closed: unless RISE_TEST_MODE=1 (a test/CI-only bypass already constrained
    by _assert_safe_test_mode above), at least one JWT verifier must be configured
    so incoming Bearer tokens can have their signatures verified:

      - SUPABASE_JWT_SECRET — HS256 shared-secret verification.
      - SUPABASE_JWKS_URL   — RS256 asymmetric verification via JWKS.

    A missing verifier previously caused deps/auth.py to "warn and fall through",
    accepting unverified tokens; that hole is closed here by refusing to boot in
    any environment.

    Environment variables read:
        RISE_TEST_MODE       – "1" enables the test-only signature bypass.
        SUPABASE_JWT_SECRET  – HS256 secret from Supabase → Settings → API → JWT Secret.
        SUPABASE_JWKS_URL    – RS256 JWKS endpoint (…/.well-known/jwks.json).
    """
    test_mode = os.getenv("RISE_TEST_MODE", "0") == "1"
    if test_mode:
        return  # test-mode bypass is already environment-guarded by _assert_safe_test_mode

    secret = os.getenv("SUPABASE_JWT_SECRET", "").strip()
    jwks_url = os.getenv("SUPABASE_JWKS_URL", "").strip()
    if not secret and not jwks_url:
        raise RuntimeError(
            "CONFIGURATION ERROR: SUPABASE_JWT_SECRET is not set and SUPABASE_JWKS_URL is not "
            "set and RISE_TEST_MODE is off. JWT signatures cannot be verified — refusing to "
            "start. Set SUPABASE_JWT_SECRET (HS256 secret from Supabase → Settings → API → JWT "
            "Secret) or SUPABASE_JWKS_URL (RS256 JWKS endpoint), or set RISE_TEST_MODE=1 in a "
            "local/CI environment."
        )


# Run the guards before anything else is imported so misconfigured deploys fail immediately
_assert_safe_test_mode()
_validate_auth_configuration()
_validate_github_configuration()
_validate_mcp_configuration()


import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from apps.api.src.middleware.envelope import (
    http_exception_handler,
    validation_exception_handler,
)
from apps.api.src.routers import ALL_ROUTERS
from apps.api.src.services.github_monitor import run_github_monitor
from apps.api.src.services.detection.monitor_loop import run_detection_loop
from apps.api.src.services.repo_monitor import run_repo_monitor_loop
import logging
_lifespan_logger = logging.getLogger(__name__)


def _event_consumer_enabled() -> bool:
    """Whether this process should run the in-process stream:events consumer."""
    return os.getenv("EVENT_CONSUMER_ENABLED", "1").strip().lower() not in {
        "0", "false", "no", "off",
    }


@asynccontextmanager
async def _lifespan(app: FastAPI):
    """FastAPI lifespan — start monitors on boot, cancel on shutdown."""
    if os.getenv("ENVIRONMENT", "local").strip().lower() in {"test", "ci"}:
        yield
        return
    interval = int(os.getenv("GITHUB_MONITOR_INTERVAL_SECONDS", "60"))
    monitor_task = asyncio.create_task(run_github_monitor(interval_seconds=interval))
    _lifespan_logger.info("[Lifespan] GitHub monitor started (interval=%ds)", interval)
    detect_interval = int(os.getenv("DETECTION_LOOP_INTERVAL_SECONDS", "60"))
    detection_task = asyncio.create_task(run_detection_loop(interval_seconds=detect_interval))
    _lifespan_logger.info("[Lifespan] Detection loop started (interval=%ds)", detect_interval)
    # A dedicated worker Deployment consumes stream:events in production. Keep
    # the in-process consumer for local/dev unless explicitly disabled, so an
    # API replica and the worker never race the same group unnecessarily.
    consumer_enabled = _event_consumer_enabled()
    consumer_task = asyncio.create_task(_run_event_consumer()) if consumer_enabled else None
    if consumer_enabled:
        _lifespan_logger.info("[Lifespan] Event consumer started (stream:events -> graph)")
    else:
        _lifespan_logger.info(
            "[Lifespan] In-process event consumer disabled; run the standalone worker"
        )
    repo_interval = int(os.getenv("REPO_MONITOR_INTERVAL_SECONDS", "300"))
    repo_task = asyncio.create_task(run_repo_monitor_loop(interval_seconds=repo_interval))
    _lifespan_logger.info("[Lifespan] Repo monitor started (interval=%ds)", repo_interval)
    try:
        yield
    finally:
        tasks = [
            (monitor_task, "GitHub monitor"),
            (detection_task, "Detection loop"),
            (consumer_task, "Event consumer"),
            (repo_task, "Repo monitor"),
        ]
        for task, name in tasks:
            if task is None:
                continue
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            _lifespan_logger.info("[Lifespan] %s stopped.", name)


def _consume_events_once(redis_client, checkpointer) -> int:
    """Run one event-consumer poll with a DB session for reference validation.

    The session is created inside the worker thread because SQLAlchemy sessions
    are not thread-safe. Without it the consumer silently skips
    ``_validate_persisted_references`` and could start a graph run for an
    envelope whose persisted tenant/incident/event rows disagree.
    """
    from apps.agents.src.workers.event_consumer import consume_once
    from db.session import SessionLocal

    db = SessionLocal()
    try:
        return consume_once(redis_client, checkpointer=checkpointer, db=db)
    finally:
        db.close()


async def _run_event_consumer() -> None:
    """Lifespan worker: durable stream:events -> agent-graph consumer (WS-7).

    XACK-after-processing, reclaim, idempotency, DLQ and PostgresSaver all live
    in apps.agents.src.workers.event_consumer. Redis/checkpointer outages are
    logged with backoff — they must not crash the API process.
    """
    backoff_s = 5.0
    checkpointer = None
    redis_client = None
    while True:
        try:
            if redis_client is None:
                import redis as _redis
                redis_client = _redis.Redis.from_url(
                    os.getenv("REDIS_URL", "redis://localhost:6379/0"),
                    decode_responses=False)
                redis_client.ping()
            if checkpointer is None:
                from apps.agents.src.workers.event_consumer import get_checkpointer
                checkpointer = await asyncio.to_thread(get_checkpointer)
            await asyncio.to_thread(_consume_events_once, redis_client, checkpointer)
            backoff_s = 5.0
            await asyncio.sleep(float(os.getenv("EVENT_CONSUMER_POLL_SECONDS", "2")))
        except asyncio.CancelledError:
            break
        except Exception as exc:
            _lifespan_logger.warning("[Lifespan] Event consumer error (retry in %.0fs): %s", backoff_s, exc)
            redis_client = None
            checkpointer = None
            await asyncio.sleep(backoff_s)
            backoff_s = min(backoff_s * 2, 120.0)


app = FastAPI(
    title="RISE API",
    description="RISE — Autonomous Incident Remediation System API",
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
    lifespan=_lifespan,
)

from fastapi.middleware.cors import CORSMiddleware

# CORS: serve an explicit allow-list of origins from the environment.
# CORS_ALLOWED_ORIGINS is a comma-separated list; it defaults to the local dev
# dashboard origin. A wildcard ("*") is intentionally NOT used — it is invalid
# alongside allow_credentials=True and would expose the credentialed API to any origin.
_cors_origins = [
    origin.strip()
    for origin in os.getenv("CORS_ALLOWED_ORIGINS", "http://localhost:3000").split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Exception handlers for standard envelope response
app.add_exception_handler(StarletteHTTPException, http_exception_handler)
app.add_exception_handler(RequestValidationError, validation_exception_handler)

from mcp_client.lock import ResourceLockUnavailableError
from apps.api.src.middleware.envelope import resource_lock_exception_handler
app.add_exception_handler(ResourceLockUnavailableError, resource_lock_exception_handler)

# Include all routers under /api/v1 prefix (health checks also available at root)
for r in ALL_ROUTERS:
    app.include_router(r, prefix="/api/v1")
    if r.prefix in ("", "/healthz", "/readyz"):
        app.include_router(r)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("apps.api.src.main:app", host="0.0.0.0", port=8000, reload=True)
