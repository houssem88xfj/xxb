"""Command parsing and allowlist policy, isolated from workspace path policy."""
from __future__ import annotations

import os
import re
import shlex
from pathlib import Path
from typing import TYPE_CHECKING, Sequence, cast

from oikentic.execution_review import review_pytest_scope
from oikentic.interpreter_policy import (
    check_interpreter_command, check_pytest_paths, validate_pytest_plugin_options,
)
from oikentic.rg_policy import harden_rg_argv, validate_rg_argv
from oikentic.safety import SafetyError

if TYPE_CHECKING:
    from oikentic.safety import Safety

GIT_READ_COMMANDS = frozenset({"status", "diff", "log", "ls-files"})
SHELL_OPERATORS = (";", "&&", "||", "|", ">", "<", "`", "$(")

_BLOCKED_TEXT_PATTERNS = (
    re.compile(
        r"(?i)(?<![\w])rm\s+(?:-[a-z]*r[a-z]*f[a-z]*|-[a-z]*f[a-z]*r[a-z]*|"
        r"--recursive\s+--force|--force\s+--recursive|-r\s+-f|-f\s+-r)(?:\s|$)"
    ),
    re.compile(r"(?i)(?<![\w])sudo(?![\w])"),
    re.compile(r"(?i)(?<![\w])chmod\s+(?:[^\s]*\s+)*(?:0?777|a\+rwx)(?:\s|$)"),
    re.compile(r"(?i)(?<![\w])(?:curl|wget)\b.*\|\s*(?:bash|sh)\b"),
    re.compile(r"(?i)(?<![\w])/(?:etc)(?:/|\s|$)"),
    re.compile(r"(?i)(?:~|\$HOME|\$\{HOME\})[\\/]+\.ssh(?:[\\/]|$)"),
    re.compile(r"(?i)(?:^|[\\/\s])\.ssh(?:[\\/]|$)"),
)


def _parse_command(command: str | Sequence[str]) -> list[str]:
    """Parse a command into argv while retaining Windows path separators."""
    if isinstance(command, str):
        try:
            if os.name == "nt":
                parsed = shlex.split(command, posix=False)
                argv = [
                    part[1:-1]
                    if len(part) >= 2 and part[0] == part[-1] and part[0] in {"'", '"'}
                    else part
                    for part in parsed
                ]
            else:
                argv = shlex.split(command, posix=True)
        except ValueError as exc:
            raise SafetyError("صيغة أمر غير صالحة / Invalid command syntax") from exc
    else:
        argv = [str(part) for part in command]
    if not argv or not argv[0].strip():
        raise SafetyError("أمر فارغ / Empty command")
    if any("\x00" in argument for argument in argv):
        raise SafetyError("أمر غير صالح / Invalid command")
    return argv



