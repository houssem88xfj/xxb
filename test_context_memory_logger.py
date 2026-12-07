from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from oikentic.config import AgentConfig
from oikentic.context import ContextManager
from oikentic.logger import JSONLLogger
from oikentic.memory import MemoryStore
from oikentic.safety import Safety, SafetyError


def test_context_manager_selects_relevant_files_with_budget(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "calculator.py").write_text("def add(a, b):\n    return a+b\n", encoding="utf-8")
    (tmp_path / "notes.md").write_text("unrelated notes\n", encoding="utf-8")
    safety = Safety(tmp_path)
    config = AgentConfig(workspace_root=tmp_path, max_context_tokens=256)
    result = ContextManager(safety, config).build("fix calculator add function")
    assert result["estimated_tokens"] <= 256
    assert "calculator.py" in result["text"]
    assert result["files_considered"] >= 2


def test_project_memory_persists_only_when_enabled(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    disabled = MemoryStore(safety, project_enabled=False)
    disabled.add({"task": "task", "summary": "summary", "status": "completed"})
    assert not (tmp_path / ".oikentic" / "memory.json").exists()

    enabled = MemoryStore(safety, project_enabled=True)
    enabled.add({"task": "persist task", "summary": "persist summary", "status": "completed"})
    payload = json.loads((tmp_path / ".oikentic" / "memory.json").read_text(encoding="utf-8"))
    assert payload["entries"][-1]["task"] == "persist task"
    reloaded = MemoryStore(safety, project_enabled=True)
    assert "persist task" in reloaded.context()


def test_project_memory_rejects_symlink_directory(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        (tmp_path / ".oikentic").symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Symlink creation unavailable")
    with pytest.raises((ValueError, SafetyError)):
        MemoryStore(Safety(tmp_path), project_enabled=True)


def test_jsonl_logger_redacts_secrets_and_stays_in_workspace(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    logger = JSONLLogger(safety)
    logger.log("test", {"api_key": "do-not-log", "note": "password=hunter2"})
    logger.log("second", {"note": "another event"})
    record = [json.loads(line) for line in logger.path.read_text(encoding="utf-8").splitlines()]
    logger.close()
    assert record[0]["data"]["api_key"] == "[REDACTED]"
    assert "hunter2" not in json.dumps(record)
    assert record[1]["event"] == "second"
    assert logger.path.is_relative_to(tmp_path)
    if os.name != "nt":
        import stat
        assert stat.S_IMODE(logger.directory.stat().st_mode) == 0o700


def test_file_tools_reject_secret_and_internal_metadata(tmp_path: Path) -> None:
    from oikentic.tools.files import read_file, list_files

    (tmp_path / ".env").write_text("API_KEY=secret\n", encoding="utf-8")
    (tmp_path / ".env.example").write_text("API_KEY=\n", encoding="utf-8")
    safety = Safety(tmp_path)
    assert ".env" not in list_files(safety, ".", depth=3)["files"]
    assert ".env.example" in list_files(safety, ".", depth=3)["files"]
    with pytest.raises(SafetyError):
        read_file(safety, ".env")


def test_context_finds_relevant_content_even_when_filename_is_generic(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "module.py").write_text(
        "def calculate_tax(amount):\n    return amount * 0.2\n", encoding="utf-8"
    )
    (tmp_path / "unrelated.py").write_text("def greet(): return 'hello'\n", encoding="utf-8")
    config = AgentConfig(workspace_root=tmp_path, max_context_tokens=1024)
    context = ContextManager(Safety(tmp_path), config).build("find calculate_tax")
    assert "src/module.py" in context["files_included"]
    assert "calculate_tax" in context["text"]


def test_memory_temp_collision_does_not_overwrite_existing_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace
    import oikentic.memory

    safety = Safety(tmp_path)
    store = MemoryStore(safety, project_enabled=True)
    temp = tmp_path / ".oikentic" / "memory-fixed.tmp"
    temp.parent.mkdir(parents=True, exist_ok=True)
    temp.write_text("do not delete", encoding="utf-8")
    monkeypatch.setattr(oikentic.memory, "uuid4", lambda: SimpleNamespace(hex="fixed"))
    with pytest.raises(FileExistsError):
        store.add({"task": "x", "summary": "y", "status": "completed"})
    assert temp.read_text(encoding="utf-8") == "do not delete"


def test_logger_redacts_bearer_aws_and_github_tokens(tmp_path: Path) -> None:
    import json
    from oikentic.logger import JSONLLogger

    logger = JSONLLogger(Safety(tmp_path))
    logger.log("probe", {"message": (
        "Authorization: Bearer bearer-secret "
        "AKIAABCDEFGHIJKLMNOP ghp_abcdefghijklmnopqrstuvwxyz123456"
    )})
    record = json.loads(logger.path.read_text(encoding="utf-8"))
    logger.close()
    output = record["data"]["message"]
    assert "bearer-secret" not in output
    assert "AKIAABCDEFGHIJKLMNOP" not in output
    assert "ghp_abcdefghijklmnopqrstuvwxyz123456" not in output

def test_project_memory_redacts_common_credentials(tmp_path: Path) -> None:
    import json
    from oikentic.memory import MemoryStore

    store = MemoryStore(Safety(tmp_path), project_enabled=True)
    store.add({
        "task": "Set api_key=hidden-token and AWS AKIAABCDEFGHIJKLMNOP",
        "summary": "Use ghp_abcdefghijklmnopqrstuvwxyz123456",
        "status": "completed",
    })
    saved = json.loads(store.project_path.read_text(encoding="utf-8"))
    serialized = json.dumps(saved)
    for secret in ("hidden-token", "AKIAABCDEFGHIJKLMNOP", "ghp_abcdefghijklmnopqrstuvwxyz123456"):
        assert secret not in serialized


def test_project_memory_rejects_hard_linked_file(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    metadata = workspace / ".oikentic"
    metadata.mkdir()
    external = tmp_path / "outside-memory.json"
    external.write_text('{"entries": []}', encoding="utf-8")
    try:
        (metadata / "memory.json").hardlink_to(external)
    except (OSError, NotImplementedError):
        pytest.skip("Hard-link creation is unavailable")
    with pytest.raises(ValueError, match="Memory file is unsafe"):
        MemoryStore(Safety(workspace), project_enabled=True)


def test_memory_context_prefers_relevant_history(tmp_path: Path) -> None:
    store = MemoryStore(Safety(tmp_path), project_enabled=False)
    store.add({"task": "Update the billing module", "summary": "Changed invoice calculation", "status": "completed"})
    store.add({"task": "Fix login page", "summary": "Adjusted button layout", "status": "completed"})
    context = store.context("billing invoice calculation")
    assert "billing module" in context
    assert "login page" not in context


def test_project_memory_rejects_duplicate_json_keys(tmp_path: Path) -> None:
    metadata = tmp_path / ".oikentic"
    metadata.mkdir()
    (metadata / "memory.json").write_text(
        '{"version":1,"entries":[],"entries":[]}', encoding="utf-8"
    )
    with pytest.raises(ValueError, match="Duplicate project-memory key"):
        MemoryStore(Safety(tmp_path), project_enabled=True)


def test_project_memory_rejects_invalid_entry_schema(tmp_path: Path) -> None:
    metadata = tmp_path / ".oikentic"
    metadata.mkdir()
    (metadata / "memory.json").write_text(
        '{"version":1,"entries":[{"task":[],"summary":"x","status":"completed","timestamp":"now"}]}',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Invalid project-memory values"):
        MemoryStore(Safety(tmp_path), project_enabled=True)
