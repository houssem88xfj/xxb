from __future__ import annotations

from pathlib import Path

import pytest

from oikentic.safety import Safety
from oikentic.tools import ToolRegistry
from oikentic.tools import git
from oikentic.tools.files import write_file
from oikentic.tools.shell import run_command


def test_tool_schemas_reject_oversized_arguments(tmp_path: Path) -> None:
    registry = ToolRegistry(Safety(tmp_path))
    assert registry.call("search_code", {"query": "x" * 1001})["error"].startswith(
        "invalid arguments:"
    )
    assert registry.call("run_command", {"cmd": "x" * 4001})["error"].startswith(
        "invalid arguments:"
    )
    assert registry.call("finish", {"summary": "x" * 4001})["error"].startswith(
        "invalid arguments:"
    )

def test_file_writer_rejects_nul_and_oversized_path(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    with pytest.raises(ValueError):
        write_file(safety, "file.txt", "a\x00b")
    with pytest.raises(ValueError):
        write_file(safety, "x" * 1025, "content")

def test_run_command_rejects_oversized_command(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        run_command(Safety(tmp_path), "x" * 4001)

def test_git_commit_refuses_truncated_staged_file_listing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_git(_safety: Safety, *_args: str, **_kwargs: object) -> dict[str, object]:
        return {"stdout": "file.py\x00", "stderr": "", "exit_code": 0, "output_truncated": True}

    monkeypatch.setattr(git, "_git", fake_git)
    result = git.git_commit(Safety(tmp_path), "checked")

    assert result["committed"] is False
    assert "complete staged file list" in str(result["error"])
