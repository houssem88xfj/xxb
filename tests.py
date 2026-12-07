"""Test discovery and execution."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from oikentic.file_io import FileReadError, read_bounded_text
from oikentic.safety import Safety, SafetyError
from oikentic.tools.shell import run_command


def _safe_text(safety: Safety, relative: str, marker: str) -> bool:
    """Read at most 1 MiB from a safe project config file."""
    try:
        path = safety.resolve_file_path(relative, must_exist=True)
        if not path.is_file():
            return False
        return marker in read_bounded_text(path, 1_000_000, errors="replace")
    except (OSError, ValueError, SafetyError, FileReadError):
        return False


def _has_python_tests(safety: Safety) -> bool:
    """Detect conventional tests with bounded traversal and no symlink following."""
    root = safety.root
    if _safe_text(safety, "pytest.ini", ""):
        return True
    if _safe_text(safety, "setup.cfg", "[tool:pytest]"):
        return True
    if _safe_text(safety, "pyproject.toml", "[tool.pytest"):
        return True
    ignored = {".git", ".venv", "venv", "node_modules", ".oikentic", "__pycache__"}
    directories_seen = 0
    files_seen = 0
    for current, directories, filenames in os.walk(root, topdown=True, followlinks=False):
        directories_seen += 1
        if directories_seen > 1_000 or files_seen > 2_000:
            break
        current_path = Path(current)
        directories[:] = [
            name for name in directories
            if name not in ignored and not (current_path / name).is_symlink()
        ]
        for filename in filenames:
            files_seen += 1
            if filename.startswith("test_") and filename.endswith(".py"):
                candidate = current_path / filename
                try:
                    safety.resolve_file_path(candidate, must_exist=True)
                    return True
                except (OSError, ValueError, SafetyError):
                    continue
            if filename.endswith("_test.py"):
                candidate = current_path / filename
                try:
                    safety.resolve_file_path(candidate, must_exist=True)
                    return True
                except (OSError, ValueError, SafetyError):
                    continue
    return False


def _has_npm_test(safety: Safety) -> bool:
    """Read a bounded, non-symlink package.json and check its test script."""
    try:
        package_json = safety.resolve_file_path("package.json", must_exist=True)
        if not package_json.is_file():
            return False
        package = json.loads(read_bounded_text(package_json, 1_000_000))
    except (json.JSONDecodeError, OSError, ValueError, SafetyError, FileReadError):
        return False
    scripts = package.get("scripts", {}) if isinstance(package, dict) else {}
    return isinstance(scripts, dict) and isinstance(scripts.get("test"), str)


def run_tests(safety: Safety, cmd: str | None = None) -> dict[str, Any]:
    """Run an explicit test command or discover a configured pytest/npm test script."""
    if cmd:
        return run_command(safety, cmd)
    if _has_python_tests(safety):
        try:
            result = run_command(safety, "pytest -q --rootdir=. --confcutdir=.")
            if result.get("exit_code") != 127:
                return result
        except FileNotFoundError:
            pass
    if _has_npm_test(safety):
        try:
            result = run_command(safety, "npm test")
            if result.get("exit_code") != 127:
                return result
        except FileNotFoundError:
            pass
    return {
        "stdout": "",
        "stderr": "لم يتم العثور على إطار اختبارات متاح / No available test runner detected",
        "exit_code": 2,
        "timed_out": False,
    }


SCHEMAS = [{
    "name": "run_tests",
    "description": "Discover and run project tests.",
    "parameters": {
        "type": "object",
        "properties": {"cmd": {"type": ["string", "null"], "maxLength": 4000}},
        "required": [],
        "additionalProperties": False,
    },
    "returns": {"type": "object"},
}]
