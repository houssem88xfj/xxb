from __future__ import annotations

from pathlib import Path

import pytest

from oikentic.safety import Safety, SafetyError

def test_python_script_approval_contains_complete_source(tmp_path: Path) -> None:
    script = tmp_path / "review_me.py"
    source = "print('human review marker')\n"
    script.write_text(source, encoding="utf-8")
    seen: dict[str, object] = {}

    def approve(operation: str, details: dict[str, object]) -> bool:
        seen.update(operation=operation, details=details)
        return True

    safety = Safety(tmp_path, approval=approve)
    assert safety.check_command(["python", "review_me.py"]) == ["python", "review_me.py"]
    details = seen["details"]
    assert isinstance(details, dict)
    assert details["script_source_complete"] == source
    assert details["script_path"] == "review_me.py"
    assert details["kind"] == "python_script"


def test_python_script_larger_than_complete_review_limit_is_denied(tmp_path: Path) -> None:
    (tmp_path / "large.py").write_text("#" + "x" * 5000, encoding="utf-8")
    safety = Safety(tmp_path, approval=lambda *_: True)
    with pytest.raises(SafetyError, match="complete review limit"):
        safety.check_command(["python", "large.py"])


def test_pytest_approval_includes_test_inventory_and_conftest_source(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "conftest.py").write_text("SECRET_FIXTURE = 'reviewed'\n", encoding="utf-8")
    (tmp_path / "tests" / "test_sample.py").write_text("def test_ok(): assert True\n", encoding="utf-8")
    seen: dict[str, object] = {}

    def approve(operation: str, details: dict[str, object]) -> bool:
        seen.update(operation=operation, details=details)
        return True

    safety = Safety(tmp_path, approval=approve)
    safety.check_command(["pytest", "-q"])
    details = seen["details"]
    assert isinstance(details, dict)
    assert details["test_file_count"] == 1
    assert details["test_files"] == ["tests/test_sample.py"]
    assert details["conftest_files"][0]["source_complete"] == "SECRET_FIXTURE = 'reviewed'\n"


def test_pytest_explicit_plugin_loading_is_blocked(tmp_path: Path) -> None:
    safety = Safety(tmp_path, approval=lambda *_: True)
    with pytest.raises(SafetyError, match="plugin loading"):
        safety.check_command(["pytest", "-p", "evil_plugin"])
    with pytest.raises(SafetyError, match="plugin loading"):
        safety.check_command(["pytest", "--pyargs", "some_module.tests"])


