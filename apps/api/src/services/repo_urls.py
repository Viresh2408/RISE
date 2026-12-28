"""Repository URL validation, normalization, and SSRF guards.

Only public GitHub (github.com) https URLs or ``owner/repo`` shorthands are
accepted. Anything else — other hosts, other schemes (ssh/git/file/ftp),
credentials in URL, loopback/private targets — is rejected with a
machine-checkable error code.
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlparse

_ALLOWED_HOST = "github.com"
_OWNER_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
_OWNER_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")

_BLOCKED_SCHEMES = ("ssh:", "git:", "ftp:", "ftps:", "file:", "telnet:", "gopher:")


@dataclass
class ParsedRepo:
    owner: str
    repo: str
    canonical_url: str  # https://github.com/owner/repo


class RepoURLRejected(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _reject(code: str, message: str) -> ParsedRepo:
    raise RepoURLRejected(code, message)


def _looks_like_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def parse_repo_url(raw: str) -> ParsedRepo:
    """Validate + normalize a user-supplied repository reference.

    Accepts:
      - ``https://github.com/owner/repo`` (optional trailing ``/`` / ``.git``)
      - ``owner/repo`` shorthand (assumed github.com)

    Rejects everything else, including credentials in URL, non-https schemes,
    non-github hosts, IP/loopback targets, and malformed owner/repo.
    """
    v = (raw or "").strip()
    if not v:
        _reject("REPO_URL_REQUIRED", "Repository URL is required.")
    assert v is not None
    lowered = v.lower()
    for scheme in _BLOCKED_SCHEMES:
        if lowered.startswith(scheme):
            _reject(
                "REPO_URL_UNSUPPORTED_SCHEME",
                f"Repository scheme is not supported: {scheme.rstrip(':')}. "
                "Use an https://github.com URL or owner/repo.",
            )
    # Credentials embedded in URL are never accepted.
    if "@" in v.split("://")[-1].split("/")[0] and "://" in v:
        _reject(
            "REPO_URL_CREDENTIALS_FORBIDDEN",
            "Credentials must not be embedded in the repository URL.",
        )
    if "://" not in v:
        # owner/repo shorthand
        candidate = v.removesuffix(".git").strip("/")
        if not _OWNER_REPO_RE.match(candidate):
            _reject(
                "REPO_URL_INVALID",
                "Repository must be an https://github.com URL or owner/repo.",
            )
        owner, _, repo = candidate.partition("/")
        owner, repo = owner.strip(), repo.strip().split("/")[0]
        if not owner or not repo:
            _reject(
                "REPO_URL_INVALID",
                "Could not parse owner/repo from repository reference.",
            )
        return ParsedRepo(
            owner=owner, repo=repo, canonical_url=f"https://github.com/{owner}/{repo}"
        )
    parsed = urlparse(v)
    scheme = (parsed.scheme or "").lower()
    if scheme != "https":
        _reject(
            "REPO_URL_UNSUPPORTED_SCHEME",
            f"Only https repository URLs are supported (got '{parsed.scheme}').",
        )
    host = (parsed.hostname or "").lower()
    if not host:
        _reject("REPO_URL_INVALID", "Repository URL has no host.")
    if _looks_like_ip(host):
        _reject("REPO_URL_SSRF_BLOCKED", "IP-literal repository hosts are not allowed.")
    if (
        host in ("localhost",)
        or host.endswith(".localhost")
        or host.endswith(".internal")
    ):
        _reject(
            "REPO_URL_SSRF_BLOCKED",
            "Loopback/internal repository hosts are not allowed.",
        )
    if host not in (_ALLOWED_HOST, f"www.{_ALLOWED_HOST}"):
        _reject(
            "REPO_URL_UNSUPPORTED_HOST",
            f"Only github.com repositories are supported (got '{host}').",
        )
    if parsed.username or parsed.password:
        _reject(
            "REPO_URL_CREDENTIALS_FORBIDDEN",
            "Credentials must not be embedded in the repository URL.",
        )
    if parsed.port and parsed.port not in (443,):
        _reject("REPO_URL_INVALID", "Custom ports are not allowed in repository URLs.")
    parts = [p for p in parsed.path.strip("/").split("/") if p]
    if len(parts) < 2:
        _reject("REPO_URL_INVALID", "Repository URL must include owner and repo.")
    owner, repo = parts[0], parts[1].removesuffix(".git")
    if not _OWNER_RE.match(owner) or not _OWNER_RE.match(repo):
        _reject("REPO_URL_INVALID", "Invalid owner or repository name.")
    # Reject deeper non-repo paths (e.g. /owner/repo/tree/main/...) — accept but
    # canonicalize to the repo root, ignoring the suffix.
    return ParsedRepo(
        owner=owner, repo=repo, canonical_url=f"https://github.com/{owner}/{repo}"
    )


def normalize_repo_url(raw: str) -> str:
    """Return the canonical ``https://github.com/owner/repo`` form."""
    return parse_repo_url(raw).canonical_url


def repo_matches_url(repo_full_name: str, canonical_url: str) -> bool:
    """Check whether a ``owner/repo`` payload name matches a stored repo URL."""
    try:
        want = parse_repo_url(canonical_url)
    except RepoURLRejected:
        return False
    got = (repo_full_name or "").strip().lower().removesuffix(".git")
    return got == f"{want.owner}/{want.repo}".lower()


def head_sha_url(owner: str, repo: str, branch: str) -> str:
    return f"https://api.github.com/repos/{owner}/{repo}/commits/{branch}"


def resolve_secret_reference_hint() -> Optional[str]:
    return None
