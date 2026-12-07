from __future__ import annotations

import json
from pathlib import Path
from typing import Sequence

from oikentic.config import AgentConfig
from oikentic.loop import AgentLoop
from oikentic.planner import Planner
from oikentic.safety import Safety
from oikentic.tools import ToolRegistry


class MockCodingLLM:
    """Deterministic local model stand-in for a create-function-and-test task."""

    def __init__(self) -> None:
        self.responses = [
            {"thought": "Create the implementation file.", "action": "write_file",
             "arguments": {"path": "calculator.py", "content": "def add(a: int, b: int) -> int:\n    return a + b\n"}, "done": False},
            {"thought": "Add a focused regression test.", "action": "write_file",
             "arguments": {"path": "tests/test_calculator.py", "content": "from calculator import add\n\ndef test_add():\n    assert add(2, 3) == 5\n"}, "done": False},
            {"thought": "Run the test suite.", "action": "run_tests", "arguments": {}, "done": False},
            {"thought": "The test run passed.", "action": "finish",
             "arguments": {"summary": "Added add() and a passing pytest test."}, "done": True},
        ]

    def chat(self, messages: Sequence[dict[str, str]], json_mode: bool = True) -> str:
        assert json_mode is True
        return json.dumps(self.responses.pop(0), ensure_ascii=False)


def test_e2e_mock_add_function_and_test(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    config = AgentConfig(workspace_root=tmp_path, max_steps=8, max_context_tokens=8000)
    safety = Safety(tmp_path, approval=lambda *_: True, command_timeout=30)
    llm = MockCodingLLM()
    agent = AgentLoop(config, safety, ToolRegistry(safety), Planner(llm))
    result = agent.run("Add an add function and test it")

    assert result["status"] == "completed"
    assert (tmp_path / "calculator.py").is_file()
    assert (tmp_path / "tests" / "test_calculator.py").is_file()
    assert len(llm.responses) == 0
    assert result["steps"] == 4
    log_path = Path(str(result["log_file"]))
    assert log_path.is_file()
    records = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    assert any(item["event"] == "tool_observed" for item in records)
    assert records[-1]["data"]["status"] == "completed"
