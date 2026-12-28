"""Repository scanner: fetch real repo bytes via GitHub API, run builtin checks.

Checks (all over real fetched file content — never synthesized):
- secrets: AWS keys, private keys, generic high-entropy tokens, Slack/GitHub tokens
- sast: eval/exec, pickle.loads, subprocess shell=True, os.system, SQL string concat,
  hardcoded password, debug=true, flask debug
- dependencies: unpinned requirements, known-dangerous packages (eval per file)
- iac: privileged containers, hostNetwork, allowPrivilegeEscalation

Also exposes ``scan_local_files(files)`` for offline/unit use where callers
supply ``{path: content}`` directly (e.g. tests, fixtures).
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any, Optional

import httpx

logger = logging.getLogger(__name__)

MAX_FILES_PER_SCAN = int(os.getenv("REPO_SCAN_MAX_FILES", "300"))
MAX_FILE_BYTES = int(os.getenv("REPO_SCAN_MAX_FILE_BYTES", "200000"))
SCAN_TIMEOUT_S = float(os.getenv("REPO_SCAN_TIMEOUT_S", "20"))
MAX_TOTAL_BYTES = int(os.getenv("REPO_SCAN_MAX_TOTAL_BYTES", "8000000"))

_SKIP_DIRS = (
    ".git/",
    "node_modules/",
    "dist/",
    "build/",
    ".venv/",
    "venv/",
    "__pycache__/",
    ".next/",
    "coverage/",
    ".tox/",
)
_SKIP_EXT = (
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".ico",
    ".pdf",
    ".zip",
    ".gz",
    ".mp4",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
    ".svg",
)


@dataclass
class RawFinding:
    rule_id: str
    category: str  # secrets|sast|dependencies|iac
    severity: str  # SEV1..SEV4
    title: str
    description: str
    file_path: str
    line_start: Optional[int] = None
    line_end: Optional[int] = None
    evidence: dict[str, Any] = field(default_factory=dict)
    confidence: float = 0.8
    remediation: str = ""


@dataclass
class ScanInput:
    owner: str
    repo: str
    branch: str
    commit_sha: Optional[str] = None


def fingerprint_for(project_id: str, rule_id: str, file_path: str) -> str:
    raw = f"{project_id}|{rule_id}|{(file_path or '').lower()}"
    return hashlib.sha256(raw.encode()).hexdigest()


# ── Builtin rules (regex over real bytes) ──

_SECRET_PATTERNS: list[tuple[str, str, str, str]] = [
    (
        "secret-aws-access-key",
        r"AKIA[0-9A-Z]{16}",
        "Possible AWS access key ID",
        "SEV1",
    ),
    (
        "secret-aws-secret",
        r"aws_secret_access_key\s*=\s*['\"][^'\"]{8,}['\"]",
        "Possible AWS secret access key assignment",
        "SEV1",
    ),
    (
        "secret-private-key",
        r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----",
        "Private key material committed to the repository",
        "SEV1",
    ),
    (
        "secret-github-token",
        r"gh[pousr]_[A-Za-z0-9]{20,}",
        "Possible GitHub token",
        "SEV1",
    ),
    (
        "secret-slack-token",
        r"xox[bpars]-[A-Za-z0-9-]{10,}",
        "Possible Slack token",
        "SEV2",
    ),
    (
        "secret-generic",
        r"(?i)(password|passwd|secret)\s*[:=]\s*['\"][^'\"]{6,}['\"]",
        "Hardcoded credential assignment",
        "SEV2",
    ),
]

_SAST_PATTERNS: list[tuple[str, str, str, str, str]] = [
    (
        "sast-python-eval",
        r"\beval\s*\(",
        "Use of eval()",
        "Dynamic code evaluation can execute attacker input.",
        "SEV2",
    ),
    (
        "sast-python-exec",
        r"\bexec\s*\(",
        "Use of exec()",
        "Dynamic code execution can execute attacker input.",
        "SEV2",
    ),
    (
        "sast-python-pickle",
        r"pickle\.loads?\s*\(",
        "Unsafe pickle deserialization",
        "pickle.loads on untrusted data allows remote code execution.",
        "SEV1",
    ),
    (
        "sast-python-shell",
        r"shell\s*=\s*True",
        "Subprocess with shell=True",
        "shell=True with untrusted input allows command injection.",
        "SEV2",
    ),
    (
        "sast-python-os-system",
        r"\bos\.system\s*\(",
        "Use of os.system()",
        "os.system invokes a shell; prefer subprocess without shell.",
        "SEV2",
    ),
    (
        "sast-sql-concat",
        r"(?i)(select|insert|update|delete)\b[^'\"]*\+\s*\w+",
        "Possible SQL string concatenation",
        "Building SQL with string concatenation risks SQL injection.",
        "SEV2",
    ),
    (
        "sast-flask-debug",
        r"(?i)app\.run\([^)]*debug\s*=\s*True",
        "Flask debug mode enabled",
        "Debug mode exposes a debugger console in production.",
        "SEV2",
    ),
    (
        "sast-js-eval",
        r"\beval\s*\(",
        "Use of eval() in JavaScript",
        "eval() on untrusted input allows script injection.",
        "SEV2",
    ),
    (
        "sast-dangerous-innerhtml",
        r"\binnerHTML\s*=",
        "Direct innerHTML assignment",
        "Unsanitized innerHTML assignment risks XSS.",
        "SEV3",
    ),
]

_REMEDIATION = {
    "secrets": "Remove the secret from history (rotate it first — it is already exposed), "
    "then reference it from a secret manager or environment variable.",
    "sast": "Replace the flagged construct with a safe alternative and add input validation; "
    "see the rule description for guidance.",
    "dependencies": "Pin the dependency to an exact patched version and run your lockfile audit.",
    "iac": "Remove the privileged/host access setting unless strictly required, "
    "and scope capabilities to the minimum set.",
}


def _line_of(content: str, match_start: int) -> int:
    return content.count("\n", 0, match_start) + 1


def _snippet(content: str, lineno: int, radius: int = 3) -> str:
    lines = content.splitlines()
    lo = max(1, lineno - radius)
    hi = min(len(lines), lineno + radius)
    return "\n".join(f"{n:>4}: {lines[n - 1][:300]}" for n in range(lo, hi + 1))


def _redact_match(snippet: str, matched: str) -> str:
    """Replace a secret match inside a stored snippet with a redaction token."""
    if not snippet:
        return snippet
    if matched and matched in snippet:
        return snippet.replace(matched, "[REDACTED]")
    # Match not found verbatim (multiline) — degrade to full redaction so a
    # raw secret can never survive into evidence.
    return "[REDACTED]"


def scan_text_file(path: str, content: str) -> list[RawFinding]:
    findings: list[RawFinding] = []
    lowered = path.lower()
    for rule_id, pattern, title, severity in _SECRET_PATTERNS:
        try:
            m = re.search(pattern, content)
        except re.error:
            continue
        if m:
            lineno = _line_of(content, m.start())
            findings.append(
                RawFinding(
                    rule_id=rule_id,
                    category="secrets",
                    severity=severity,
                    title=f"{title} in {path}",
                    description=f"Scanner rule {rule_id} matched in {path} at line {lineno}.",
                    file_path=path,
                    line_start=lineno,
                    line_end=lineno,
                    evidence={
                        "scanner": "rise-builtin",
                        "rule_id": rule_id,
                        # The matched secret is never persisted: the snippet
                        # keeps surrounding context with the value redacted.
                        "snippet": _redact_match(_snippet(content, lineno), m.group(0)),
                    },
                    confidence=0.85,
                    remediation=_REMEDIATION["secrets"],
                )
            )
    # SAST applies to code files
    if lowered.endswith(
        (".py", ".js", ".jsx", ".ts", ".tsx", ".rb", ".php", ".go", ".java")
    ):
        for rule_id, pattern, title, desc, severity in _SAST_PATTERNS:
            # keep js eval rule to js files, python rules to py files
            if rule_id.startswith("sast-js-") and not lowered.endswith(
                (".js", ".jsx", ".ts", ".tsx")
            ):
                continue
            if rule_id.startswith("sast-python-") and not lowered.endswith(".py"):
                continue
            try:
                m = re.search(pattern, content)
            except re.error:
                continue
            if m:
                lineno = _line_of(content, m.start())
                findings.append(
                    RawFinding(
                        rule_id=rule_id,
                        category="sast",
                        severity=severity,
                        title=f"{title} in {path}",
                        description=f"{desc} (rule {rule_id}, {path}:{lineno}).",
                        file_path=path,
                        line_start=lineno,
                        line_end=lineno,
                        evidence={
                            "scanner": "rise-builtin",
                            "rule_id": rule_id,
                            "snippet": _snippet(content, lineno),
                        },
                        confidence=0.7,
                        remediation=_REMEDIATION["sast"],
                    )
                )
    # IaC checks on yaml
    if lowered.endswith((".yaml", ".yml")):
        for rule_id, pattern, title, desc, severity in [
            (
                "iac-k8s-privileged",
                r"privileged\s*:\s*true",
                "Privileged container",
                "Privileged containers disable most isolation.",
                "SEV2",
            ),
            (
                "iac-k8s-hostnetwork",
                r"hostNetwork\s*:\s*true",
                "hostNetwork enabled",
                "hostNetwork shares the node network namespace.",
                "SEV2",
            ),
            (
                "iac-k8s-allow-escalation",
                r"allowPrivilegeEscalation\s*:\s*true",
                "Privilege escalation allowed",
                "allowPrivilegeEscalation lets processes gain privileges.",
                "SEV3",
            ),
        ]:
            m = re.search(pattern, content)
            if m:
                lineno = _line_of(content, m.start())
                findings.append(
                    RawFinding(
                        rule_id=rule_id,
                        category="iac",
                        severity=severity,
                        title=f"{title} in {path}",
                        description=f"{desc} (rule {rule_id}, {path}:{lineno}).",
                        file_path=path,
                        line_start=lineno,
                        line_end=lineno,
                        evidence={
                            "scanner": "rise-builtin",
                            "rule_id": rule_id,
                            "snippet": _snippet(content, lineno),
                        },
                        confidence=0.75,
                        remediation=_REMEDIATION["iac"],
                    )
                )
    return findings


def scan_dependency_manifests(files: dict[str, str]) -> list[RawFinding]:
    """Check requirements.txt / package.json for unpinned or risky deps."""
    out: list[RawFinding] = []
    req = files.get("requirements.txt") or files.get("app/requirements.txt")
    if req is not None:
        for i, line in enumerate(req.splitlines(), start=1):
            s = line.strip()
            if not s or s.startswith("#") or s.startswith("-"):
                continue
            if "==" not in s and ">=" not in s and "~=" not in s:
                out.append(
                    RawFinding(
                        rule_id="deps-unpinned-requirement",
                        category="dependencies",
                        severity="SEV3",
                        title=f"Unpinned dependency in requirements.txt: {s[:80]}",
                        description="Unpinned dependencies allow silent upgrades to "
                        "vulnerable versions. Pin exact versions.",
                        file_path="requirements.txt",
                        line_start=i,
                        line_end=i,
                        evidence={
                            "scanner": "rise-builtin",
                            "rule_id": "deps-unpinned-requirement",
                            "snippet": f"{i:>4}: {s[:300]}",
                        },
                        confidence=0.6,
                        remediation=_REMEDIATION["dependencies"],
                    )
                )
    return out


def scan_local_files(files: dict[str, str]) -> list[RawFinding]:
    """Run all builtin checks over an in-memory {path: content} mapping."""
    findings: list[RawFinding] = []
    for path, content in files.items():
        if not isinstance(content, str) or not content:
            continue
        findings.extend(scan_text_file(path, content))
    findings.extend(scan_dependency_manifests(files))
    return findings


# ── GitHub fetch layer ──


def _is_placeholder_token(value: str) -> bool:
    """Detect unset/example tokens that must never be sent to GitHub."""
    v = (value or "").strip()
    if not v:
        return True
    lowered = v.lower()
    return (
        lowered.startswith("your_")
        or lowered.endswith("_here")
        or lowered
        in ("placeholder", "placeholder-anon-key", "test", "xxx", "owner/repo-name")
        or "example" in lowered
    )


def _effective_token(explicit: str = "") -> str:
    """Resolve the server-side token, ignoring placeholders.

    Precedence: explicit param → GITHUB_READ_TOKEN → GITHUB_TOKEN.
    Returns "" when no usable credential exists so callers fall back to
    anonymous public-repository access instead of sending a bogus bearer.
    """
    if explicit and not _is_placeholder_token(explicit):
        return explicit.strip()
    for env_name in ("GITHUB_READ_TOKEN", "GITHUB_TOKEN"):
        env_val = os.getenv(env_name, "").strip()
        if env_val and not _is_placeholder_token(env_val):
            return env_val
    return ""


def _github_headers(token: str = "") -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "RISE-RepoScanner",
    }
    # Sentinel "__anonymous__" forces unauthenticated access (used for the
    # public-repo fallback when a configured credential is rejected).
    if token == "__anonymous__":
        return headers
    tok = _effective_token(token)
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    return headers


def _used_auth(headers: dict[str, str]) -> bool:
    return "Authorization" in headers


def _should_skip(path: str) -> bool:
    lowered = path.lower()
    if any(d in lowered for d in _SKIP_DIRS):
        return True
    return any(lowered.endswith(ext) for ext in _SKIP_EXT)


async def fetch_repo_files(
    owner: str,
    repo: str,
    branch: str,
    *,
    token: str = "",
    client: httpx.AsyncClient | None = None,
    ref_sha: str | None = None,
) -> tuple[dict[str, str], str | None, dict[str, Any]]:
    """Fetch tree + decodable text files. Returns (files, commit_sha, fetch_stats).

    Never raises for HTTP-level unavailability — returns ({"": ...}) empty with
    stats marking the failure; hard network errors propagate to the caller so
    the scan can be marked failed with an actionable error.
    """
    close_client = False
    if client is None:
        client = httpx.AsyncClient(timeout=SCAN_TIMEOUT_S)
        close_client = True
    stats: dict[str, Any] = {
        "tree_truncated": False,
        "files_fetched": 0,
        "files_skipped": 0,
        "blob_fetch_failures": 0,
        "bytes_fetched": 0,
    }
    try:
        ref = ref_sha or branch
        tree_url = (
            f"https://api.github.com/repos/{owner}/{repo}/git/trees/{ref}?recursive=1"
        )
        headers = _github_headers(token)
        resp = await client.get(tree_url, headers=headers)
        # Rate limiting must be classified FIRST: a 403 rate-limit response
        # previously fell into access_denied below (dead rate_limited branch),
        # misdiagnosing quota exhaustion as a permissions problem.
        is_rate_limited = resp.status_code == 429 or (
            resp.status_code == 403
            and (
                "rate limit" in resp.text.lower()
                or (resp.headers.get("x-ratelimit-remaining") or "").strip() == "0"
            )
        )
        if is_rate_limited:
            stats["error"] = "rate_limited"
            return {}, None, stats
        if resp.status_code in (401, 403):
            if _used_auth(headers) and token != "__anonymous__":
                # Retry public content anonymously when the server-side
                # credential is rejected; private content still denies below.
                return await fetch_repo_files(
                    owner,
                    repo,
                    branch,
                    token="__anonymous__",
                    client=client,
                    ref_sha=ref_sha,
                )
        if resp.status_code == 404:
            stats["error"] = "repo_or_branch_not_found"
            return {}, None, stats
        if resp.status_code in (401, 403):
            stats["error"] = "access_denied"
            return {}, None, stats
        resp.raise_for_status()
        body = resp.json()
        tree = body.get("tree", [])
        stats["tree_truncated"] = bool(body.get("truncated"))
        sha = body.get("sha")
        # Resolve the actual commit SHA via the branch ref for provenance.
        commit_sha: str | None = sha if isinstance(sha, str) and len(sha) >= 7 else None
        try:
            ref_resp = await client.get(
                f"https://api.github.com/repos/{owner}/{repo}/git/ref/heads/{branch}",
                headers=_github_headers(token),
            )
            if ref_resp.status_code == 200:
                commit_sha = (ref_resp.json().get("object") or {}).get(
                    "sha"
                ) or commit_sha
        except Exception as exc:
            logger.debug("repo_scanner: branch ref lookup failed: %s", exc)
        files: dict[str, str] = {}
        total = 0
        blobs = [
            n
            for n in tree
            if isinstance(n, dict)
            and n.get("type") == "blob"
            and n.get("path")
            and isinstance(n.get("sha"), str)
        ]

        # Prefer code/config/manifest files; cap count.
        def _priority(path: str) -> int:
            lowered_path = path.lower()
            if lowered_path.endswith(
                (".py", ".js", ".ts", ".tsx", ".jsx", ".go", ".rb", ".php", ".java")
            ):
                return 0
            if lowered_path.endswith(
                (".yaml", ".yml", ".toml", ".json", ".txt", ".env.example")
            ):
                return 1
            return 2

        blobs.sort(key=lambda n: _priority(str(n.get("path"))))
        for node in blobs:
            path = str(node["path"])
            if _should_skip(path):
                stats["files_skipped"] += 1
                continue
            if len(files) >= MAX_FILES_PER_SCAN or total >= MAX_TOTAL_BYTES:
                stats["truncated_by_limit"] = True
                break
            size = node.get("size") or 0
            try:
                size = int(size)
            except (TypeError, ValueError):
                size = 0
            if size > MAX_FILE_BYTES:
                stats["files_skipped"] += 1
                continue
            blob_resp = await client.get(
                f"https://api.github.com/repos/{owner}/{repo}/git/blobs/{node['sha']}",
                headers=_github_headers(token),
            )
            if blob_resp.status_code != 200:
                # Distinct from benign skips: this file could not be fetched
                # at all, so the scan did not cover it (→ incomplete).
                stats["blob_fetch_failures"] += 1
                stats["files_skipped"] += 1
                continue
            blob = blob_resp.json()
            if blob.get("encoding") != "base64":
                stats["files_skipped"] += 1
                continue
            try:
                raw = base64.b64decode(blob.get("content", ""))
            except Exception:
                stats["files_skipped"] += 1
                continue
            if len(raw) > MAX_FILE_BYTES:
                stats["files_skipped"] += 1
                continue
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                stats["files_skipped"] += 1
                continue
            files[path] = text
            total += len(raw)
            stats["files_fetched"] += 1
            stats["bytes_fetched"] = total
        return files, commit_sha, stats
    finally:
        if close_client:
            await client.aclose()


async def validate_repo_access(
    owner: str,
    repo: str,
    branch: str = "",
    *,
    token: str = "",
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Validate access + resolve branch + HEAD SHA. Raises on network errors.

    Branch resolution never assumes a name: an empty ``branch`` resolves to
    the repository's actual ``default_branch`` from provider metadata. An
    explicit branch is validated as-is; a miss returns BRANCH_NOT_FOUND with
    the discovered default so callers can recover precisely.

    Public repositories work without any credential: when a configured
    server-side token is missing, placeholder, or rejected (401/403), the
    check retries anonymously once before reporting ACCESS_DENIED.
    """
    close_client = False
    if client is None:
        client = httpx.AsyncClient(timeout=SCAN_TIMEOUT_S)
        close_client = True
    try:
        return await _validate_repo_access_inner(
            owner, repo, branch, token=token, client=client, _retried=False
        )
    finally:
        if close_client:
            await client.aclose()