def test_approval_callback_operation_is_fail_closed_in_cli(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from oikentic.cli import _build_agent
    from oikentic.config import AgentConfig

    config = AgentConfig(workspace_root=tmp_path)
    agent, client = _build_agent(config)
    try:
        assert agent.safety.approve("unlisted_privileged_operation", {}) is False
    finally:
        client.close()



def test_python_module_pytest_cannot_load_external_plugins(tmp_path: Path) -> None:
    safety = Safety(tmp_path, approval=lambda *_: True)
    with pytest.raises(SafetyError, match="plugin loading"):
        safety.check_command(["python", "-m", "pytest", "-p", "evil_plugin"])


def test_reviewed_script_cannot_change_between_approval_and_launch(tmp_path: Path) -> None:
    script = tmp_path / "task.py"
    script.write_text("print('safe')\n", encoding="utf-8")
    safety = Safety(tmp_path, approval=lambda *_: True)
    safety.check_command(["python", "task.py"])
    script.write_text("print('changed after approval')\n", encoding="utf-8")
    with pytest.raises(SafetyError, match="changed after approval"):
        safety.verify_execution_review()


def test_reviewed_test_cannot_change_between_approval_and_launch(tmp_path: Path) -> None:
    test_file = tmp_path / "test_task.py"
    test_file.write_text("def test_safe(): assert True\n", encoding="utf-8")
    safety = Safety(tmp_path, approval=lambda *_: True)
    safety.check_command(["pytest", "-q"])
    test_file.write_text("def test_changed(): assert False\n", encoding="utf-8")
    with pytest.raises(SafetyError, match="changed after approval"):
        safety.verify_execution_review()


def test_crlf_script_digest_matches_bytes_at_execution(tmp_path: Path) -> None:
    script = tmp_path / "windows_style.py"
    script.write_bytes(b"print('first')\r\nprint('second')\r\n")
    safety = Safety(tmp_path, approval=lambda *_: True)

    safety.check_command(["python", "windows_style.py"])
    safety.verify_execution_review()


def test_crlf_pytest_sources_digest_matches_bytes_at_execution(tmp_path: Path) -> None:
    test_file = tmp_path / "test_windows_style.py"
    conftest = tmp_path / "conftest.py"
    test_file.write_bytes(b"def test_ok():\r\n    assert True\r\n")
    conftest.write_bytes(b"MARKER = 'windows'\r\n")
    safety = Safety(tmp_path, approval=lambda *_: True)

    safety.check_command(["pytest", "-q"])
    safety.verify_execution_review()


def test_pytest_filter_values_are_not_mistaken_for_file_paths(tmp_path: Path) -> None:
    (tmp_path / "test_login.py").write_text(
        "def test_login():\n    assert True\n", encoding="utf-8"
    )
    safety = Safety(tmp_path, approval=lambda *_: True)

    safety.check_command(["pytest", "-q", "-k", "login/auth", "-m", "unit"])
    safety.verify_execution_review()


def test_pytest_collection_overrides_are_rejected(tmp_path: Path) -> None:
    safety = Safety(tmp_path, approval=lambda *_: True)
    with pytest.raises(SafetyError, match="collection overrides"):
        safety.check_command(["pytest", "-q", "-o", "python_files=*.py"])
    with pytest.raises(SafetyError, match="collection overrides"):
        safety.check_command(["pytest", "--override-ini=python_files=*.py"])


def test_pytest_custom_config_is_included_in_execution_review(tmp_path: Path) -> None:
    config = tmp_path / "pytest.ini"
    test_file = tmp_path / "test_ok.py"
    config.write_bytes(b"[pytest]\npython_files = test_*.py\n")
    test_file.write_text("def test_ok(): assert True\n", encoding="utf-8")
    seen: dict[str, object] = {}

    def approve(operation: str, details: dict[str, object]) -> bool:
        seen.update(operation=operation, details=details)
        return True

    safety = Safety(tmp_path, approval=approve)
    safety.check_command(["pytest", "-q", "-c", "pytest.ini"])
    details = seen["details"]
    assert isinstance(details, dict)
    assert any(item["path"] == "pytest.ini" for item in details["pytest_config_files"])
    safety.verify_execution_review()


def test_explicit_pytest_target_still_reviews_root_conftest(tmp_path: Path) -> None:
    root_conftest = tmp_path / "conftest.py"
    test_folder = tmp_path / "tests"
    test_folder.mkdir()
    test_file = test_folder / "test_target.py"
    root_conftest.write_text("import os\n", encoding="utf-8")
    test_file.write_text("def test_ok(): assert True\n", encoding="utf-8")
    seen: dict[str, object] = {}

    def approve(operation: str, details: dict[str, object]) -> bool:
        seen.update(operation=operation, details=details)
        return True

    safety = Safety(tmp_path, approval=approve)
    safety.check_command(["pytest", "-q", "tests/test_target.py"])
    details = seen["details"]
    assert isinstance(details, dict)
    assert any(item["path"] == "conftest.py" for item in details["conftest_files"])
    assert "tests/test_target.py" in details["test_files"]
    safety.verify_execution_review()


def test_default_pytest_config_is_included_and_bound(tmp_path: Path) -> None:
    config = tmp_path / "pyproject.toml"
    config.write_text(
        "[tool.pytest.ini_options]\npython_files = ['test_*.py']\n",
        encoding="utf-8",
    )
    (tmp_path / "test_default_config.py").write_text(
        "def test_ok(): assert True\n", encoding="utf-8"
    )
    safety = Safety(tmp_path, approval=lambda *_: True)

    safety.check_command(["pytest", "-q"])
    safety.verify_execution_review()
    config.write_text(
        "[tool.pytest.ini_options]\npython_files = ['*_danger.py']\n",
        encoding="utf-8",
    )
    safety.check_command(["pytest", "-q"])
    config.write_text(config.read_text(encoding="utf-8") + "# changed after approval\n", encoding="utf-8")
    with pytest.raises(SafetyError, match="changed after approval"):
        safety.verify_execution_review()


def test_execution_review_rejects_source_that_grows_beyond_verification_cap(
    tmp_path: Path,
) -> None:
    script = tmp_path / "grow.py"
    script.write_text("print('approved')\n", encoding="utf-8")
    safety = Safety(tmp_path, approval=lambda *_: True)
    safety.check_command(["python", "grow.py"])
    script.write_bytes(b"x" * 20_000_001)

    with pytest.raises(SafetyError, match="exceeded the size limit"):
        safety.verify_execution_review()
