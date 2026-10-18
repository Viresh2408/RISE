"""Repo analyzer for the onboarding wizard (WS-1).

Fetches a repo tree via the GitHub contents API (reusing the same auth env as
``github_service``) and detects language / framework / deploy manifests.
Never crashes on unknown layouts: a repo with no Dockerfile / compose / k8s
manifest returns ``detected=[]`` + ``manual_config_required=True``, never a
fabricated stack.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Any, Optional

import httpx

logger = logging.getLogger(__name__)


@dataclass
class RepoAnalysis:
    language: Optional[str] = None
    framework: Optional[str] = None
    dependencies: list[str] = field(default_factory=list)
    detected: list[str] = field(default_factory=list)
    has_dockerfile: bool = False
    has_compose: bool = False
    has_k8s: bool = False
    has_helm: bool = False
    manual_config_required: bool = False
    repo_url: str = ""
    default_branch: str = "main"

    def to_dict(self) -> dict[str, Any]:
        return {
            "language": self.language,
            "framework": self.framework,
            "dependencies": self.dependencies,
            "detected": self.detected,
            "has_dockerfile": self.has_dockerfile,
            "has_compose": self.has_compose,
            "has_k8s": self.has_k8s,
            "has_helm": self.has_helm,
            "manual_config_required": self.manual_config_required,
            "repo_url": self.repo_url,
            "default_branch": self.default_branch,
        }


def analyze_tree(file_paths: list[str]) -> RepoAnalysis:
    """Pure detection over a flat list of repo-relative paths (unit-testable)."""
    lowered = [p.lower() for p in file_paths]
    blob = "\n".join(lowered)
    detected: list[str] = []
    language: Optional[str] = None
    framework: Optional[str] = None
    dependencies: list[str] = []

    has_dockerfile = any(p.endswith("dockerfile") or p.endswith("/dockerfile") for p in lowered)
    has_compose = any("docker-compose" in p or "compose.yaml" in p or "compose.yml" in p for p in lowered)
    has_k8s = any(
        ("k8s/" in p or "kubernetes/" in p or p.endswith("deployment.yaml")
         or p.endswith("deployment.yml") or p.endswith("service.yaml"))
        for p in lowered
    )
    has_helm = any("chart.yaml" in p or "/templates/" in p and "helm" in blob for p in lowered)

    if any(p.endswith("pyproject.toml") or p.endswith("requirements.txt") or p.endswith("setup.py") for p in lowered):
        language = "python"
        detected.append("python")
    elif any(p.endswith("package.json") for p in lowered):
        language = "javascript"
        detected.append("javascript")
    elif any(p.endswith("go.mod") for p in lowered):
        language = "go"
        detected.append("go")

    if "next.config" in blob:
        framework = "nextjs"
        detected.append("nextjs")
    elif "fastapi" in blob or any("apps/api" in p for p in lowered):
        framework = "fastapi"
        detected.append("fastapi")

    if has_dockerfile:
        detected.append("dockerfile")
    if has_compose:
        detected.append("docker-compose")
    if has_k8s:
        detected.append("k8s-manifests")
    if has_helm:
        detected.append("helm")

    for name in ("pyproject.toml", "requirements.txt", "package.json", "go.mod"):
        if any(p.endswith(name) for p in lowered):
            dependencies.append(name)

    manual_config_required = not (has_dockerfile or has_compose or has_k8s)
    return RepoAnalysis(
        language=language, framework=framework, dependencies=dependencies,
        detected=detected, has_dockerfile=has_dockerfile, has_compose=has_compose,
        has_k8s=has_k8s, has_helm=has_helm,
        manual_config_required=manual_config_required,
    )


def _parse_github_repo(repo_url: str) -> Optional[tuple[str, str]]:
    try:
        part = repo_url.strip().rstrip("/").removesuffix(".git")
        if "github.com" in part:
            tail = part.split("github.com/")[-1].lstrip("/: ")
            owner, _, repo = tail.partition("/")
            if owner and repo:
                return owner, repo.split("/")[0]
        elif "/" in part and "://" not in part:
            owner, _, repo = part.partition("/")
            if owner and repo:
                return owner.strip(), repo.strip().split("/")[0]
    except Exception:
        pass
    return None


async def analyze_repo(
    repo_url: str,
    *,
    token: Optional[str] = None,
    default_branch: str = "main",
    client: Optional[httpx.AsyncClient] = None,
) -> RepoAnalysis:
    """Fetch the repo tree from GitHub and run :func:`analyze_tree`.

    Any fetch failure degrades honestly: returns an empty analysis with
    ``manual_config_required=True`` rather than raising or fabricating.
    """
    parsed = _parse_github_repo(repo_url)
    if not parsed:
        return RepoAnalysis(repo_url=repo_url, default_branch=default_branch,
                            manual_config_required=True)
    owner, repo = parsed
    try:
        from apps.api.src.services.repo_scanner import _effective_token as _eff_tok
        tok = _eff_tok(token or "")
    except Exception:
        tok = (token or "").strip()
        if not tok:
            for _env in ("GITHUB_READ_TOKEN", "GITHUB_TOKEN"):
                _v = os.getenv(_env, "").strip()
                if _v and not (_v.lower().startswith("your_") or _v.lower().endswith("_here")):
                    tok = _v
                    break
            else:
                tok = ""
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "RISE-Onboarding"}
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    url = f"https://api.github.com/repos/{owner}/{repo}/git/trees/{default_branch}?recursive=1"
    close_client = False
    if client is None:
        client = httpx.AsyncClient(timeout=15.0)
        close_client = True
    try:
        resp = await client.get(url, headers=headers)
        if resp.status_code != 200:
            logger.warning("repo_analyzer: tree fetch %s -> HTTP %s", url, resp.status_code)
            return RepoAnalysis(repo_url=repo_url, default_branch=default_branch,
                                manual_config_required=True)
        tree = resp.json().get("tree", [])
        paths = [n.get("path", "") for n in tree if isinstance(n, dict) and n.get("path")]
        analysis = analyze_tree(paths)
        analysis.repo_url = repo_url
        analysis.default_branch = default_branch
        return analysis
    except Exception as exc:
        logger.warning("repo_analyzer: fetch failed for %s: %s", repo_url, exc)
        return RepoAnalysis(repo_url=repo_url, default_branch=default_branch,
                            manual_config_required=True)
    finally:
        if close_client:
            await client.aclose()