def check_command(
    safety: "Safety",
    command: str | Sequence[str],
    cwd: Path,
    *,
    allow_git_commit: bool = False,
) -> list[str]:
    """Validate one argv command and all relative paths against its cwd."""
    argv = _parse_command(command)
    executable_token = argv[0]
    executable_path = Path(executable_token)
    if executable_path.is_absolute() or "/" in executable_token or "\\" in executable_token:
        raise SafetyError(
            "يجب استخدام اسم أمر مسموح دون مسار تنفيذي / "
            "Use an approved command name, not an executable path"
        )
    executable = executable_path.name.lower()
    for suffix in (".exe", ".cmd", ".bat"):
        if executable.endswith(suffix):
            executable = executable[:-len(suffix)]
            break
    if re.fullmatch(r"python(?:3(?:\.\d+)?)?", executable):
        executable = "python"
    elif executable == "nodejs":
        executable = "node"
    elif executable == "pip3":
        executable = "pip"
    elif executable == "py.test":
        executable = "pytest"
    raw = " ".join(argv)

    if executable == "rm":
        flags = argv[1:]
        recursive = any(
            flag == "--recursive"
            or (flag.startswith("-") and not flag.startswith("--") and "r" in flag[1:].lower())
            for flag in flags
        )
        force = any(
            flag == "--force"
            or (flag.startswith("-") and not flag.startswith("--") and "f" in flag[1:].lower())
            for flag in flags
        )
        if recursive and force:
            raise SafetyError("أمر rm -rf محظور نهائياً / rm -rf is permanently blocked")
    if executable == "sudo":
        raise SafetyError("أمر محظور نهائياً / Command is permanently blocked")
    if executable == "chmod" and any(
        argument in {"777", "0777", "a+rwx", "u=rwx,g=rwx,o=rwx"}
        for argument in argv[1:]
    ):
        raise SafetyError("chmod 777 محظور نهائياً / chmod 777 is permanently blocked")

    if executable == "git":
        subcommand = argv[1].lower() if len(argv) > 1 else ""
        if subcommand == "commit" and not allow_git_commit:
            raise SafetyError(
                "استخدم أداة git_commit لعرض التغييرات قبل التأكيد / "
                "Use the git_commit tool so the staged diff is previewed before confirmation"
            )
        if allow_git_commit and (
            subcommand != "commit"
            or len(argv) != 4
            or argv[2] not in {"-m", "--message"}
            or not argv[3].strip()
        ):
            raise SafetyError("صيغة commit غير معتمدة / Unsupported approved commit command")
        blocked_git_options = {
            "-C", "-c", "--git-dir", "--work-tree", "--config-env", "--exec-path",
            "--ext-diff", "--textconv", "--output", "--pathspec-from-file", "--no-index",
        }
        if any(
            argument in blocked_git_options
            or argument.startswith((
                "--git-dir=", "--work-tree=", "--config-env=", "--output=",
                "--pathspec-from-file=",
            ))
            for argument in argv[1:]
        ):
            raise SafetyError("خيار Git غير آمن / Unsafe Git option is blocked")
        if len(argv) > 2:
            path_options = {
                "-S", "-G", "-O", "--order-file", "--src-prefix", "--dst-prefix",
                "--line-prefix", "--word-diff-regex", "--format", "--pretty",
                "--since", "--after", "--until", "--before", "--max-count",
                "-n", "--skip", "--author", "--committer", "--grep",
                "--inter-hunk-context", "--unified", "-U",
                "-m", "--message",
            }
            skip_value = False
            for argument in argv[2:]:
                if argument == "--":
                    skip_value = False
                    continue
                if skip_value:
                    skip_value = False
                    continue
                if argument in path_options:
                    skip_value = True
                    continue
                if not argument.startswith("-"):
                    safety.resolve_path(argument, relative_to=cwd)

    if executable == "ls":
        forbidden_ls_flags = {
            "--all", "--almost-all", "--recursive", "--dereference",
            "--dereference-command-line", "--dereference-command-line-symlink-to-dir",
        }
        for argument in argv[1:]:
            if argument in forbidden_ls_flags or (
                argument.startswith("-") and not argument.startswith("--")
                and any(flag in argument[1:] for flag in "aARL")
            ):
                raise SafetyError(
                    "خيارات ls التي تكشف الملفات المخفية أو تتبع الروابط ممنوعة / "
                    "ls hidden-file and symlink traversal flags are blocked"
                )

    if executable in {"ls", "cat"}:
        positionals: list[str] = []
        after_separator = False
        for argument in argv[1:]:
            if argument == "--" and not after_separator:
                after_separator = True
                continue
            if after_separator or not argument.startswith("-"):
                positionals.append(argument)
        if executable == "cat" and (not positionals or "-" in positionals):
            raise SafetyError("cat stdin غير مسموح / Reading stdin is not allowed")
        for path_argument in positionals:
            if executable == "cat":
                safety.resolve_file_path(path_argument, must_exist=True, relative_to=cwd)
            else:
                safety.resolve_file_path(path_argument, relative_to=cwd)

    if executable == "pytest":
        validate_pytest_plugin_options(argv[1:])
        check_pytest_paths(safety, argv[1:], cwd)
        review = review_pytest_scope(safety, cwd, argv[1:])
        if not safety.approve("project_code_execution", review):
            raise SafetyError(
                "تشغيل اختبارات المشروع يحتاج موافقة / "
                "Running project tests requires explicit approval"
            )
        safety.record_execution_review(cast(list[dict[str, str]], review["reviewed_sources"]))
    if executable == "rg":
        validate_rg_argv(safety, argv, cwd)
    else:
        if any(pattern.search(raw) for pattern in _BLOCKED_TEXT_PATTERNS):
            raise SafetyError("أمر محظور نهائياً / Command is permanently blocked")
        if _has_shell_operators(argv):
            raise SafetyError("تركيب shell غير مسموح / Shell operators are not allowed")

    if executable == "git":
        subcommand = argv[1].lower() if len(argv) > 1 else ""
        allowed = "git" in safety.allow_commands and (
            subcommand in GIT_READ_COMMANDS or (allow_git_commit and subcommand == "commit")
        )
    else:
        allowed = executable in safety.allow_commands

    check_interpreter_command(safety, executable, argv, cwd)

    if not allowed and not safety.approve("unknown_command", {"argv": argv}):
        raise SafetyError("الأمر يحتاج موافقة / Command requires approval")
    return argv


def _has_shell_operators(argv: Sequence[str]) -> bool:
    """Detect shell operators in parsed argv, excluding literal interpreter/message data."""
    tokens = list(argv)
    executable = Path(tokens[0]).name.lower() if tokens else ""
    for suffix in (".exe", ".cmd", ".bat"):
        if executable.endswith(suffix):
            executable = executable[:-len(suffix)]
            break

    # shlex.split() correctly preserves a quoted ``-c`` payload as one argv item.
    # It is Python source, not shell syntax, so semicolons inside it are data.
    if re.fullmatch(r"python(?:3(?:\.\d+)?)?", executable):
        if len(tokens) >= 3 and tokens[1] == "-c":
            tokens = tokens[:2] + tokens[3:]

    # A Git commit message is also data, not part of a shell command line.
    if executable == "git" and len(tokens) >= 4 and tokens[1].lower() == "commit":
        if tokens[2] in {"-m", "--message"}:
            tokens = tokens[:3]

    return any(
        operator in token
        for token in tokens
        for operator in SHELL_OPERATORS
    )
