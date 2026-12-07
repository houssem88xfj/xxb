from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from oikentic.context import ContextBuilder
from oikentic.llm import LLMClient, LLMError, parse_action
from oikentic.logger import StepLogger
from oikentic.safety import Safety
from oikentic.tools import ToolRegistry


def _attach_transport(client: LLMClient, handler) -> None:
    headers = dict(client._client.headers)
    client.close()
    client._client = httpx.Client(
        timeout=httpx.Timeout(5), trust_env=False, follow_redirects=False,
        headers=headers, transport=httpx.MockTransport(handler),
    )


def test_llm_client_openai_compatible_chat_and_json_mode() -> None:
    received: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        received.append(json.loads(request.content))
        assert request.url.path == "/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer ollama"
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"action":"finish"}'}}]})

    client = LLMClient("http://127.0.0.1:11434/v1", "test-model")
    _attach_transport(client, handler)
    try:
        assert client.chat([{"role": "user", "content": "finish"}], json_mode=True) == '{"action":"finish"}'
    finally:
        client.close()
    assert received[0]["response_format"] == {"type": "json_object"}
    assert received[0]["stream"] is False


def test_llm_client_reports_http_errors() -> None:
    client = LLMClient("http://127.0.0.1:11434/v1", "test-model")
    _attach_transport(client, lambda _request: httpx.Response(503, text="offline"))
    try:
        with pytest.raises(LLMError, match="HTTP 503"):
            client.chat([{"role": "user", "content": "hello"}])
    finally:
        client.close()


def test_parse_action_accepts_json_fence_and_requires_action() -> None:
    parsed = parse_action('Plan follows:\n```json\n{"action":"list_files","arguments":{"path":"."}}\n```')
    assert parsed["action"] == "list_files"
    with pytest.raises(ValueError, match="action"):
        parse_action('{"arguments": {}}')
    with pytest.raises(ValueError, match="Invalid action JSON"):
        parse_action('{"action":"finish","action":"write_file"}')


def test_step_logger_writes_redacted_jsonl(tmp_path: Path) -> None:
    log_dir = tmp_path / ".oikentic" / "logs"
    with StepLogger(log_dir) as logger:
        logger.log(step=1, action="read_file", api_key="must-not-be-saved", note="password=hunter2")
        path = logger.path
    assert path.parent == log_dir
    assert path.name.startswith("run-") and path.suffix == ".jsonl"
    record = json.loads(path.read_text(encoding="utf-8"))
    assert record["step"] == 1
    assert record["api_key"] == "[REDACTED]"
    assert "hunter2" not in path.read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="closed"):
        logger.log(step=2)


def test_context_builder_ranks_code_by_keyword_frequency_and_builds_messages(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "tax.py").write_text(
        "def calculate_tax(amount):\n    tax = amount * 0.2\n    return tax\n\n"
        "def tax_summary(amount):\n    return calculate_tax(amount)\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "greeting.py").write_text("def greet():\n    return 'hello'\n", encoding="utf-8")
    safety = Safety(tmp_path)
    builder = ContextBuilder(safety, max_tokens=2048)

    assert builder.relevant_files("calculate tax tax summary")[0] == "src/tax.py"
    messages = builder.build(
        "calculate tax safely", history=[{"action": "search_code", "observation": "found tax.py"}],
        tool_schemas=[{"name": "finish", "parameters": {"type": "object"}}],
    )
    assert [message["role"] for message in messages] == ["system", "user"]
    payload = json.loads(messages[1]["content"])
    assert "calculate_tax" in payload["repository_context"]
    assert payload["available_tools"][0]["name"] == "finish"
    assert len(messages[1]["content"]) < builder.max_tokens * 2


def test_runtime_components_work_together_with_registry(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    registry = ToolRegistry(safety)
    builder = ContextBuilder(safety)
    messages = builder.build("finish this task", [], registry.schemas)
    response = json.dumps({
        "action": "finish", "arguments": {"summary": "Completed local smoke test"}, "done": True,
    })
    client = LLMClient("http://127.0.0.1:11434/v1", "test-model")
    _attach_transport(
        client,
        lambda _request: httpx.Response(
            200, json={"choices": [{"message": {"content": response}}]},
        ),
    )
    try:
        action = parse_action(client.chat(messages, json_mode=True))
    finally:
        client.close()
    result = registry.call(action["action"], action["arguments"])
    assert result["finished"] is True
    assert result["summary"] == "Completed local smoke test"