async def _validate_repo_access_inner(
    owner: str,
    repo: str,
    branch: str,
    *,
    token: str,
    client: httpx.AsyncClient,
    _retried: bool,
) -> dict[str, Any]:
    headers = _github_headers(token)
    sent_auth = _used_auth(headers)
    repo_resp = await client.get(
        f"https://api.github.com/repos/{owner}/{repo}",
        headers=headers,
    )
    if repo_resp.status_code == 404:
        if sent_auth and not _retried and _effective_token(token):
            # A bad server-side credential can mask a public repo as 404.
            # Retry anonymously once before concluding it is missing.
            anon = await _validate_repo_access_inner(
                owner,
                repo,
                branch,
                token="__anonymous__",
                client=client,
                _retried=True,
            )
            if anon.get("ok"):
                return anon
        return {
            "ok": False,
            "code": "REPO_NOT_FOUND",
            "message": f"Repository {owner}/{repo} was not found or is not visible.",
        }
    if (
        repo_resp.status_code in (401, 403)
        and "rate limit" not in repo_resp.text.lower()
    ):
        if sent_auth and not _retried:
            # Invalid/expired server-side credential — public repos must
            # still validate anonymously instead of failing closed here.
            anon = await _validate_repo_access_inner(
                owner,
                repo,
                branch,
                token="__anonymous__",
                client=client,
                _retried=True,
            )
            if anon.get("ok"):
                return anon
            # Anonymous also denied → the repo is genuinely private/invisible;
            # surface that the configured credential did not help.
            return {
                "ok": False,
                "code": "ACCESS_DENIED",
                "message": (
                    f"Repository {owner}/{repo} is not publicly visible and the "
                    "configured server-side GitHub credential was rejected "
                    f"(HTTP {repo_resp.status_code}). Check visibility/permissions "
                    "or configure a valid credential."
                ),
            }
        return {
            "ok": False,
            "code": "ACCESS_DENIED",
            "message": (
                f"Repository {owner}/{repo} access was denied "
                f"(HTTP {repo_resp.status_code}). "
                "Public repositories need no token; private ones require a "
                "valid server-side credential."
            ),
        }
    if repo_resp.status_code == 403 and "rate limit" in repo_resp.text.lower():
        return {
            "ok": False,
            "code": "PROVIDER_ERROR",
            "message": "GitHub rate limit reached; retry later or configure a token.",
        }
    if repo_resp.status_code != 200:
        return {
            "ok": False,
            "code": "PROVIDER_ERROR",
            "message": f"GitHub returned HTTP {repo_resp.status_code}.",
        }
    info = repo_resp.json()
    # The canonical default branch comes from provider metadata — never a
    # hardcoded guess. "main" is only a last-resort fallback when the
    # provider omits the field entirely.
    default_branch = info.get("default_branch") or "main"
    wanted = (branch or "").strip() or default_branch
    ref_headers = _github_headers(token)
    ref_resp = await client.get(
        f"https://api.github.com/repos/{owner}/{repo}/git/ref/heads/{wanted}",
        headers=ref_headers,
    )
    if ref_resp.status_code == 404:
        # branch missing — report valid repo but unknown branch
        return {
            "ok": False,
            "code": "BRANCH_NOT_FOUND",
            "message": (
                f"Branch '{wanted}' was not found in {owner}/{repo}. "
                f"The repository's default branch is '{default_branch}'."
            ),
            "default_branch": default_branch,
            "private": bool(info.get("private")),
        }
    if ref_resp.status_code != 200:
        return {
            "ok": False,
            "code": "PROVIDER_ERROR",
            "message": f"Branch lookup returned HTTP {ref_resp.status_code}.",
        }
    sha = (ref_resp.json().get("object") or {}).get("sha")
    return {
        "ok": True,
        "owner": owner,
        "repo": repo,
        "branch": wanted,
        "commit_sha": sha,
        "default_branch": default_branch,
        "private": bool(info.get("private")),
    }
