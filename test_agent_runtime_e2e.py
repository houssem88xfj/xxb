from __future__ import annotations

import json
from pathlib import Path
from typing import Sequence

import pytest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from oikentic.context import ContextBuilder
from oikentic.logger import StepLogger
from oikentic.loop import AgentLoop
from oikentic.planner import Planner, PlanningError
from oikentic.safety import Safety
from oikentic.tools import ToolRegistry


class ScriptedLLM:
    """Return deterministic plan and action JSON for end-to-end tests."""

    def __init__(self, responses: list[dict[str, object]]) -> None:
        self.responses = list(responses)
        self.messages: list[list[dict[str, str]]] = []

    def chat(self, messages: Sequence[dict[str, str]], json_mode: bool = True) -> str:
        assert json_mode is True
        self.messages.append(list(messages))
        return json.dumps(self.responses.pop(0), ensure_ascii=False)


def _action(name: str, arguments: dict[str, object], done: bool = False) -> dict[str, object]:
    return {"thought": "brief rationale", "action": name,
            "arguments": arguments, "done": done}


def test_planner_plan_requires_three_to_eight_steps() -> None:
    valid = ScriptedLLM([{"steps": [{"description": "List files and read utils.py"}, {"description": "Implement the requested change"}, {"description": "Run pytest and fix failures"}]}])
    assert Planner(valid).plan("Create a hello script") == [
        "List files and read utils.py", "Implement the requested change",
        "Run pytest and fix failures",
    ]
    invalid = ScriptedLLM([{"steps": [{"description": "List project files"}]},
                           {"steps": [{"description": "List files and read utils.py"}, {"description": "Implement the requested change"}, {"description": "Run pytest and fix failures"}]}])
    assert len(Planner(invalid).plan("Create a hello script")) == 3


def test_planner_rejects_two_invalid_plan_responses() -> None:
    llm = ScriptedLLM([{"steps": ["one", "two"]}, {"steps": ["still", "two"]}])
    with pytest.raises(PlanningError):
        Planner(llm).plan("task")


