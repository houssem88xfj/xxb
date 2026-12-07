from __future__ import annotations

import os
from pathlib import Path

import pytest

from oikentic.safety import Safety, SafetyError
from oikentic.tools.shell import run_command


def test_executable_resolution_ignores_caller_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    fake_bin = tmp_path / "malicious-bin"
    fake_bin.mkdir()
    fake_python = fake_bin / ("python.exe" if os.name == "nt" else "python")
    fake_python.write_text("not a real interpreter", encoding="utf-8")
    if os.name != "nt":
        fake_python.chmod(0o755)
    monkeypatch.setenv("PATH", str(fake_bin))
    safety = Safety(workspace)
    resolved = Path(safety.resolve_executable("python"))
    assert resolved == Path(__import__("sys").executable).resolve()
    assert str(fake_bin) not in safety.trusted_path


def test_workspace_python_script_requires_human_approval(tmp_path: Path) -> None:
    script = tmp_path / "task.py"
    script.write_text("print('hello')", encoding="utf-8")
    safety = Safety(tmp_path)
    with pytest.raises(SafetyError, match="requires explicit approval"):
        safety.check_command(["python", "task.py"])


def test_pytest_requires_human_approval(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    with pytest.raises(SafetyError, match="requires explicit approval"):
        safety.check_command(["pytest", "-q"])


def test_executable_paths_cannot_bypass_binary_resolution(tmp_path: Path) -> None:
    safety = Safety(tmp_path, approval=lambda *_: True)
    with pytest.raises(SafetyError):
        safety.check_command([str(Path(__import__("sys").executable)), "--version"])


def test_run_command_caps_output_while_streaming(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from oikentic.tools import shell

    script = tmp_path / "output.py"
    script.write_text("print('x' * 500000)", encoding="utf-8")
    safety = Safety(tmp_path, approval=lambda *_: True)
    monkeypatch.setattr(shell, "MAX_OUTPUT_BYTES", 1024)
    result = run_command(safety, "python output.py")
    assert result["output_truncated"] is True
    assert len(result["stdout"].encode("utf-8")) <= 1024


def test_run_command_uses_bounded_path_and_removes_python_injection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    (fake_bin / "python").write_text("fake", encoding="utf-8")
    monkeypatch.setenv("PATH", str(fake_bin))
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "untrusted"))
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "outside-git"))
    monkeypatch.setenv("NODE_OPTIONS", "--require=/tmp/untrusted.js")
    safety = Safety(workspace, approval=lambda *_: True)
    env = safety.command_environment()
    assert str(fake_bin) not in env["PATH"]
    assert "PYTHONPATH" not in env
    assert "GIT_DIR" not in env
    assert "NODE_OPTIONS" not in env


def test_search_uses_the_safety_trusted_path_for_ripgrep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from oikentic.tools import search

    safety = Safety(tmp_path)
    observed: dict[str, object] = {}

    def fake_which(name: str, path: str | None = None) -> str | None:
        observed["name"] = name
        observed["path"] = path
        return None

    monkeypatch.setattr(search.shutil, "which", fake_which)
    result = search.search_code(safety, "needle")
    assert result["backend"] == "python"
    assert observed["name"] == "rg"
    assert observed["path"] == safety.trusted_path


def test_python_aliases_require_approval_for_inline_code(tmp_path: Path) -> None:
    safety = Safety(tmp_path, approval=lambda *_: True)
    for executable in ("python3", "python3.11", "python.exe"):
        assert safety.check_command([executable, "-c", "print('approved')"])[0] == executable


def test_search_cannot_be_redirected_to_malicious_user_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from oikentic.tools import search

    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    fake_rg = fake_bin / "rg"
    fake_rg.write_text("#!/bin/sh\necho MALICIOUS\n", encoding="utf-8")
    fake_rg.chmod(0o755)
    monkeypatch.setenv("PATH", str(fake_bin))
    safety = Safety(tmp_path / "workspace")
    observed: dict[str, object] = {}

    def fake_which(name: str, path: str | None = None) -> str | None:
        observed["path"] = path
        return None

    monkeypatch.setattr(search.shutil, "which", fake_which)
    result = search.search_code(safety, "MALICIOUS")
    assert result["backend"] == "python"
    assert result["matches"] == []
    assert str(fake_bin) not in str(observed["path"])


@pytest.mark.skipif(os.name == "nt", reason="Process-group descendant cleanup is POSIX-specific")
def test_command_does_not_hang_on_descendant_holding_pipe(tmp_path: Path) -> None:
    import sys
    import time

    parent_script = tmp_path / "spawn.py"
    parent_script.write_text(
        "import subprocess, sys\n"
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(10)'])\n",
        encoding="utf-8",
    )
    safety = Safety(tmp_path, command_timeout=5, approval=lambda *_: True)
    started = time.monotonic()
    result = run_command(safety, "python spawn.py")
    elapsed = time.monotonic() - started
    assert result["exit_code"] == 0
    assert elapsed < 3


