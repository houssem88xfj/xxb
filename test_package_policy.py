from __future__ import annotations

from pathlib import Path

import pytest

from oikentic.safety import Safety, SafetyError


def test_package_manager_rejects_external_install_paths(tmp_path: Path) -> None:
    safety = Safety(tmp_path, approval=lambda *_: True)
    with pytest.raises(SafetyError):
        safety.check_command(["pip", "install", "--target", str(tmp_path.parent), "demo"])
    with pytest.raises(SafetyError):
        safety.check_command(["npm", "install", "../outside-package"])

def test_pip_file_urls_cannot_escape_workspace(tmp_path: Path) -> None:
    from oikentic.safety import SafetyError

    safety = Safety(tmp_path, approval=lambda *_: True)
    outside = tmp_path.parent / "outside-requirements.txt"
    outside.write_text("demo-package==1.0\n", encoding="utf-8")
    with pytest.raises(SafetyError):
        safety.check_command([
            "pip", "install", "--user", "--requirement", outside.as_uri()
        ])
    with pytest.raises(SafetyError):
        safety.check_command([
            "pip", "install", "--user", "--find-links=file://" + str(outside)
        ])

def test_pip_install_requires_workspace_scoped_destination(tmp_path: Path) -> None:
    from oikentic.safety import SafetyError

    safety = Safety(tmp_path, approval=lambda *_: True)
    with pytest.raises(SafetyError, match="must target the workspace"):
        safety.check_command(["pip", "install", "requests"])
    assert safety.check_command(["pip", "install", "--target", "vendor", "requests"])[0] == "pip"
    assert safety.check_command(["pip", "install", "--user", "requests"])[0] == "pip"

def test_python_module_pip_approval_is_classified_as_package_operation(
    tmp_path: Path,
) -> None:
    approvals: list[str] = []

    def approve(operation: str, _details: dict[str, object]) -> bool:
        approvals.append(operation)
        return True

    safety = Safety(tmp_path, approval=approve)
    safety.check_command(["python", "-m", "pip", "install", "--target", "vendor", "demo-package"])
    assert approvals == ["package_operation"]

def test_npm_test_requires_script_approval(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    with pytest.raises(SafetyError):
        safety.check_command(["npm", "test"])

def test_package_manager_blocks_global_or_unbounded_package_mutations(tmp_path: Path) -> None:
    from oikentic.safety import SafetyError

    safety = Safety(tmp_path, approval=lambda *_: True)
    with pytest.raises(SafetyError, match="pip uninstall"):
        safety.check_command(["pip", "uninstall", "requests"])
    with pytest.raises(SafetyError, match="Global npm operations"):
        safety.check_command(["npm", "install", "-g", "typescript"])
    with pytest.raises(SafetyError, match="target interpreter"):
        safety.check_command(["pip", "install", "--python", "/usr/bin/python", "--target", "vendor", "requests"])

def test_pip_global_flags_do_not_bypass_install_destination_policy(tmp_path: Path) -> None:
    from oikentic.safety import SafetyError

    safety = Safety(tmp_path, approval=lambda *_: True)
    with pytest.raises(SafetyError, match="must target the workspace"):
        safety.check_command(["pip", "--disable-pip-version-check", "install", "demo"])
    with pytest.raises(SafetyError, match="pip uninstall"):
        safety.check_command(["pip", "--quiet", "uninstall", "demo"])

def test_pip_local_requirement_path_must_not_be_symlinked_outside(tmp_path: Path) -> None:
    from oikentic.safety import SafetyError

    external = tmp_path.parent / "external-requirements.txt"
    external.write_text("demo-package==1.0\n", encoding="utf-8")
    try:
        (tmp_path / "requirements.txt").symlink_to(external)
    except (OSError, NotImplementedError):
        pytest.skip("Symlinks are unavailable on this platform")
    safety = Safety(tmp_path, approval=lambda *_: True)
    with pytest.raises(SafetyError):
        safety.check_command([
            "pip", "install", "--user", "--requirement", "requirements.txt"
        ])

def test_python_m_pip_install_requires_package_approval(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    with pytest.raises(SafetyError):
        safety.check_command(["python", "-m", "pip", "install", "unsafe-package"])

def test_npm_test_approval_uses_project_script_gate(tmp_path: Path) -> None:
    approvals: list[str] = []

    def approve(operation: str, _details: dict[str, object]) -> bool:
        approvals.append(operation)
        return True

    safety = Safety(tmp_path, approval=approve)
    assert safety.check_command(["npm", "test"]) == ["npm", "test"]
    assert approvals == ["project_script_execution"]

def test_npm_network_and_mutating_commands_require_approval(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    with pytest.raises(SafetyError):
        safety.check_command(["npm", "view", "some-package"])
    with pytest.raises(SafetyError):
        safety.check_command(["npm", "version", "patch"])
