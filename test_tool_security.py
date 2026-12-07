from __future__ import annotations

from pathlib import Path

import pytest

from oikentic.safety import Safety


def test_run_tests_does_not_read_symlinked_external_package_json(tmp_path: Path) -> None:
    from oikentic.tools.tests import run_tests

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "package.json"
    outside.write_text('{"scripts":{"test":"echo leaked"}}', encoding="utf-8")
    try:
        (workspace / "package.json").symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("Symlinks are unavailable on this platform")

    result = run_tests(Safety(workspace))

    assert result["exit_code"] == 2
    assert "No available test runner" in result["stderr"]


def test_npm_approval_includes_complete_package_scripts_preview(tmp_path: Path) -> None:
    import json

    observed: list[dict[str, object]] = []
    package = tmp_path / "package.json"
    package.write_text(json.dumps({"scripts": {
        "pretest": "node pretest.js",
        "test": "node run-tests.js",
        "posttest": "node posttest.js",
    }}), encoding="utf-8")
    safety = Safety(tmp_path, approval=lambda _operation, details: (observed.append(details) or True))

    safety.check_command(["npm", "test"])

    assert observed[0]["script_preview_complete"] is True
    assert observed[0]["scripts"] == {
        "pretest": "node pretest.js",
        "test": "node run-tests.js",
        "posttest": "node posttest.js",
    }


def test_npm_script_preview_respects_prefix_and_blocks_workspaces(tmp_path: Path) -> None:
    import json
    import pytest
    from oikentic.safety import SafetyError

    workspace = tmp_path / "workspace"
    package_dir = workspace / "app"
    package_dir.mkdir(parents=True)
    (package_dir / "package.json").write_text(
        json.dumps({"scripts": {"test": "node safe-test.js"}}), encoding="utf-8"
    )
    seen: list[dict[str, object]] = []
    safety = Safety(workspace, approval=lambda _op, detail: (seen.append(detail) or True))
    safety.check_command(["npm", "--prefix", "app", "test"])
    assert seen[0]["package_json"] == str(package_dir / "package.json")

    with pytest.raises(SafetyError, match="workspaces"):
        safety.check_command(["npm", "test", "--workspace", "app"])


def test_npm_script_preview_refuses_truncated_long_script(tmp_path: Path) -> None:
    import json
    import pytest
    from oikentic.safety import SafetyError

    (tmp_path / "package.json").write_text(
        json.dumps({"scripts": {"test": "x" * 3000}}), encoding="utf-8"
    )
    safety = Safety(tmp_path, approval=lambda *_: True)
    with pytest.raises(SafetyError, match="exceeds the complete approval-preview limit"):
        safety.check_command(["npm", "test"])


def test_npm_script_preview_finds_nearest_workspace_manifest(tmp_path: Path) -> None:
    import json

    workspace = tmp_path / "workspace"
    nested = workspace / "packages" / "app" / "src"
    nested.mkdir(parents=True)
    package = workspace / "packages" / "app" / "package.json"
    package.write_text(json.dumps({"scripts": {"test": "node test.js"}}), encoding="utf-8")
    seen: list[dict[str, object]] = []
    safety = Safety(workspace, approval=lambda _op, detail: (seen.append(detail) or True))

    safety.check_command(["npm", "test"], cwd=nested)

    assert seen[0]["package_json"] == str(package)
    assert seen[0]["scripts"]["test"] == "node test.js"
