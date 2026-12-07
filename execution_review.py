"""Build bounded, human-readable reviews before project code is executed."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import TYPE_CHECKING, Sequence

from oikentic.errors import SafetyError
from oikentic.file_io import FileReadError, read_bounded_bytes
from oikentic.pytest_arguments import parse_pytest_arguments

if TYPE_CHECKING:
    from oikentic.safety import Safety

_MAX_SCRIPT_REVIEW_CHARS = 4_000
_MAX_TEST_FILES = 60
_MAX_CONFTEXT_CHARS = 2_500
_MAX_TEST_FILE_BYTES = 2_000_000
_MAX_TOTAL_TEST_BYTES = 20_000_000
_MAX_CONFIG_PREVIEW_CHARS = 16_000
_MAX_CONFIG_PREVIEW_BYTES = 64_000
_DEFAULT_PYTEST_CONFIGS = ("pytest.ini", ".pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg")
_IGNORED_DIRS = {
    ".git", ".venv", "venv", "node_modules", ".oikentic", "__pycache__",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", "dist", "build",
}


def review_script(safety: "Safety", script: str, cwd: Path, kind: str) -> dict[str, object]:
    """Return the complete source of a small script; refuse incomplete previews."""
    target = safety.resolve_file_path(script, must_exist=True, relative_to=cwd)
    if not target.is_file():
        raise SafetyError("مسار السكربت ليس ملفاً / Script path is not a regular file")
    try:
        source_bytes = read_bounded_bytes(target, _MAX_SCRIPT_REVIEW_CHARS * 4)
        source = source_bytes.decode("utf-8")
    except (OSError, UnicodeDecodeError, FileReadError) as exc:
        raise SafetyError(
            "تعذرت معاينة السكربت بالكامل بأمان / "
            "Could not read the complete script preview safely"
        ) from exc
    if len(source) > _MAX_SCRIPT_REVIEW_CHARS:
        raise SafetyError(
            "السكربت أكبر من حد المعاينة الكاملة؛ لم يتم تشغيله / "
            "Script exceeds the complete review limit; execution refused"
        )
    # Hash the original bytes, not normalized text: Path.read_text() translates
    # CRLF on Windows and would invalidate the approval digest at launch time.
    digest = hashlib.sha256(source_bytes).hexdigest()
    relative_path = target.relative_to(safety.root).as_posix()
    return {
        "kind": kind,
        "script_path": relative_path,
        "script_sha256": digest,
        "script_source_complete": source,
        "reviewed_sources": [{"path": relative_path, "sha256": digest}],
        "review_warning": "This file will execute with the user's permissions.",
    }




def review_pytest_scope(
    safety: "Safety", cwd: Path, arguments: Sequence[str]
) -> dict[str, object]:
    """Inventory the complete pytest scope and preview all discovered conftest files."""
    explicit, path_values = parse_pytest_arguments(arguments)
    # Inventory from the workspace root even when a narrower test target is passed.
    # Pytest may load ancestor conftest.py files that are not inside the target folder.
    roots: list[Path] = [safety.root]

    test_files: set[Path] = set()
    conftest_files: set[Path] = set()
    for item in explicit:
        selected_path = item.split("::", 1)[0]
        try:
            candidate = safety.resolve_file_path(selected_path, must_exist=True, relative_to=cwd)
        except (OSError, ValueError, SafetyError):
            continue
        if candidate.is_file() and candidate.suffix.lower() == ".py" and candidate.name != "conftest.py":
            test_files.add(candidate)
    visited_dirs = 0
    visited_files = 0
    for root in roots:
        for current, names, filenames in os.walk(root, topdown=True, followlinks=False):
            visited_dirs += 1
            if visited_dirs > 2_000:
                raise SafetyError("نطاق pytest كبير جداً للمراجعة / Pytest scope is too large to review")
            current_path = Path(current)
            names[:] = [
                name for name in names
                if name not in _IGNORED_DIRS and not (current_path / name).is_symlink()
            ]
            for filename in filenames:
                visited_files += 1
                if visited_files > 8_000:
                    raise SafetyError("مستودع الاختبارات كبير جداً للمراجعة / Test repository is too large to review")
                candidate = current_path / filename
                if filename == "conftest.py":
                    try:
                        conftest_files.add(safety.resolve_file_path(candidate, must_exist=True))
                    except (OSError, ValueError, SafetyError):
                        continue
                elif (filename.startswith("test_") and filename.endswith(".py")) or filename.endswith("_test.py"):
                    try:
                        test_files.add(safety.resolve_file_path(candidate, must_exist=True))
                    except (OSError, ValueError, SafetyError):
                        continue
                if len(test_files) > _MAX_TEST_FILES:
                    raise SafetyError(
                        "عدد ملفات الاختبار يتجاوز حد المراجعة الكاملة / "
                        "Test file count exceeds the complete review limit"
                    )

    ordered_tests = sorted(test_files)
    ordered_conftests = sorted(conftest_files)
    if not ordered_tests:
        # Pytest can collect tests from non-conventional names; explicit scopes are
        # still named so the approval dialog never implies a narrower scope.
        scope = [str(path.relative_to(safety.root)) for path in roots]
    else:
        scope = [path.relative_to(safety.root).as_posix() for path in ordered_tests]

    conftest_preview: list[dict[str, str]] = []
    reviewed_sources: list[dict[str, str]] = []
    total_test_bytes = 0
    for path in ordered_tests:
        try:
            raw_source = read_bounded_bytes(path, _MAX_TEST_FILE_BYTES)
        except (OSError, FileReadError) as exc:
            raise SafetyError(
                "تعذرت مراجعة ملف اختبار كامل بأمان / Could not review a complete test file safely"
            ) from exc
        total_test_bytes += len(raw_source)
        if total_test_bytes > _MAX_TOTAL_TEST_BYTES:
            raise SafetyError("نطاق الاختبارات يتجاوز حد المراجعة / Test scope exceeds review byte limit")
        reviewed_sources.append({
            "path": path.relative_to(safety.root).as_posix(),
            "sha256": hashlib.sha256(raw_source).hexdigest(),
        })
    remaining = _MAX_CONFTEXT_CHARS
    for path in ordered_conftests:
        try:
            raw_source = read_bounded_bytes(path, min(20_000, remaining * 4 + 4))
            source = raw_source.decode("utf-8")
        except (OSError, UnicodeDecodeError, FileReadError) as exc:
            raise SafetyError(
                "تعذرت معاينة conftest بالكامل بأمان / Could not read complete conftest preview safely"
            ) from exc
        if len(source) > remaining:
            raise SafetyError(
                "ملفات conftest أكبر من حد المعاينة؛ لم تُشغّل الاختبارات / "
                "conftest preview exceeds the complete review limit; tests refused"
            )
        digest = hashlib.sha256(raw_source).hexdigest()
        relative_path = path.relative_to(safety.root).as_posix()
        conftest_preview.append({
            "path": relative_path,
            "sha256": digest,
            "source_complete": source,
        })
        reviewed_sources.append({"path": relative_path, "sha256": digest})
        remaining -= len(source)

    # Review configuration that can change pytest collection. This matters for
    # explicit targets too: a root-level conftest/config may still affect them.
    config_paths: set[Path] = set()
    for config_name in _DEFAULT_PYTEST_CONFIGS:
        candidate = safety.root / config_name
        if not candidate.is_file():
            continue
        try:
            config_bytes = read_bounded_bytes(candidate, _MAX_CONFIG_PREVIEW_BYTES)
        except (OSError, FileReadError) as exc:
            raise SafetyError("تعذر قراءة إعداد pytest بأمان / Could not read pytest config safely") from exc
        markers = (
            (b"[tool.pytest",) if config_name == "pyproject.toml"
            else (b"[pytest]", b"[tool:pytest]")
        )
        if any(marker in config_bytes for marker in markers):
            config_paths.add(candidate)

    for option, value in path_values:
        target = safety.resolve_path(value, relative_to=cwd)
        if option == "-c" and target.exists():
            config_paths.add(target)

    config_previews: list[dict[str, str]] = []
    reviewed_by_path = {item["path"]: item["sha256"] for item in reviewed_sources}
    for target in sorted(config_paths):
        try:
            raw_config = read_bounded_bytes(target, _MAX_CONFIG_PREVIEW_BYTES)
            config_text = raw_config.decode("utf-8")
        except (OSError, UnicodeDecodeError, FileReadError) as exc:
            raise SafetyError("تعذر معاينة إعداد pytest / Could not review pytest config") from exc
        if len(config_text) > _MAX_CONFIG_PREVIEW_CHARS:
            raise SafetyError("إعداد pytest كبير جداً للمراجعة / Pytest config is too large to review")
        relative_path = target.relative_to(safety.root).as_posix()
        config_digest = hashlib.sha256(raw_config).hexdigest()
        config_previews.append({
            "path": relative_path,
            "sha256": config_digest,
            "source_complete": config_text,
        })
        if relative_path not in reviewed_by_path:
            reviewed_sources.append({"path": relative_path, "sha256": config_digest})

    return {
        "kind": "pytest",
        "working_directory": cwd.relative_to(safety.root).as_posix(),
        "argv": ["pytest", *arguments],
        "test_file_count": len(ordered_tests),
        "test_files": scope,
        "conftest_files": conftest_preview,
        "pytest_config_files": config_previews,
        "reviewed_sources": reviewed_sources,
        "review_warning": (
            "Pytest imports and executes project code. Review the listed tests and "
            "conftest files; approval is not an OS sandbox."
        ),
    }
