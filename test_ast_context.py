from __future__ import annotations

from pathlib import Path

from oikentic.config import AgentConfig
from oikentic.context import ContextManager
from oikentic.safety import Safety


def test_ast_map_lists_symbols_without_executing_repository_code(tmp_path: Path) -> None:
    marker = tmp_path / "must-not-exist.txt"
    source = (
        "from pathlib import Path\n"
        f"Path({str(marker)!r}).write_text('executed')\n"
        "class Calculator:\n"
        "    def add(self, left, right):\n"
        "        return left + right\n"
        "async def fetch_data():\n"
        "    return None\n"
    )
    (tmp_path / "calculator.py").write_text(source, encoding="utf-8")
    config = AgentConfig(workspace_root=tmp_path, max_context_tokens=2048)
    result = ContextManager(Safety(tmp_path), config).build("inspect calculator")
    assert "Static Python AST map" in result["text"]
    assert "Calculator" in result["text"]
    assert "Calculator.add()" in result["text"]
    assert "fetch_data()" in result["text"]
    assert not marker.exists()


def test_ast_map_is_optional_and_syntax_errors_are_non_fatal(tmp_path: Path) -> None:
    (tmp_path / "broken.py").write_text("def broken(:\n", encoding="utf-8")
    config = AgentConfig(workspace_root=tmp_path, feature_flags={
        "repo_map_ast": False,
        "task_templates": True,
        "multi_step_plan_review": False,
        "project_memory": False,
    })
    result = ContextManager(Safety(tmp_path), config).build("inspect source")
    assert "Static Python AST map" not in result["text"]

    config.feature_flags["repo_map_ast"] = True
    result = ContextManager(Safety(tmp_path), config).build("inspect source")
    assert "syntax could not be parsed" in result["text"]


def test_relevant_file_context_is_prioritized_before_repository_tree(tmp_path: Path) -> None:
    (tmp_path / "main.py").write_text(
        "def compute_priority_value():\n    return 42\n", encoding="utf-8"
    )
    for index in range(40):
        (tmp_path / f"unrelated_{index:02d}.md").write_text("background notes\n", encoding="utf-8")
    config = AgentConfig(workspace_root=tmp_path, max_context_tokens=1024)
    result = ContextManager(Safety(tmp_path), config).build("inspect compute_priority_value")
    assert result["text"].startswith("## Relevant files")
    assert "compute_priority_value" in result["text"]
