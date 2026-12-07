from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from oikentic.safety import Safety, SafetyError
from oikentic.tools.files import read_file, write_file
from oikentic.tools import ToolRegistry


def test_read_file_refuses_hard_linked_source(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    external = tmp_path / "outside.txt"
    external.write_text("outside content", encoding="utf-8")
    try:
        (workspace / "notes.txt").hardlink_to(external)
    except (OSError, NotImplementedError):
        pytest.skip("Hard-link creation is unavailable")
    with pytest.raises(SafetyError, match="Hard-linked"):
        read_file(Safety(workspace), "notes.txt")


def test_read_file_enforces_byte_limit_if_file_grows_after_stat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import oikentic.tools.files as file_tools

    safety = Safety(tmp_path)
    write_file(safety, "small.txt", "1234")
    original_fstat = os.fstat

    def stale_fstat(fd: int) -> SimpleNamespace:
        actual = original_fstat(fd)
        return SimpleNamespace(st_mode=actual.st_mode, st_nlink=1, st_size=0)

    monkeypatch.setattr(file_tools.os, "fstat", stale_fstat)
    with pytest.raises(ValueError, match="exceeded the read limit"):
        read_file(safety, "small.txt", max_bytes=2)


def test_registry_rejects_non_finite_numbers(tmp_path: Path) -> None:
    result = ToolRegistry(Safety(tmp_path)).call(
        "run_command", {"cmd": "echo safe", "timeout": float("nan")}
    )
    assert result["error"].startswith("invalid arguments:")
