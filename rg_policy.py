"""Strict, bounded ripgrep invocation policy."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Sequence

from oikentic.safety import SafetyError

if TYPE_CHECKING:
    from oikentic.safety import Safety

_FLAG_OPTIONS = {
    "--fixed-strings", "-F", "--line-number", "-n", "--no-heading",
    "--no-follow", "--ignore-case", "-i", "--smart-case", "-S",
    "--word-regexp", "-w", "--count", "-c", "--files-with-matches", "-l",
    "--files-without-match", "--only-matching", "-o", "--multiline", "-U",
    "--json", "--no-messages", "--heading", "--invert-match", "-v",
}
_VALUE_OPTIONS = {
    "--color", "--glob", "-g", "--type", "-t", "--type-not", "-T",
    "--encoding", "--context", "-C", "--before-context", "-B",
    "--after-context", "-A", "--max-count", "-m", "--max-columns",
    "--sort", "--threads",
}
_INLINE_OPTIONS = {
    "--color", "--glob", "--type", "--type-not", "--encoding", "--context",
    "--before-context", "--after-context", "--max-count", "--max-columns",
    "--sort", "--threads",
}
_EXCLUSIONS = (
    "!**/.ssh/**", "!**/.git/**", "!**/.venv/**", "!**/venv/**",
    "!**/node_modules/**", "!**/__pycache__/**", "!**/.oikentic/**",
    "!**/.env", "!**/.env.*", "!**/*.pem", "!**/*.key", "!**/*.p12", "!**/*.pfx",
    "!**/credentials", "!**/credentials.json", "!**/credentials.yaml", "!**/credentials.yml",
    "!**/secrets.json", "!**/secrets.yaml", "!**/secrets.yml", "!**/id_*",
    "!**/.npmrc", "!**/.pypirc", "!**/.netrc", "!**/.git-credentials", "!**/.envrc",
    "!**/.aws/**", "!**/.azure/**", "!**/.kube/**", "!**/.gnupg/**",
    "!**/.docker/config.json", "!**/.config/gcloud/**",
)


def _layout(argv: Sequence[str]) -> tuple[int, int]:
    """Return (option_end, pattern_index) for the restricted rg grammar."""
    cursor = 1
    while cursor < len(argv):
        option = argv[cursor]
        if option == "--":
            return cursor, cursor + 1
        if option in _FLAG_OPTIONS:
            cursor += 1
            continue
        if option in _VALUE_OPTIONS:
            if cursor + 1 >= len(argv):
                raise SafetyError("قيمة خيار rg مفقودة / Missing ripgrep option value")
            cursor += 2
            continue
        if option.startswith("--") and "=" in option:
            name, value = option.split("=", 1)
            if name in _INLINE_OPTIONS and value:
                cursor += 1
                continue
        if option.startswith("-"):
            raise SafetyError(
                f"خيار rg غير مسموح / Ripgrep option is not allowlisted: {option}"
            )
        return cursor, cursor
    raise SafetyError("استعلام rg مفقود / Missing ripgrep search pattern")


def validate_rg_argv(safety: "Safety", argv: Sequence[str], cwd: Path) -> None:
    """Allow only harmless rg options, validate numeric limits and workspace paths."""
    _option_end, pattern_index = _layout(argv)
    if pattern_index >= len(argv):
        raise SafetyError("استعلام rg مفقود / Missing ripgrep search pattern")
    cursor = 1
    while cursor < _option_end:
        option = argv[cursor]
        value: str | None = None
        if option in _VALUE_OPTIONS:
            value = argv[cursor + 1]
            cursor += 2
        elif option.startswith("--") and "=" in option:
            value = option.split("=", 1)[1]
            cursor += 1
        else:
            cursor += 1
        if option in {"--threads", "--threads="} or option.startswith("--threads="):
            try:
                if value is None or not 1 <= int(value) <= 8:
                    raise ValueError
            except ValueError as exc:
                raise SafetyError("عدد خيوط rg يجب أن يكون بين 1 و8 / rg threads must be 1..8") from exc
        if option in {"--context", "-C", "--before-context", "-B", "--after-context", "-A",
                      "--max-count", "-m", "--max-columns"} or option.split("=", 1)[0] in {
                          "--context", "--before-context", "--after-context", "--max-count", "--max-columns"
                      }:
            try:
                if value is None or int(value) < 0:
                    raise ValueError
            except ValueError as exc:
                raise SafetyError("قيمة رقمية غير صالحة لخيار rg / Invalid numeric rg option") from exc
        if option in {"--color"} or option.startswith("--color="):
            if value not in {"never", "ansi", "always", "auto"}:
                raise SafetyError("قيمة color غير صالحة / Invalid rg color mode")
        if option in {"--sort"} or option.startswith("--sort="):
            if value not in {"path", "modified", "none"}:
                raise SafetyError("قيمة sort غير صالحة / Invalid rg sort mode")
    for path_argument in argv[pattern_index + 1:]:
        safety.resolve_file_path(path_argument, must_exist=True, relative_to=cwd)


def harden_rg_argv(argv: Sequence[str]) -> list[str]:
    """Add non-overridable secret exclusions and per-file size limit after user options."""
    result = list(argv)
    if not result or Path(result[0]).name.lower() not in {"rg", "rg.exe"}:
        return result
    _option_end, pattern_index = _layout(result)
    injected: list[str] = ["--max-filesize", "2M"]
    injected.extend(arg for glob in _EXCLUSIONS for arg in ("--glob", glob))
    if pattern_index > 0 and result[pattern_index - 1] == "--":
        insert_at = pattern_index - 1
    else:
        insert_at = pattern_index
    result[insert_at:insert_at] = injected
    return result
