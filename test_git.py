from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from oikentic.safety import Safety, SafetyError
from oikentic.tools import git


def _git_raw(path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args], cwd=path, check=True, capture_output=True, text=True
    )


def _init_repo(path: Path) -> None:
    _git_raw(path, "init")
    _git_raw(path, "config", "user.name", "Oikentic Test")
    _git_raw(path, "config", "user.email", "test@example.invalid")


def test_git_commit_requires_approval(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    (tmp_path / "file.txt").write_text("staged\n", encoding="utf-8")
    _git_raw(tmp_path, "add", "file.txt")
    with pytest.raises(SafetyError, match="approval denied"):
        git.git_commit(Safety(tmp_path), "test commit")


def test_git_commit_does_not_auto_stage_unstaged_or_untracked_files(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    (tmp_path / "untracked.txt").write_text("do not auto-stage\n", encoding="utf-8")
    result = git.git_commit(Safety(tmp_path, approval=lambda *_: True), "empty commit")
    assert result["committed"] is False
    assert "No staged changes" in result["error"]
    assert _git_raw(tmp_path, "status", "--short").stdout.strip() == "?? untracked.txt"


def test_git_commit_commits_only_pre_staged_files(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    (tmp_path / "selected.txt").write_text("selected\n", encoding="utf-8")
    (tmp_path / "unselected.txt").write_text("leave unstaged\n", encoding="utf-8")
    _git_raw(tmp_path, "add", "selected.txt")
    result = git.git_commit(Safety(tmp_path, approval=lambda *_: True), "selected only")
    assert result["committed"] is True
    tree = _git_raw(tmp_path, "ls-tree", "-r", "--name-only", "HEAD").stdout.splitlines()
    assert tree == ["selected.txt"]
    assert _git_raw(tmp_path, "status", "--short").stdout.strip() == "?? unselected.txt"


def test_git_commit_validates_final_mutation_through_safety_check_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init_repo(tmp_path)
    (tmp_path / "selected.txt").write_text("selected\n", encoding="utf-8")
    _git_raw(tmp_path, "add", "selected.txt")

    original_check = Safety.check_command
    checked_commits: list[list[str]] = []

    def recording_check(
        safety: Safety,
        command: str | list[str],
        cwd: str | Path | None = None,
        *,
        allow_git_commit: bool = False,
    ) -> list[str]:
        argv = original_check(
            safety, command, cwd=cwd, allow_git_commit=allow_git_commit
        )
        if allow_git_commit:
            checked_commits.append(argv)
        return argv

    monkeypatch.setattr(Safety, "check_command", recording_check)
    result = git.git_commit(Safety(tmp_path, approval=lambda *_: True), "checked")

    assert result["committed"] is True
    assert checked_commits == [["git", "commit", "-m", "checked"]]


def test_git_approval_receives_exact_staged_file_and_diff(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    (tmp_path / "change.txt").write_text("change\n", encoding="utf-8")
    _git_raw(tmp_path, "add", "change.txt")
    approvals: list[tuple[str, dict[str, object]]] = []

    def approve(operation: str, details: dict[str, object]) -> bool:
        approvals.append((operation, details))
        return True

    result = git.git_commit(Safety(tmp_path, approval=approve), "reviewed change")
    assert result["committed"] is True
    operation, details = approvals[0]
    assert operation == "git_commit"
    assert details["staged_files"] == ["change.txt"]
    assert "change" in str(details["staged_diff"])


def test_git_commit_aborts_when_staged_index_changes_during_approval(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    (tmp_path / "first.txt").write_text("first\n", encoding="utf-8")
    _git_raw(tmp_path, "add", "first.txt")
    approved_once = False

    def approve(_operation: str, _details: dict[str, object]) -> bool:
        nonlocal approved_once
        if not approved_once:
            approved_once = True
            (tmp_path / "second.txt").write_text("second\n", encoding="utf-8")
            _git_raw(tmp_path, "add", "second.txt")
        return True

    result = git.git_commit(Safety(tmp_path, approval=approve), "index changed")
    assert result["committed"] is False
    assert "changed after approval" in result["error"]
    head = subprocess.run(
        ["git", "rev-parse", "--verify", "HEAD"], cwd=tmp_path,
        capture_output=True, text=True, check=False,
    )
    assert head.returncode != 0


def test_git_refuses_to_escape_into_parent_repository(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    workspace = tmp_path / "nested-workspace"
    workspace.mkdir()
    result = git.git_status(Safety(workspace))
    assert result["exit_code"] == 128
    assert "outside workspace" in result["stderr"]


def test_git_status_is_read_only_and_returns_result(tmp_path: Path) -> None:
    result = git.git_status(Safety(tmp_path))
    assert isinstance(result["exit_code"], int)
    assert result["exit_code"] != 0


def test_git_commit_refuses_pre_staged_ssh_path(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    ssh_dir = tmp_path / ".ssh"
    ssh_dir.mkdir()
    (ssh_dir / "id_rsa").write_text("private-key", encoding="utf-8")
    _git_raw(tmp_path, "add", ".ssh/id_rsa")
    result = git.git_commit(Safety(tmp_path, approval=lambda *_: True), "unsafe")
    assert result["committed"] is False
    assert ".ssh" in result["error"]


def test_git_log_patch_excludes_ssh_file_contents(tmp_path: Path) -> None:
    from oikentic.tools.shell import run_command

    _init_repo(tmp_path)
    ssh_dir = tmp_path / ".ssh"
    ssh_dir.mkdir()
    (ssh_dir / "id_rsa").write_text("SENSITIVE_PRIVATE_MATERIAL", encoding="utf-8")
    (tmp_path / "safe.txt").write_text("safe", encoding="utf-8")
    _git_raw(tmp_path, "add", "-A")
    _git_raw(tmp_path, "commit", "-m", "initial")
    result = run_command(Safety(tmp_path), "git log -p")
    assert result["exit_code"] == 0
    assert "SENSITIVE_PRIVATE_MATERIAL" not in result["stdout"]


def test_git_commit_does_not_execute_repository_hooks(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    marker = tmp_path / "hook-ran.txt"
    hook_dir = tmp_path / ".git" / "hooks"
    hook_dir.mkdir(exist_ok=True)
    hook = hook_dir / "pre-commit"
    hook.write_text(f"#!/bin/sh\nprintf ran > '{marker}'\n", encoding="utf-8")
    hook.chmod(0o755)
    (tmp_path / "safe.txt").write_text("safe\n", encoding="utf-8")
    _git_raw(tmp_path, "add", "safe.txt")
    result = git.git_commit(Safety(tmp_path, approval=lambda *_: True), "hook test")
    assert result["committed"] is True
    assert not marker.exists()


def test_git_rejects_external_git_metadata_directory(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    external_git_dir = tmp_path / "external.git"
    workspace.mkdir()
    subprocess.run(
        ["git", "init", f"--separate-git-dir={external_git_dir}", str(workspace)],
        check=True, capture_output=True, text=True,
    )
    result = git.git_status(Safety(workspace))
    assert result["exit_code"] == 128
    assert "metadata directory is outside workspace" in result["stderr"]


def test_git_ignores_inherited_external_git_dir_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    external = tmp_path / "external"
    workspace = tmp_path / "workspace"
    external.mkdir()
    workspace.mkdir()
    _init_repo(external)
    (external / "external-secret.txt").write_text("outside", encoding="utf-8")
    _git_raw(external, "add", "external-secret.txt")
    monkeypatch.setenv("GIT_DIR", str(external / ".git"))

    result = git.git_status(Safety(workspace))
    assert result["exit_code"] != 0
    assert "external-secret.txt" not in result["stdout"]


def test_git_environment_disables_lazy_network_fetch(tmp_path: Path) -> None:
    from oikentic.tools.git_helpers import _git_environment

    safety = Safety(tmp_path)
    env = _git_environment(safety)
    assert env["GIT_NO_LAZY_FETCH"] == "1"
    assert env["GIT_TERMINAL_PROMPT"] == "0"


def test_git_commit_refuses_sensitive_file_renamed_to_safe_name(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    (tmp_path / ".env").write_text("API_TOKEN=private-value\n", encoding="utf-8")
    _git_raw(tmp_path, "add", ".env")
    _git_raw(tmp_path, "commit", "-m", "baseline")
    _git_raw(tmp_path, "mv", ".env", "notes.txt")

    result = git.git_commit(Safety(tmp_path, approval=lambda *_: True), "rename secret")

    assert result["committed"] is False
    assert "sensitive path" in result["error"]
    assert _git_raw(tmp_path, "rev-parse", "HEAD").stdout.strip()


def test_git_commit_refuses_staged_hard_link(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    external = tmp_path / "outside.txt"
    external.write_text("OUTSIDE_WORKSPACE_SECRET\n", encoding="utf-8")
    _init_repo(workspace)
    try:
        (workspace / "notes.txt").hardlink_to(external)
    except (OSError, NotImplementedError):
        pytest.skip("Hard-link creation is unavailable")
    _git_raw(workspace, "add", "notes.txt")

    result = git.git_commit(Safety(workspace, approval=lambda *_: True), "hard link")

    assert result["committed"] is False
    assert "hard-linked" in result["error"]
