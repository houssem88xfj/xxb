from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Sequence

from oikentic.config import AgentConfig
from oikentic.loop import AgentLoop
from oikentic.planner import Planner
from oikentic.safety import Safety
from oikentic.tools import ToolRegistry


class FixedPlannerClient:
    def __init__(self) -> None:
        self.calls = 0

    def chat(self, messages: Sequence[dict[str, str]], json_mode: bool = True) -> str:
        self.calls += 1
        if self.calls == 1:
            payload = {"thought": "inspect", "action": "write_file",
                       "arguments": {"path": "reviewed.txt", "content": "approved"}, "done": False}
        else:
            payload = {"thought": "done", "action": "finish",
                       "arguments": {"summary": "finished"}, "done": True}
        return json.dumps(payload)


def _config(root: Path) -> AgentConfig:
    return AgentConfig(
        workspace_root=root,
        feature_flags={
            "repo_map_ast": True,
            "task_templates": True,
            "multi_step_plan_review": True,
            "project_memory": False,
        },
    )


def test_review_denial_prevents_tool_execution(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    seen: list[dict[str, Any]] = []
    loop = AgentLoop(
        _config(tmp_path), safety, ToolRegistry(safety), Planner(FixedPlannerClient()),
        review_action=lambda details: seen.append(details) is None and False,
    )
    result = loop.run("Create reviewed file")
    assert result["status"] == "review_denied"
    assert not (tmp_path / "reviewed.txt").exists()
    assert seen[0]["action"] == "write_file"


def test_review_approval_is_required_before_each_action(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    reviewed: list[str] = []

    def approve(details: dict[str, Any]) -> bool:
        reviewed.append(str(details["action"]))
        return True

    loop = AgentLoop(
        _config(tmp_path), safety, ToolRegistry(safety), Planner(FixedPlannerClient()),
        review_action=approve,
    )
    result = loop.run("Create reviewed file")
    assert result["status"] == "completed"
    assert reviewed == ["write_file", "finish"]
    assert (tmp_path / "reviewed.txt").read_text(encoding="utf-8") == "approved"


def test_review_enabled_without_reviewer_fails_closed(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    loop = AgentLoop(
        _config(tmp_path), safety, ToolRegistry(safety), Planner(FixedPlannerClient())
    )
    result = loop.run("Create reviewed file")
    assert result["status"] == "review_unavailable"
    assert not (tmp_path / "reviewed.txt").exists()


def test_oversized_task_is_rejected_before_logging(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    loop = AgentLoop(
        AgentConfig(workspace_root=tmp_path), safety, ToolRegistry(safety),
        Planner(FixedPlannerClient()),
    )
    try:
        loop.run("x" * 20_001)
    except ValueError as exc:
        assert "20000" in str(exc)
    else:
        raise AssertionError("oversized task should be rejected")


def test_review_callback_must_return_exact_true(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    loop = AgentLoop(
        _config(tmp_path), safety, ToolRegistry(safety), Planner(FixedPlannerClient()),
        review_action=lambda _details: 1,
    )
    result = loop.run("Create reviewed file")
    assert result["status"] == "review_denied"
    assert not (tmp_path / "reviewed.txt").exists()
