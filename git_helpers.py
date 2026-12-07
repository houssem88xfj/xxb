"""Internal hardened Git command helpers shared by public tools and shell policy."""
from __future__ import annotations

import hashlib
import os
import stat
import subprocess
from pathlib import Path
from typing import Any

from oikentic.errors import SafetyError
from oikentic.safety import Safety
from oikentic.tools.shell import run_prechecked_argv


def _git_environment(safety: Safety) -> dict[str, str]:
    """Return a constrained environment without inherited Git redirections."""
    env = safety.command_environment()
    for key in list(env):
        if key.startswith("GIT_"):
            env.pop(key, None)
    env.update({
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_NO_LAZY_FETCH": "1",
        "GIT_PAGER": "cat",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
    })
    return env


def _verify_repo_root(safety: Safety) -> dict[str, Any] | None:
    """Refuse Git operations when Git would act on a parent repository outside workspace."""
    try:
        result = subprocess.run(
            [safety.resolve_executable("git"), "-c", "core.fsmonitor=false",
             "rev-parse", "--show-toplevel"],
            cwd=safety.root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=safety.command_timeout,
            check=False,
            shell=False,
            env=_git_environment(safety),
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return {"stdout": "", "stderr": str(exc), "exit_code": 128}
    if result.returncode == 0:
        try:
            repository_root = Path(result.stdout.strip()).resolve()
            git_dir_result = subprocess.run(
                [safety.resolve_executable("git"), "rev-parse", "--absolute-git-dir"],
                cwd=safety.root, capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=safety.command_timeout, check=False,
                shell=False, env=_git_environment(safety),
            )
            if git_dir_result.returncode != 0:
                return {"stdout": "", "stderr": git_dir_result.stderr, "exit_code": 128}
            git_dir = Path(git_dir_result.stdout.strip()).resolve()
        except (OSError, RuntimeError) as exc:
            return {"stdout": "", "stderr": str(exc), "exit_code": 128}
        if repository_root != safety.root or not git_dir.is_relative_to(safety.root):
            return {
                "stdout": "",
                "stderr": (
                    "رفض Git: جذر أو بيانات المستودع خارج مساحة العمل / "
                    "Git root or metadata directory is outside workspace"
                ),
                "exit_code": 128,
            }
    return None



def _harden_git_read_argv(arguments: list[str]) -> list[str]:
    """Disable diff helpers and exclude .ssh paths from content-producing reads."""
    if len(arguments) < 2 or arguments[1] not in {"diff", "log", "show"}:
        return arguments
    safe = list(arguments)
    subcommand = safe[1]
    if subcommand == "diff":
        insertion = 2
        safe[insertion:insertion] = ["--no-ext-diff", "--no-textconv"]
    else:
        safe[2:2] = ["--no-ext-diff", "--no-textconv"]
    if "--" in safe[2:]:
        separator = safe.index("--", 2)
        prefix, paths = safe[:separator], safe[separator + 1:]
    else:
        prefix, paths = safe, ["."]
    exclusions = [
        ":(exclude,icase,glob)**/.ssh",
        ":(exclude,icase,glob)**/.ssh/**",
        ":(exclude,icase,glob).env",
        ":(exclude,icase,glob)**/.env",
        ":(exclude,icase,glob).env.*",
        ":(exclude,icase,glob)**/.env.*",
        ":(exclude,icase,glob)**/*.pem",
        ":(exclude,icase,glob)**/*.key",
        ":(exclude,icase,glob)**/credentials",
        ":(exclude,icase,glob)**/credentials.json",
        ":(exclude,icase,glob)**/credentials.yaml",
        ":(exclude,icase,glob)**/credentials.yml",
        ":(exclude,icase,glob)**/secrets.json",
        ":(exclude,icase,glob)**/secrets.yaml",
        ":(exclude,icase,glob)**/secrets.yml",
        ":(exclude,icase,glob)**/.npmrc",
        ":(exclude,icase,glob)**/.pypirc",
        ":(exclude,icase,glob)**/.netrc",
        ":(exclude,icase,glob)**/.git-credentials",
        ":(exclude,icase,glob)**/.envrc",
        ":(exclude,icase,glob)**/.aws/**",
        ":(exclude,icase,glob)**/.azure/**",
        ":(exclude,icase,glob)**/.kube/**",
        ":(exclude,icase,glob)**/.gnupg/**",
        ":(exclude,icase,glob)**/.docker/config.json",
        ":(exclude,icase,glob)**/.config/gcloud/**",
    ]
    return [*prefix, "--", *paths, *exclusions]


def _is_sensitive_git_path(path: str) -> bool:
    """Identify secret-bearing paths that must not be diffed or committed by the agent."""
    parts = [part.lower() for part in path.replace("\\", "/").split("/")]
    name = parts[-1] if parts else ""
    return (
        any(part in {".ssh", ".aws", ".azure", ".kube", ".gnupg"} for part in parts)
        or (".docker" in parts and name == "config.json")
        or any(parts[index:index + 2] == [".config", "gcloud"] for index in range(max(0, len(parts) - 1)))
        or name == ".env"
        or (name.startswith(".env.") and name != ".env.example")
        or name.endswith((".pem", ".key", ".p12", ".pfx", ".keystore"))
        or name in {
            "credentials", "credentials.json", "credentials.yaml", "credentials.yml",
            "secrets.json", "secrets.yaml", "secrets.yml", "id_rsa", "id_ed25519",
            ".npmrc", ".pypirc", ".netrc", ".git-credentials", ".envrc",
        }
    )


def _contains_sensitive_path(output: str) -> bool:
    """Detect a sensitive path in Git's NUL-separated name output."""
    return any(_is_sensitive_git_path(path) for path in output.split("\0") if path)

def _git(
    safety: Safety, *args: str, approved_mutation: bool = False, include_ssh_names: bool = False
) -> dict[str, Any]:
    """Run a fixed Git subcommand with shell disabled and external diff helpers off."""
    if not args:
        raise ValueError("أمر Git الفرعي مطلوب / Git subcommand is required")
    if approved_mutation:
        if args[0] != "commit":
            raise ValueError(
                "لا يسمح إلا بعمليات Git المعتمدة / "
                "Only the approved commit operation may bypass the read-only gate"
            )
    else:
        safety.check_command(["git", args[0]])
    repo_error = _verify_repo_root(safety)
    if repo_error is not None:
        return repo_error
    hardened_args = list(args)
    if not approved_mutation:
        if include_ssh_names:
            if hardened_args[0] == "diff":
                hardened_args[1:1] = ["--no-ext-diff", "--no-textconv"]
        else:
            hardened_args = _harden_git_read_argv(["git", *hardened_args])[1:]
    command = [
        safety.resolve_executable("git"), "-c", "core.fsmonitor=false", "--no-pager",
    ]
    if approved_mutation:
        # A commit must not execute repository-controlled hooks or signing helpers.
        command.extend(["-c", f"core.hooksPath={os.devnull}", "-c", "commit.gpgsign=false"])
    command.extend(hardened_args)
    return run_prechecked_argv(
        safety, command, safety.root, env=_git_environment(safety)
    )




def _index_digest(safety: Safety) -> str:
    """Hash the complete Git index so approval cannot be reused after index changes."""
    result = subprocess.run(
        [safety.resolve_executable("git"), "rev-parse", "--git-path", "index"],
        cwd=safety.root, capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=safety.command_timeout, check=False, shell=False, env=_git_environment(safety),
    )
    if result.returncode != 0:
        raise RuntimeError("تعذر تحديد ملف Git index / Could not locate Git index")
    index_path = Path(result.stdout.strip())
    if not index_path.is_absolute():
        index_path = safety.root / index_path
    if index_path.is_symlink():
        raise SafetyError("Git index لا يمكن أن يكون رابطاً رمزياً / Git index cannot be a symlink")
    index_path = safety.resolve_path(index_path, must_exist=True)
    digest = hashlib.sha256()
    with index_path.open("rb") as index_file:
        while chunk := index_file.read(65_536):
            digest.update(chunk)
    return digest.hexdigest()




def _contains_workspace_hardlink(safety: Safety, output: str) -> str | None:
    """Return the first changed path that aliases another filesystem location."""
    for relative_name in (name for name in output.split("\0") if name):
        try:
            target = safety.resolve_path(relative_name, must_exist=False)
            metadata = target.lstat()
        except FileNotFoundError:
            # Deleted files have no working-tree inode to inspect.
            continue
        except (OSError, SafetyError):
            # An unresolvable changed path must not be approved by accident.
            return relative_name
        if stat.S_ISREG(metadata.st_mode) and metadata.st_nlink > 1:
            return relative_name
    return None
