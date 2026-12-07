from __future__ import annotations

import json
from pathlib import Path
from typing import Sequence

from oikentic.config import AgentConfig
from oikentic.loop import AgentLoop
from oikentic.planner import Planner
from oikentic.safety import Safety
from oikentic.tools import ToolRegistry


class SequenceLLM:
    def __init__(self, outputs: list[dict[str, object]]) -> None:
        self.outputs = list(outputs)
        self.calls = 0

    def chat(self, messages: Sequence[dict[str, str]], json_mode: bool = True) -> str:
        self.calls += 1
        return json.dumps(self.outputs.pop(0), ensure_ascii=False)


def decision(action: str, arguments: dict[str, object], done: bool = False) -> dict[str, object]:
    return {"thought": "brief", "action": action, "arguments": arguments, "done": done}


def test_loop_executes_actions_and_writes_jsonl(tmp_path: Path) -> None:
    llm = SequenceLLM([
        decision("write_file", {"path": "hello.py", "content": "print('hello')\n"}),
        decision("finish", {"summary": "Created hello.py."}, done=True),
    ])
    config = AgentConfig(workspace_root=tmp_path, max_steps=5, max_context_tokens=8000)
    safety = Safety(tmp_path)
    loop = AgentLoop(config, safety, ToolRegistry(safety), Planner(llm))
    result = loop.run("Create hello.py")
    assert result["status"] == "completed"
    assert (tmp_path / "hello.py").read_text(encoding="utf-8") == "print('hello')\n"
    logs = list((tmp_path / ".oikentic" / "logs").glob("*.jsonl"))
    assert len(logs) == 1
    lines = [json.loads(line) for line in logs[0].read_text(encoding="utf-8").splitlines()]
    assert any(record["event"] == "tool_observed" for record in lines)
    assert lines[-1]["event"] == "run_finished"


def test_loop_stops_at_max_steps(tmp_path: Path) -> None:
    repeat = decision("list_files", {"path": ".", "depth": 1})
    llm = SequenceLLM([repeat] * 8)
    config = AgentConfig(workspace_root=tmp_path, max_steps=2)
    safety = Safety(tmp_path)
    loop = AgentLoop(config, safety, ToolRegistry(safety), Planner(llm))
    result = loop.run("Inspect files")
    assert result["status"] == "max_steps"
    assert result["steps"] == 2


def test_loop_stops_repeated_identical_action(tmp_path: Path) -> None:
    repeat = decision("list_files", {"path": ".", "depth": 1})
    llm = SequenceLLM([repeat] * 5)
    config = AgentConfig(workspace_root=tmp_path, max_steps=10)
    safety = Safety(tmp_path)
    loop = AgentLoop(config, safety, ToolRegistry(safety), Planner(llm))
    result = loop.run("Inspect files")
    assert result["status"] == "repeated_action"
    assert result["steps"] == 3


def test_loop_stops_on_safety_denial(tmp_path: Path) -> None:
    llm = SequenceLLM([decision("run_command", {"cmd": "whoami"})])
    config = AgentConfig(workspace_root=tmp_path)
    safety = Safety(tmp_path)
    loop = AgentLoop(config, safety, ToolRegistry(safety), Planner(llm))
    result = loop.run("Run whoami")
    assert result["status"] == "safety_stop"


def test_action_log_does_not_store_full_file_content(tmp_path: Path) -> None:
    secret_like_content = "PRIVATE_SOURCE_MARKER"
    llm = SequenceLLM([
        decision("write_file", {"path": "example.py", "content": secret_like_content}),
        decision("finish", {"summary": "Created file."}, done=True),
    ])
    config = AgentConfig(workspace_root=tmp_path)
    safety = Safety(tmp_path)
    loop = AgentLoop(config, safety, ToolRegistry(safety), Planner(llm))
    result = loop.run("Create example.py")
    log_text = Path(result["log_file"]).read_text(encoding="utf-8")
    assert secret_like_content not in log_text
    assert "content_sha256" in log_text


def test_history_is_compacted_without_losing_recent_steps() -> None:
    from oikentic.loop import _compact_history

    history = [
        {"action": f"tool_{index}", "arguments": {}, "observation": f"result {index}"}
        for index in range(12)
    ]
    compacted = _compact_history(history)

    assert len(compacted) == 7
    assert compacted[0]["action"] == "history_summary"
    assert "tool_0" in compacted[0]["observation"]
    assert compacted[-1]["action"] == "tool_11"


def test_run_log_does_not_persist_task_thought_or_finish_text(tmp_path: Path) -> None:
    private_task = "TASK_PRIVATE_MARKER"
    private_thought = "THOUGHT_PRIVATE_MARKER"
    private_summary = "SUMMARY_PRIVATE_MARKER"
    llm = SequenceLLM([{
        "thought": private_thought,
        "action": "finish",
        "arguments": {"summary": private_summary},
        "done": True,
    }])
    config = AgentConfig(workspace_root=tmp_path)
    safety = Safety(tmp_path)
    loop = AgentLoop(config, safety, ToolRegistry(safety), Planner(llm))

    result = loop.run(private_task)
    log_text = Path(result["log_file"]).read_text(encoding="utf-8")

    assert result["summary"] == private_summary
    assert private_task not in log_text
    assert private_thought not in log_text
    assert private_summary not in log_text
    assert "task_sha256" in log_text
    assert "thought_sha256" in log_text
    assert "summary_sha256" in log_text
