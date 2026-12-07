"""Workspace file tools with path validation and bounded reads."""
from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path
from typing import Any

from oikentic.safety import Safety, SafetyError
from oikentic.tools.ignore import is_ignored, load_ignore_rules
from oikentic.tools.patch import apply_patch

__all__ = ["list_files", "read_file", "write_file", "apply_patch", "SCHEMAS"]


def _schema(
    name: str,
    description: str,
    properties: dict[str, Any],
    required: list[str],
) -> dict[str, Any]:
    """Build a JSON tool schema using the registry's common shape."""
    return {
        "name": name,
        "description": description,
        "parameters": {
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        },
        "returns": {"type": "object"},
    }


def list_files(safety: Safety, path: str = ".", depth: int = 3) -> dict[str, Any]:
    """List workspace files with streaming traversal, ignore rules, and hard item limits."""
    import os

    if len(path) > 1024:
        raise ValueError("مسار طويل جداً / Path is too long")
    raw_path = Path(path)
    if any(part.lower() in {".git", ".oikentic"} for part in raw_path.parts):
        if any(part.lower() == ".ssh" for part in raw_path.parts):
            raise ValueError("الوصول إلى .ssh محظور / Access to .ssh is blocked")
        safety.resolve_path(path, must_exist=True)
        return {"path": str(path), "files": []}
    base = safety.resolve_file_path(path, must_exist=True)
    if not base.is_dir():
        raise ValueError(f"المسار ليس مجلداً / Path is not a directory: {base}")
    if depth < 0 or depth > 20:
        raise ValueError("العمق يجب أن يكون بين 0 و20 / Depth must be between 0 and 20")

    common_ignored = {
        ".git", ".venv", "venv", "__pycache__", "node_modules", ".oikentic",
        ".pytest_cache", ".mypy_cache", ".ruff_cache", ".ssh", ".aws", ".azure",
        ".kube", ".gnupg", ".docker", ".tox", "dist", "build",
    }
    base_relative = base.relative_to(safety.root)
    if any(part in common_ignored for part in base_relative.parts):
        return {"path": str(path), "files": []}

    if (
        (safety.root / ".git").exists()
        and shutil.which("git", path=safety.trusted_path)
        and "git" in safety.allow_commands
    ):
        from oikentic.tools.git_helpers import _git

        # Include tracked files as well as non-ignored untracked files.
        git_listing = _git(
            safety, "ls-files", "--others", "--exclude-standard", "--cached", "-z"
        )
        if (
            git_listing.get("exit_code") == 0
            and not git_listing.get("timed_out", False)
            and not git_listing.get("output_truncated", False)
        ):
            entries: list[str] = []
            truncated = False
            ignore_cache: dict[Path, list[tuple[str, str, bool, bool, bool]]] = {}
            for name in str(git_listing.get("stdout", "")).split("\0"):
                if not name:
                    continue
                candidate = Path(name)
                if candidate.is_absolute() or ".." in candidate.parts:
                    continue
                try:
                    relative = candidate.relative_to(base_relative)
                except ValueError:
                    continue
                if len(relative.parts) - 1 > depth:
                    continue
                if any(part in common_ignored for part in candidate.parts):
                    continue
                try:
                    target = safety.resolve_file_path(candidate, must_exist=True)
                    if not target.is_file():
                        continue
                    rules = load_ignore_rules(
                        safety.root, target.parent, ignore_cache
                    )
                    if is_ignored(safety.root, target, rules, ignore_cache):
                        continue
                except (OSError, ValueError, SafetyError):
                    continue
                entries.append(relative.as_posix())
                if len(entries) >= 2_000:
                    truncated = True
                    break
            return {"path": str(path), "files": entries, "truncated": truncated}

    entries: list[str] = []
    visited_directories = 0
    truncated = False
    ignore_cache: dict[Path, list[tuple[str, str, bool, bool, bool]]] = {}
    pending: list[tuple[Path, int]] = [(base, 0)]
    while pending:
        current, current_depth = pending.pop()
        visited_directories += 1
        if visited_directories > 10_000:
            truncated = True
            break
        local_files: list[Path] = []
        local_directories: list[Path] = []
        try:
            with os.scandir(current) as iterator:
                for index, entry in enumerate(iterator):
                    if index + 1 > 5_000:
                        truncated = True
                        break
                    candidate = Path(entry.path)
                    if entry.is_symlink():
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if current_depth < depth and entry.name not in common_ignored:
                                if entry.name == "gcloud" and current.name == ".config":
                                    continue
                                rules = load_ignore_rules(safety.root, current, ignore_cache)
                                if not is_ignored(safety.root, candidate, rules, ignore_cache):
                                    safety.resolve_file_path(candidate)
                                    local_directories.append(candidate)
                        elif entry.is_file(follow_symlinks=False):
                            rules = load_ignore_rules(safety.root, current, ignore_cache)
                            if is_ignored(safety.root, candidate, rules, ignore_cache):
                                continue
                            safety.resolve_file_path(candidate)
                            local_files.append(candidate)
                    except (OSError, ValueError, SafetyError):
                        continue
        except OSError:
            continue

        for candidate in sorted(local_files):
            entries.append(candidate.relative_to(base).as_posix())
            if len(entries) >= 2_000:
                return {"path": str(path), "files": entries, "truncated": True}
        pending.extend((directory, current_depth + 1)
                       for directory in reversed(sorted(local_directories)))
    return {
        "path": str(path), "files": entries,
        "truncated": truncated or bool(pending),
    }


