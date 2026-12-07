"""Text search tool using ripgrep when permitted, otherwise a Python fallback."""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from oikentic.file_io import FileReadError, FileTooLargeError, read_bounded_bytes
from oikentic.safety import Safety
from oikentic.tools.files import list_files
from oikentic.tools.shell import run_prechecked_argv

MAX_SEARCH_OUTPUT_CHARS = 200_000
MAX_SEARCH_FILE_BYTES = 1_000_000
MAX_TOTAL_SCAN_BYTES = 100_000_000
EXCLUDED_GLOBS = [
    "!**/.ssh/**", "!**/.git/**", "!**/.venv/**", "!**/venv/**",
    "!**/node_modules/**", "!**/__pycache__/**", "!**/.oikentic/**",
    "!**/.env", "!**/.env.*", "!**/*.pem", "!**/*.key",
    "!**/credentials", "!**/credentials.json", "!**/credentials.yaml", "!**/credentials.yml",
    "!**/secrets.json", "!**/secrets.yaml", "!**/secrets.yml", "!**/id_*",
    "!**/.npmrc", "!**/.pypirc", "!**/.netrc", "!**/.git-credentials", "!**/.envrc",
    "!**/.aws/**", "!**/.azure/**", "!**/.kube/**", "!**/.gnupg/**",
    "!**/.docker/config.json", "!**/.config/gcloud/**",
]


def search_code(safety: Safety, query: str, glob: str | None = None) -> dict[str, Any]:
    """Search workspace text without following symlinks or escaping the root."""
    if not query or len(query) > 1000:
        raise ValueError("عبارة البحث فارغة أو طويلة جداً / Search query is empty or too long")
    if glob is not None and len(glob) > 500:
        raise ValueError("قيمة glob طويلة جداً / Glob pattern is too long")
    if shutil.which("rg", path=safety.trusted_path) and "rg" in safety.allow_commands:
        argv = ["rg", "--fixed-strings", "--line-number", "--no-heading", "--color", "never", "--no-follow"]
        if glob:
            argv.extend(["--glob", glob])
        # Put exclusions after the user glob so it cannot opt .ssh back in.
        for excluded in EXCLUDED_GLOBS:
            argv.extend(["--glob", excluded])
        argv.extend(["--", query, "."])
        checked = safety.check_command(argv, cwd=safety.root)
        executed = safety.prepare_command(checked)
        result = run_prechecked_argv(safety, executed, safety.root)
        stdout = str(result.get("stdout", ""))
        stderr = str(result.get("stderr", ""))
        return {
            "matches": stdout.splitlines(),
            "stderr": stderr,
            "exit_code": result.get("exit_code"),
            "timed_out": bool(result.get("timed_out", False)),
            "output_truncated": bool(result.get("output_truncated", False)),
            "backend": "ripgrep",
        }

    matches: list[str] = []
    output_size = 0
    listing = list_files(safety, ".", depth=20)
    truncated = bool(listing.get("truncated", False))
    scanned_bytes = 0
    for relative in listing["files"]:
        if scanned_bytes >= MAX_TOTAL_SCAN_BYTES:
            truncated = True
            break
        candidate = Path(str(relative))
        if glob and not candidate.match(glob):
            continue
        target = safety.resolve_file_path(candidate, must_exist=True)
        try:
            if target.stat().st_size > MAX_SEARCH_FILE_BYTES:
                continue
            remaining_bytes = MAX_TOTAL_SCAN_BYTES - scanned_bytes
            raw_content = read_bounded_bytes(
                target, min(MAX_SEARCH_FILE_BYTES, remaining_bytes)
            )
            scanned_bytes += len(raw_content)
            if b"\x00" in raw_content:
                continue
            content = raw_content.decode("utf-8")
            for number, line in enumerate(content.splitlines(), 1):
                if query.casefold() in line.casefold():
                    match = f"{candidate.as_posix()}:{number}:{line}"
                    if output_size + len(match) + 1 > MAX_SEARCH_OUTPUT_CHARS:
                        truncated = True
                        break
                    matches.append(match)
                    output_size += len(match) + 1
        except FileTooLargeError:
            continue
        except (UnicodeDecodeError, OSError, FileReadError):
            continue
        if truncated:
            break
    return {
        "matches": matches, "stderr": "", "exit_code": 0,
        "timed_out": False, "output_truncated": truncated, "backend": "python",
        "scanned_bytes": scanned_bytes,
    }


SCHEMAS = [{
    "name": "search_code",
    "description": "Search repository text.",
    "parameters": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "minLength": 1, "maxLength": 1000},
            "glob": {"type": ["string", "null"], "maxLength": 500},
        },
        "required": ["query"],
        "additionalProperties": False,
    },
    "returns": {"type": "object"},
}]