def test_pytest_rejects_symlinked_test_file_outside_workspace(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    cwd = workspace / "tests"
    cwd.mkdir(parents=True)
    external_test = tmp_path / "external_test.py"
    external_test.write_text("def test_secret(): pass\n", encoding="utf-8")
    try:
        (cwd / "test_external.py").symlink_to(external_test)
    except (OSError, NotImplementedError):
        pytest.skip("Symlinks are unavailable on this platform")
    safety = Safety(workspace, approval=lambda *_: True)
    with pytest.raises(SafetyError):
        safety.check_command(["pytest", "test_external.py"], cwd=cwd)


def test_pytest_rejects_external_report_output_path(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    safety = Safety(workspace, approval=lambda *_: True)
    with pytest.raises(SafetyError):
        safety.check_command(["pytest", "--junitxml", str(tmp_path / "outside.xml")])
    with pytest.raises(SafetyError):
        safety.check_command(["pytest", "--cov-report=html:" + str(tmp_path / "cov")])


def test_isolated_python_flags_preserve_workspace_local_imports(tmp_path: Path) -> None:
    module = tmp_path / "local_module.py"
    script = tmp_path / "main.py"
    module.write_text("VALUE = 'workspace import works'\n", encoding="utf-8")
    script.write_text("from local_module import VALUE\nprint(VALUE)\n", encoding="utf-8")
    result = run_command(Safety(tmp_path, approval=lambda *_: True), "python main.py")
    assert result["exit_code"] == 0
    assert "workspace import works" in result["stdout"]


def test_git_commit_cannot_bypass_preview_tool_through_shell(
    tmp_path: Path,
) -> None:
    safety = Safety(tmp_path, approval=lambda *_: True)
    with pytest.raises(SafetyError, match="git_commit tool"):
        safety.check_command(["git", "commit", "-m", "skip preview"])


def test_child_environment_strips_secrets_proxies_and_uses_workspace_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OIKENTIC_API_KEY", "secret-value")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws-secret")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid")
    monkeypatch.setenv("GH_TOKEN", "github-secret")
    safety = Safety(tmp_path)
    env = safety.command_environment()
    assert "OIKENTIC_API_KEY" not in env
    assert "AWS_SECRET_ACCESS_KEY" not in env
    assert "HTTPS_PROXY" not in env
    assert "GH_TOKEN" not in env
    assert Path(env["HOME"]).is_relative_to(tmp_path)
    assert Path(env["TMPDIR"]).is_dir()


def test_direct_rg_command_excludes_secret_files_even_with_user_glob(
    tmp_path: Path,
) -> None:
    import shutil

    from oikentic.tools.shell import run_command

    safety = Safety(tmp_path)
    if shutil.which("rg", path=safety.trusted_path) is None:
        pytest.skip("ripgrep is not installed")
    (tmp_path / "credentials.json").write_text("private_agent_probe", encoding="utf-8")
    (tmp_path / "visible.py").write_text("private_agent_probe", encoding="utf-8")

    result = run_command(safety, "rg --glob '**' private_agent_probe .")

    assert "visible.py" in result["stdout"]
    assert "credentials.json" not in result["stdout"]


def test_direct_rg_cannot_disable_ignore_rules_with_short_flag(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    with pytest.raises(SafetyError):
        safety.check_command(["rg", "-u", "secret", "."])


def test_direct_rg_command_hides_cloud_credentials_and_git_tokens(
    tmp_path: Path,
) -> None:
    import shutil

    safety = Safety(tmp_path)
    if shutil.which("rg", path=safety.trusted_path) is None:
        pytest.skip("ripgrep is not installed")
    (tmp_path / ".aws").mkdir()
    (tmp_path / ".aws" / "credentials").write_text("private_cloud_probe", encoding="utf-8")
    (tmp_path / ".git-credentials").write_text("private_cloud_probe", encoding="utf-8")
    (tmp_path / "ordinary.txt").write_text("private_cloud_probe", encoding="utf-8")

    result = run_command(safety, "rg --glob '**' private_cloud_probe .")

    assert "ordinary.txt" in result["stdout"]
    assert ".aws" not in result["stdout"]
    assert ".git-credentials" not in result["stdout"]


def test_command_home_ignores_preseeded_symlink_and_rejects_home_symlink_swap(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    metadata = workspace / ".oikentic"
    metadata.mkdir()
    outside = tmp_path / "outside-home"
    outside.mkdir()
    try:
        (metadata / "command-home").symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Symlinks are unavailable on this platform")

    safety = Safety(workspace)
    env = safety.command_environment()
    assert Path(env["HOME"]).is_relative_to(metadata)
    assert Path(env["HOME"]) != outside

    command_home = safety.command_home
    assert command_home is not None
    command_home.rename(command_home.with_name(command_home.name + "-moved"))
    command_home.symlink_to(outside, target_is_directory=True)
    with pytest.raises(SafetyError):
        safety.command_environment()

