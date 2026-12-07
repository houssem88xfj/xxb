#!/usr/bin/env python3
"""Reject unsafe, incomplete, or dirty files in release archives before publishing."""
from __future__ import annotations

import argparse
import re
from pathlib import Path, PurePosixPath
import stat
import tarfile
from zipfile import BadZipFile, ZipFile, is_zipfile

_FORBIDDEN_PARTS = {
    "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    ".coverage", "build", "dist", ".oikentic", ".git", ".venv", "venv",
}
_MAX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
_REQUIRED_SOURCE_SUFFIXES = {
    "/pyproject.toml", "/README.md", "/LICENSE",
    "/src/oikentic/prompts/system.md",
    "/src/oikentic/prompts/planner.md", "/src/oikentic/prompts/plan.md",
}
_REQUIRED_WHEEL_FILES = {
    "oikentic/__init__.py",
    "oikentic/prompts/system.md",
    "oikentic/prompts/planner.md",
    "oikentic/prompts/plan.md",
}


def _normalized_member_name(name: str) -> tuple[str | None, str | None]:
    """Return a safe POSIX member name or a precise validation error."""
    if not name or "\x00" in name:
        return None, "empty or NUL-containing archive member name"
    normalized = name.replace("\\", "/")
    path = PurePosixPath(normalized)
    if (
        path.is_absolute()
        or normalized.startswith("/")
        or re.match(r"^[A-Za-z]:", normalized) is not None
    ):
        return None, f"absolute archive path is forbidden: {name}"
    if any(part == ".." for part in path.parts):
        return None, f"path traversal is forbidden: {name}"
    # Ignore harmless current-directory components without stripping valid dots
    # from legitimate names such as .env.example or .github.
    safe_parts = [part for part in path.parts if part not in {"", "."}]
    if not safe_parts:
        return None, f"invalid archive member name: {name}"
    return "/".join(safe_parts), None


def _validate_names(names: list[str]) -> list[str]:
    errors: list[str] = []
    normalized_names: list[str] = []
    seen: set[str] = set()
    for raw_name in names:
        name, error = _normalized_member_name(raw_name)
        if error:
            errors.append(error)
            continue
        assert name is not None
        if name in seen:
            errors.append(f"duplicate archive member: {name}")
        seen.add(name)
        normalized_names.append(name)
        path = PurePosixPath(name)
        if any(part in _FORBIDDEN_PARTS for part in path.parts):
            errors.append(f"forbidden build/cache path: {name}")
        if path.suffix.lower() in {".pyc", ".pyo"}:
            errors.append(f"bytecode must not be packaged: {name}")
        if path.name == ".env" or (
            path.name.startswith(".env.")
            and path.name not in {".env.example", ".env.sample"}
        ):
            errors.append(f"environment secrets file must not be packaged: {name}")
        if path.suffix.lower() in {".pem", ".p12", ".pfx", ".key", ".keystore"}:
            errors.append(f"private credential/key file must not be packaged: {name}")
        if path.name.lower() in {"id_rsa", "id_ed25519", "id_ecdsa", "id_dsa"}:
            errors.append(f"private SSH key must not be packaged: {name}")
    return errors


def _verify_zip(archive: Path) -> list[str]:
    errors: list[str] = []
    with ZipFile(archive) as package:
        members = package.infolist()
        names = [item.filename for item in members]
        errors.extend(_validate_names(names))
        total_size = sum(item.file_size for item in members)
        if total_size > _MAX_UNCOMPRESSED_BYTES:
            errors.append("archive exceeds the 100 MiB uncompressed size limit")
        for item in members:
            mode = item.external_attr >> 16
            if stat.S_ISLNK(mode):
                errors.append(f"symbolic links are not permitted in release archives: {item.filename}")
            if item.flag_bits & 0x1:
                errors.append(f"encrypted archive members are not permitted: {item.filename}")

        file_names = {
            safe for raw in names
            if (safe := _normalized_member_name(raw)[0]) is not None
            and not raw.endswith("/")
        }
        if archive.suffix == ".whl":
            missing = _REQUIRED_WHEEL_FILES - file_names
        else:
            missing = {
                suffix for suffix in _REQUIRED_SOURCE_SUFFIXES
                if not any(name.endswith(suffix) for name in file_names)
            }
        if missing:
            errors.append(f"missing required release files: {sorted(missing)}")
    return errors


def _verify_tar(archive: Path) -> list[str]:
    errors: list[str] = []
    with tarfile.open(archive, "r:gz") as package:
        members = package.getmembers()
        errors.extend(_validate_names([item.name for item in members]))
        total_size = sum(item.size for item in members if item.isfile())
        if total_size > _MAX_UNCOMPRESSED_BYTES:
            errors.append("archive exceeds the 100 MiB uncompressed size limit")
        for item in members:
            if not (item.isfile() or item.isdir()):
                errors.append(f"links and special files are not permitted: {item.name}")
        names = {item.name for item in members if item.isfile()}
        missing = {
            suffix for suffix in _REQUIRED_SOURCE_SUFFIXES
            if not any(name.endswith(suffix) for name in names)
        }
        if missing:
            errors.append(f"missing required release files: {sorted(missing)}")
    return errors


def verify_archive(archive: Path) -> list[str]:
    """Validate source ZIPs, Python wheels, and gzip-compressed source distributions."""
    if not archive.is_file():
        return [f"archive not found: {archive}"]
    try:
        if is_zipfile(archive):
            return _verify_zip(archive)
        if archive.name.endswith((".tar.gz", ".tgz")):
            return _verify_tar(archive)
    except (OSError, BadZipFile, tarfile.TarError, ValueError) as exc:
        return [f"invalid release archive: {exc}"]
    return [f"unsupported release archive type: {archive.name}"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", nargs="+", type=Path)
    args = parser.parse_args()
    failed = False
    for archive in args.archives:
        errors = verify_archive(archive)
        if errors:
            failed = True
            print(f"FAIL {archive}")
            for error in errors:
                print(f"  - {error}")
        else:
            print(f"PASS {archive}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
