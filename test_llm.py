from __future__ import annotations

import json

import httpx
import pytest

from oikentic.config import AgentConfig
from oikentic.llm import LLMError, OpenAICompatibleClient


def test_chat_uses_openai_compatible_json_mode() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.url.path == "/v1/chat/completions"
        body = json.loads(request.content)
        assert body["model"] == "test-model"
        assert body["response_format"] == {"type": "json_object"}
        assert body["stream"] is False
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"ok":true}'}}]})

    config = AgentConfig(model="test-model")
    client = OpenAICompatibleClient(config, transport=httpx.MockTransport(handler))
    try:
        result = client.chat([{"role": "user", "content": "hello"}], json_mode=True)
    finally:
        client.close()
    assert result == '{"ok":true}'
    assert requests[0].headers["authorization"] == "Bearer ollama"


def test_list_models_reads_openai_models_endpoint() -> None:
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json={"data": [{"id": "qwen2.5-coder:7b"}]})
    )
    client = OpenAICompatibleClient(AgentConfig(), transport=transport)
    try:
        assert client.list_models() == ["qwen2.5-coder:7b"]
    finally:
        client.close()


def test_invalid_message_rejected_before_request() -> None:
    client = OpenAICompatibleClient(AgentConfig(), transport=httpx.MockTransport(lambda _: pytest.fail("network")))
    try:
        with pytest.raises(ValueError):
            client.chat([{"role": "tool", "content": "x"}])
    finally:
        client.close()


def test_non_json_server_response_is_reported() -> None:
    client = OpenAICompatibleClient(
        AgentConfig(), transport=httpx.MockTransport(lambda _: httpx.Response(200, text="no json"))
    )
    try:
        with pytest.raises(LLMError):
            client.chat([{"role": "user", "content": "hello"}])
    finally:
        client.close()


def test_redirect_is_not_followed() -> None:
    visited: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        visited.append(str(request.url))
        return httpx.Response(302, headers={"Location": "http://127.0.0.1:9999/redirect"})

    client = OpenAICompatibleClient(AgentConfig(), transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(LLMError):
            client.chat([{"role": "user", "content": "hello"}])
    finally:
        client.close()
    assert len(visited) == 1


def test_chat_rejects_oversized_server_response() -> None:
    payload = b"{" + (b" " * 4_000_100) + b"}"
    client = OpenAICompatibleClient(
        AgentConfig(),
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=payload)),
    )
    try:
        with pytest.raises(LLMError, match="too large|size limit"):
            client.chat([{"role": "user", "content": "hello"}])
    finally:
        client.close()


def test_chat_rejects_message_larger_than_context_budget() -> None:
    config = AgentConfig(max_context_tokens=256)
    client = OpenAICompatibleClient(
        config, transport=httpx.MockTransport(lambda _: pytest.fail("network must not be called"))
    )
    try:
        with pytest.raises(ValueError, match="context budget"):
            client.chat([{"role": "user", "content": "x" * 2000}])
    finally:
        client.close()


def test_chat_completion_tokens_scale_with_total_context_budget() -> None:
    requests: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    config = AgentConfig(max_context_tokens=1024)
    client = OpenAICompatibleClient(config, transport=httpx.MockTransport(handler))
    try:
        client.chat([{"role": "user", "content": "hello"}])
    finally:
        client.close()
    assert requests[0]["max_tokens"] == 256
