"""Safe npm lifecycle-script discovery for explicit human approval previews."""
from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Sequence

from oikentic.file_io import FileReadError, read_bounded_text
from oikentic.safety import SafetyError

if TYPE_CHECKING:
    from oikentic.safety import Safety

_MAX_PACKAGE_JSON_BYTES = 1_000_000
_MAX_SCRIPT_PREVIEW_CHARS = 10_000

def _npm_script_preview(
    safety: "Safety", arguments: Sequence[str], cwd: Path
) -> dict[str, object]:
    """Load a bounded package script map so the human sees what npm may execute."""
    package_root = cwd
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        if argument == "--prefix":
            if index + 1 >= len(arguments):
                raise SafetyError("مسار npm prefix مفقود / npm --prefix requires a path")
            package_root = safety.resolve_path(arguments[index + 1], relative_to=cwd, must_exist=True)
            index += 2
            continue
        if argument.startswith("--prefix="):
            package_root = safety.resolve_path(
                argument.split("=", 1)[1], relative_to=cwd, must_exist=True
            )
        if argument in {"-w", "--workspace", "--workspaces", "--include-workspace-root"} or argument.startswith(
            "--workspace="
        ):
            raise SafetyError(
                "تشغيل npm workspaces غير مدعوم دون معاينة كل حزمة / "
                "npm workspace scripts are blocked until every package script can be previewed"
            )
        index += 1

    search_root = package_root
    package_path: Path | None = None
    while search_root == safety.root or search_root.is_relative_to(safety.root):
        candidate = safety.resolve_file_path(
            "package.json", must_exist=False, relative_to=search_root
        )
        if candidate.is_file():
            package_path = candidate
            break
        if search_root == safety.root:
            break
        search_root = search_root.parent
    if package_path is None:
        return {
            "package_json": "not found in selected npm prefix or its workspace ancestors",
            "scripts": {},
            "script_preview_complete": True,
        }
    try:
        package = json.loads(read_bounded_text(package_path, _MAX_PACKAGE_JSON_BYTES))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, FileReadError) as exc:
        raise SafetyError(
            f"تعذر قراءة package.json بأمان / Could not read package.json safely: {exc}"
        ) from exc
    if not isinstance(package, dict):
        raise SafetyError("package.json يجب أن يكون كائناً / package.json must be an object")
    raw_scripts = package.get("scripts", {})
    if not isinstance(raw_scripts, dict):
        raise SafetyError("قسم scripts غير صالح / package.json scripts must be an object")
    scripts: dict[str, str] = {}
    for name, command in list(raw_scripts.items())[:100]:
        if not isinstance(name, str) or not isinstance(command, str):
            continue
        if len(name) > 100 or len(command) > 2_000:
            raise SafetyError(
                "أحد سكربتات npm أطول من حد المعاينة / "
                "An npm script exceeds the complete approval-preview limit"
            )
        scripts[name] = command
    preview_chars = sum(len(name) + len(command) for name, command in scripts.items())
    if len(raw_scripts) > 100 or preview_chars > _MAX_SCRIPT_PREVIEW_CHARS:
        raise SafetyError(
            "قائمة سكربتات npm أكبر من حد المعاينة؛ لن يتم تشغيلها / "
            "npm scripts exceed the complete approval-preview limit; execution refused"
        )
    return {
        "package_json": str(package_path),
        "scripts": scripts,
        "script_preview_complete": True,
    }


def _npm_operation(arguments: Sequence[str]) -> str:
    """Find npm's first command while skipping recognized leading global options."""
    takes_value = {
        "--prefix", "--cache", "--registry", "--userconfig", "--globalconfig",
        "--workspace", "-w", "--auth-type", "--fetch-retries", "--fetch-timeout",
        "--loglevel", "--location", "--omit", "--include", "--install-strategy",
    }
    index = 0
    while index < len(arguments):
        item = arguments[index]
        if item in {"--version", "-v"}:
            return item
        if item in takes_value:
            index += 2
            continue
        if item.startswith("--") and "=" in item:
            index += 1
            continue
        if item.startswith("-"):
            index += 1
            continue
        return item.lower()
    return ""


