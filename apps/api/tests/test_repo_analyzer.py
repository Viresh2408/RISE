"""WS-1 — repo_analyzer unit tests (recorded fixtures, no live GitHub)."""

from __future__ import annotations

import httpx
import pytest

from apps.api.src.services.repo_analyzer import analyze_tree, analyze_repo


def test_python_fastapi_with_dockerfile():
    a = analyze_tree(["apps/api/src/main.py", "pyproject.toml", "Dockerfile",
                      "docker-compose.yml", "k8s/deployment.yaml"])
    assert a.language == "python"
    assert a.framework == "fastapi"
    assert a.has_dockerfile and a.has_compose and a.has_k8s
    assert a.manual_config_required is False
    assert "dockerfile" in a.detected


def test_repo_with_no_deploy_files_degrades_honestly():
    """Review Focus: no Dockerfile/compose/k8s -> manual config, never crash/fabricate."""
    a = analyze_tree(["README.md", "src/index.js", "package.json"])
    assert a.detected == ["javascript"] or "javascript" in a.detected
    assert a.has_dockerfile is False and a.has_compose is False and a.has_k8s is False
    assert a.manual_config_required is True
    assert a.language == "javascript"


def test_empty_tree_degrades_honestly():
    a = analyze_tree([])
    assert a.detected == []
    assert a.language is None
    assert a.manual_config_required is True


def test_invalid_repo_url_degrades_honestly():
    import asyncio
    a = asyncio.run(analyze_repo("not a repo !!!"))
    assert a.detected == [] and a.manual_config_required is True


def test_fetch_failure_degrades_honestly():
    def _boom(request):
        raise httpx.ConnectError("down")
    transport = httpx.MockTransport(_boom)
    import asyncio
    async def _run():
        async with httpx.AsyncClient(transport=transport) as c:
            return await analyze_repo("https://github.com/acme/shop", client=c)
    a = asyncio.run(_run())
    assert a.detected == [] and a.manual_config_required is True


def test_recorded_tree_fixture():
    def _ok(request):
        return httpx.Response(200, json={"tree": [
            {"path": "apps/api/src/main.py"}, {"path": "pyproject.toml"},
            {"path": "Dockerfile"}]})
    transport = httpx.MockTransport(_ok)
    import asyncio
    async def _run():
        async with httpx.AsyncClient(transport=transport) as c:
            return await analyze_repo("https://github.com/acme/shop", client=c)
    a = asyncio.run(_run())
    assert a.language == "python" and a.has_dockerfile is True
    assert a.manual_config_required is False