def test_modern_agent_loop_runs_hello_script_end_to_end(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    llm = ScriptedLLM([
        {"steps": [{"description": "List workspace files"}, {"description": "Create hello.py"}, {"description": "Run pytest and verify the script output"}]},
        _action("write_file", {"path": "hello.py", "content": "print('مرحبا')\n"}),
        _action("run_command", {"cmd": "python hello.py"}),
        _action("finish", {"summary": "Created hello.py and verified it prints مرحبا."}, True),
    ])
    safety = Safety(workspace, approval=lambda *_args: True, command_timeout=20)
    tools = ToolRegistry(safety)
    context = ContextBuilder(safety, max_tokens=8000)
    logger = StepLogger(workspace / ".oikentic" / "logs")
    agent = AgentLoop(llm, tools, safety, context, logger, max_steps=15)

    result = agent.run("أنشئ hello.py يطبع مرحبا ثم شغّله")

    assert result["ok"] is True
    assert result["steps"] == 3
    assert len(result["plan"]) == 3
    assert (workspace / "hello.py").read_text(encoding="utf-8") == "print('مرحبا')\n"
    assert "مرحبا" in str(result["history"][-2]["observation"])
    log_path = Path(result["log_file"])
    assert log_path.is_file()
    records = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    assert any(record["event"] == "plan_created" for record in records)
    assert len([record for record in records if record["event"] == "action_selected"]) == 3
    assert records[-1]["event"] == "run_finished"


def test_modern_agent_stops_at_max_steps_and_closes_logger(tmp_path: Path) -> None:
    llm = ScriptedLLM([
        {"steps": [{"description": "Inspect the workspace files"}, {"description": "Edit the requested file"}, {"description": "Run tests and verify the result"}]},
        _action("list_files", {"path": ".", "depth": 1}),
    ])
    safety = Safety(tmp_path)
    logger = StepLogger(tmp_path / ".oikentic" / "logs")
    agent = AgentLoop(llm, ToolRegistry(safety), safety,
                      ContextBuilder(safety, 8000), logger, max_steps=1)
    result = agent.run("Inspect the workspace")
    assert result["ok"] is False
    assert result["status"] == "max_steps"
    with pytest.raises(ValueError, match="closed"):
        logger.log(step=2)


def test_action_selection_uses_context_messages_and_tool_schema(tmp_path: Path) -> None:
    llm = ScriptedLLM([_action("finish", {"summary": "done"}, True)])
    safety = Safety(tmp_path)
    registry = ToolRegistry(safety)
    messages = ContextBuilder(safety, 8000).build("finish task", [], registry.schemas)
    decision = Planner(llm).next_action_from_messages(messages, registry.schemas)
    assert decision.action == "finish"
    assert llm.messages[0][0]["role"] == "system"


class _LocalOllamaHandler(BaseHTTPRequestHandler):
    responses: list[dict[str, object]] = []
    paths: list[str] = []
    model = "oikentic-test"

    def do_GET(self) -> None:
        type(self).paths.append(self.path)
        body = json.dumps({"data": [{"id": type(self).model}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        type(self).paths.append(self.path)
        length = int(self.headers.get("Content-Length", "0"))
        _payload = json.loads(self.rfile.read(length))
        response = type(self).responses.pop(0)
        content = json.dumps(response, ensure_ascii=False).encode()
        body = json.dumps({"choices": [{"message": {"content": content.decode()}}]},
                          ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _format: str, *_args: object) -> None:
        return


def _serve_local_api(responses: list[dict[str, object]]):
    from threading import Thread

    _LocalOllamaHandler.responses = list(responses)
    _LocalOllamaHandler.paths = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _LocalOllamaHandler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, f"http://127.0.0.1:{server.server_port}/v1"


def test_cli_run_uses_only_configured_local_model_endpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from argparse import Namespace
    from oikentic.cli import _command_run

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    server, thread, base_url = _serve_local_api([
        {"steps": [{"description": "List workspace files"}, {"description": "Create hello.py"}, {"description": "Run pytest and verify the result"}]},
        _action("write_file", {"path": "hello.py", "content": "print('مرحبا')\n"}),
        _action("run_command", {"cmd": "python hello.py"}),
        _action("finish", {"summary": "hello.py ran and printed مرحبا."}, True),
    ])
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        f"model: oikentic-test\nworkspace_root: {workspace}\nmax_context_tokens: 8000\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("OIKENTIC_BASE_URL", base_url)
    monkeypatch.setattr("builtins.input", lambda _prompt: "y")
    try:
        exit_code = _command_run(Namespace(config=str(config_path), workspace=None,
                                           template=None,
                                           task="أنشئ hello.py يطبع مرحبا ثم شغّله"))
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()
    captured = capsys.readouterr().out
    assert "مرحبا" in captured
    assert exit_code == 0
    assert (workspace / "hello.py").read_text(encoding="utf-8") == "print('مرحبا')\n"
    assert _LocalOllamaHandler.paths == ["/v1/chat/completions"] * 4


def test_cli_doctor_checks_workspace_ollama_and_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from argparse import Namespace
    from oikentic.cli import _command_doctor

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    server, thread, base_url = _serve_local_api([])
    config_path = tmp_path / "config.yaml"
    config_path.write_text(f"model: oikentic-test\nworkspace_root: {workspace}\n", encoding="utf-8")
    monkeypatch.setenv("OIKENTIC_BASE_URL", base_url)
    try:
        exit_code = _command_doctor(Namespace(config=str(config_path), workspace=None))
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()
    report = json.loads(capsys.readouterr().out)
    assert exit_code == 0
    assert report["ok"] is True
    assert {item["name"] for item in report["checks"]} >= {"workspace", "ollama_api", "model"}
    assert _LocalOllamaHandler.paths == ["/v1/models"]


def test_action_prompt_compacts_history_to_fit_context_budget(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    registry = ToolRegistry(safety)
    history = [{"action": f"tool_{i}", "observation": "result " * 1500} for i in range(8)]
    context = ContextBuilder(safety, max_tokens=16000)
    messages = context.build("Finish task", history, registry.schemas)
    llm = ScriptedLLM([_action("finish", {"summary": "done"}, True)])
    decision = Planner(llm, max_context_tokens=4096).next_action_from_messages(
        messages, registry.schemas
    )
    assert decision.action == "finish"
    payload = json.loads(llm.messages[0][1]["content"])
    assert len(payload["recent_history"]) < len(history)
