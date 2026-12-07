from __future__ import annotations

from pathlib import Path

import pytest

from oikentic.safety import Safety, SafetyError


def test_git_allowlist_setting_is_respected(tmp_path: Path) -> None:
    safety = Safety(tmp_path, allow_commands={"python"})
    with pytest.raises(SafetyError):
        safety.check_command(["git", "status"])

def test_sensitive_cloud_credential_paths_are_blocked(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    for path in (
        ".aws/credentials", ".azure/profile.json", ".kube/config",
        ".docker/config.json", ".config/gcloud/credentials.db", ".npmrc", ".netrc",
    ):
        with pytest.raises(SafetyError):
            safety.resolve_file_path(path)


def test_rg_rejects_external_ignore_and_file_list_inputs(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    for command in (
        ["rg", "--ignore-file", "/etc/passwd", "needle", "."],
        ["rg", "--files-from", "/etc/passwd"],
        ["rg", "--config", "/etc/rg.conf", "needle", "."],
        ["rg", "--pre", "cat", "needle", "."],
    ):
        with pytest.raises(SafetyError):
            safety.check_command(command)

def test_rg_thread_and_numeric_options_are_bounded(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    with pytest.raises(SafetyError):
        safety.check_command(["rg", "--threads", "128", "needle", "."])
    with pytest.raises(SafetyError):
        safety.check_command(["rg", "--max-count", "-1", "needle", "."])


def test_sensitive_credential_directory_cannot_be_workspace(tmp_path: Path) -> None:
    with pytest.raises(SafetyError):
        Safety(tmp_path / ".aws")


def test_python_executable_aliases_use_isolated_interpreter(tmp_path: Path) -> None:
    import sys

    safety = Safety(tmp_path, approval=lambda *_: True)
    for alias in ("python.exe", "python3.exe", "python3.11"):
        prepared = safety.prepare_command([alias, "--version"])
        assert prepared[0] == sys.executable
        assert prepared[1:3] == ["-E", "-s"]


def test_pip_and_pytest_aliases_use_isolated_python_modules(tmp_path: Path) -> None:
    import sys

    safety = Safety(tmp_path, approval=lambda *_: True)
    pip_command = safety.prepare_command(["pip3", "--version"])
    pytest_command = safety.prepare_command(["pytest.exe", "--version"])
    assert pip_command[:5] == [sys.executable, "-E", "-s", "-m", "pip"]
    assert pytest_command[:5] == [sys.executable, "-E", "-s", "-m", "pytest"]