def read_file(
    safety: Safety,
    path: str,
    start_line: int | None = None,
    end_line: int | None = None,
    max_bytes: int = 1_000_000,
) -> dict[str, Any]:
    """Read a UTF-8 text file with optional one-based inclusive line bounds."""
    if len(path) > 1024:
        raise ValueError("مسار طويل جداً / Path is too long")
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or not 0 <= max_bytes <= 5_000_000:
        raise ValueError("حد القراءة يجب أن يكون بين 0 و5 MB / max_bytes must be between 0 and 5 MB")
    if start_line is not None and start_line < 1:
        raise ValueError("رقم سطر البداية يجب أن يكون 1 على الأقل / start_line must be at least 1")
    if end_line is not None and end_line < 1:
        raise ValueError("رقم سطر النهاية يجب أن يكون 1 على الأقل / end_line must be at least 1")
    if start_line is not None and end_line is not None and end_line < start_line:
        raise ValueError("سطر النهاية يجب ألا يسبق البداية / end_line must not precede start_line")
    target = safety.resolve_file_path(path, must_exist=True)
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(target, flags)
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            raise ValueError("المسار ليس ملفاً عادياً / Path is not a regular file")
        if metadata.st_nlink > 1:
            raise SafetyError(
                "الملفات ذات الروابط الصلبة مرفوضة / Hard-linked files are blocked"
            )
        if metadata.st_size > max_bytes:
            raise ValueError("الملف يتجاوز الحد / File exceeds size limit")
        # Inspect the file signature before reading the remaining content.
        # A NUL byte in the first 1 KiB is treated as a binary-file marker.
        content_bytes = bytearray(
            os.read(descriptor, min(1024, max_bytes + 1))
        )
        if b"\x00" in content_bytes:
            raise ValueError("الملف ثنائي وليس ملفاً نصياً / Binary files cannot be read as text")
        if len(content_bytes) > max_bytes:
            raise ValueError("الملف تجاوز حد القراءة أثناء الفتح / File exceeded the read limit")
        while len(content_bytes) <= max_bytes:
            chunk = os.read(descriptor, min(65_536, max_bytes + 1 - len(content_bytes)))
            if not chunk:
                break
            content_bytes.extend(chunk)
        if len(content_bytes) > max_bytes:
            raise ValueError("الملف تجاوز حد القراءة أثناء الفتح / File exceeded the read limit")
    finally:
        os.close(descriptor)
    content = bytes(content_bytes).decode("utf-8", errors="ignore")
    lines = content.splitlines()
    start = start_line or 1
    end = min(len(lines), end_line if end_line is not None else len(lines))
    selected = lines[start - 1:end] if start <= len(lines) else []
    return {"path": str(path), "content": "\n".join(selected),
            "start_line": start, "end_line": max(start - 1, end)}


def write_file(safety: Safety, path: str, content: str) -> dict[str, Any]:
    """Create or replace a UTF-8 regular file inside the workspace."""
    if len(path) > 1024:
        raise ValueError("مسار طويل جداً / Path is too long")
    if "\x00" in content:
        raise ValueError("المحتوى يحتوي محرف NUL / File content contains a NUL character")
    if len(content.encode("utf-8")) > 5_000_000:
        raise ValueError("حجم المحتوى يتجاوز 5 MB / File content exceeds 5 MB")
    target = safety.resolve_file_path(path)
    if target.exists() and not target.is_file():
        raise ValueError("المسار ليس ملفاً / Target is not a regular file")
    target.parent.mkdir(parents=True, exist_ok=True)
    from uuid import uuid4
    temporary = target.with_name(f".{target.name}.oikentic-tmp-{uuid4().hex}")
    created = False
    try:
        with temporary.open("x", encoding="utf-8", newline="") as handle:
            created = True
            handle.write(content)
            handle.flush()
            import os
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    finally:
        if created:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
    return {"path": str(path), "bytes_written": target.stat().st_size}




SCHEMAS = [
    _schema("list_files", "List workspace files.", {
        "path": {"type": "string", "maxLength": 1024, "default": "."},
        "depth": {"type": "integer", "minimum": 0, "maximum": 20, "default": 3},
    }, []),
    _schema("read_file", "Read a text file.", {
        "path": {"type": "string", "maxLength": 1024},
        "start_line": {"type": ["integer", "null"]},
        "end_line": {"type": ["integer", "null"]},
    }, ["path"]),
    _schema("write_file", "Write a workspace file.", {
        "path": {"type": "string", "maxLength": 1024},
        "content": {"type": "string", "maxLength": 5_000_000},
    }, ["path", "content"]),
    _schema("apply_patch", "Preview or apply a unified diff.", {
        "path": {"type": "string", "maxLength": 1024},
        "unified_diff": {"type": "string", "maxLength": 2_000_000},
        "dry_run": {"type": "boolean", "default": True},
    }, ["path", "unified_diff"]),
]
