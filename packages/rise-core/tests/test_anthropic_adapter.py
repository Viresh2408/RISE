"""AnthropicAdapter tests — request shape, response parsing, and error mapping.

No network access: httpx.AsyncClient.post is monkeypatched to capture the
outgoing request and return a canned response.
"""

from __future__ import annotations

from typing import Any, Dict, List

import httpx
import pytest

from llm_gateway.config import GatewayConfig, ProviderConfig
from llm_gateway.exceptions import ProviderError
from llm_gateway.providers import AnthropicAdapter, make_adapter


class _FakeResp:
    def __init__(self, payload: Dict[str, Any]) -> None:
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> Dict[str, Any]:
        return self._payload


def _patch_post(
    monkeypatch: pytest.MonkeyPatch,
    payload: Dict[str, Any] | BaseException,
) -> List[Dict[str, Any]]:
    captured: List[Dict[str, Any]] = []

    async def _fake_post(
        self: Any,
        url: str,
        json: Any = None,
        headers: Any = None,
        **_: Any,
    ) -> _FakeResp:
        captured.append({"url": url, "json": json, "headers": headers})
        if isinstance(payload, BaseException):
            raise payload
        return _FakeResp(payload)

    monkeypatch.setattr(httpx.AsyncClient, "post", _fake_post)
    return captured


_ANTHROPIC_PAYLOAD = {
    "content": [{"type": "text", "text": '{"ok": true}'}],
    "usage": {"input_tokens": 11, "output_tokens": 7},
}


def _cfg(**overrides: Any) -> ProviderConfig:
    values: Dict[str, Any] = {
        "name": "anthropic",
        "model": "claude-3-5-sonnet-latest",
        "api_key": "test-key",
    }
    values.update(overrides)
    return ProviderConfig(**values)


@pytest.mark.anyio
async def test_request_targets_messages_endpoint_with_required_headers(monkeypatch):
    captured = _patch_post(monkeypatch, _ANTHROPIC_PAYLOAD)

    await AnthropicAdapter(_cfg()).complete("hello")

    assert captured[0]["url"] == "https://api.anthropic.com/v1/messages"
    headers = captured[0]["headers"]
    assert headers["x-api-key"] == "test-key"
    assert headers["anthropic-version"] == "2023-06-01"
    assert headers["Content-Type"] == "application/json"


@pytest.mark.anyio
async def test_request_body_shape(monkeypatch):
    captured = _patch_post(monkeypatch, _ANTHROPIC_PAYLOAD)

    await AnthropicAdapter(_cfg()).complete("hello")

    body = captured[0]["json"]
    assert body["model"] == "claude-3-5-sonnet-latest"
    assert body["max_tokens"] == 4096
    assert body["messages"] == [{"role": "user", "content": "hello"}]
    assert "system" in body


@pytest.mark.anyio
async def test_custom_base_url_is_respected(monkeypatch):
    captured = _patch_post(monkeypatch, _ANTHROPIC_PAYLOAD)

    await AnthropicAdapter(_cfg(base_url="https://anthropic-proxy.internal")).complete("hello")

    assert captured[0]["url"] == "https://anthropic-proxy.internal/v1/messages"


@pytest.mark.anyio
async def test_response_content_and_token_counts_are_parsed(monkeypatch):
    _patch_post(monkeypatch, _ANTHROPIC_PAYLOAD)

    result = await AnthropicAdapter(_cfg()).complete("hello")

    assert result.content == '{"ok": true}'
    assert result.input_tokens == 11
    assert result.output_tokens == 7


@pytest.mark.anyio
async def test_missing_api_key_raises_at_construction():
    with pytest.raises(ValueError, match="requires api_key"):
        AnthropicAdapter(_cfg(api_key=None))


@pytest.mark.anyio
async def test_bad_response_shape_raises_provider_error(monkeypatch):
    _patch_post(monkeypatch, {"unexpected": "shape"})

    with pytest.raises(ProviderError) as excinfo:
        await AnthropicAdapter(_cfg()).complete("hello")

    assert "Unexpected Anthropic response shape" in str(excinfo.value)


@pytest.mark.anyio
async def test_timeout_is_marked_as_timeout(monkeypatch):
    _patch_post(monkeypatch, httpx.TimeoutException("slow"))

    with pytest.raises(ProviderError) as excinfo:
        await AnthropicAdapter(_cfg()).complete("hello")

    assert excinfo.value.timeout is True


@pytest.mark.anyio
async def test_http_error_becomes_provider_error(monkeypatch):
    _patch_post(monkeypatch, httpx.ConnectError("unreachable"))

    with pytest.raises(ProviderError) as excinfo:
        await AnthropicAdapter(_cfg()).complete("hello")

    assert excinfo.value.timeout is False


def test_make_adapter_returns_anthropic_adapter():
    adapter = make_adapter(_cfg())
    assert isinstance(adapter, AnthropicAdapter)


def test_from_env_reads_anthropic_credentials(monkeypatch):
    for var in (
        "LLM_GATEWAY_CONFIG_JSON",
        "GROQ_API_KEY",
        "GEMINI_API_KEY",
        "OPENAI_API_KEY",
        "OLLAMA_BASE_URL",
        "ANTHROPIC_MODEL",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "env-anthropic-key")

    cfg = GatewayConfig.from_env()

    assert len(cfg.providers) == 1
    provider = cfg.providers[0]
    assert provider.name == "anthropic"
    assert provider.model == "claude-3-5-sonnet-latest"
    assert provider.api_key == "env-anthropic-key"
