"""Restricted subprocess execution with bounded streaming output."""
from __future__ import annotations

import os
import signal
import subprocess
import threading
from pathlib import Path
from typing import Any, BinaryIO

from oikentic.safety import Safety, SafetyError

MAX_OUTPUT_BYTES = 200_000
_READ_CHUNK_BYTES = 8_192


def _read_bounded(stream: BinaryIO, output: bytearray, truncated: list[bool]) -> None:
    """Drain a child pipe while retaining at most MAX_OUTPUT_BYTES in memory."""
    while True:
        chunk = stream.read(_READ_CHUNK_BYTES)
        if not chunk:
            return
        remaining = MAX_OUTPUT_BYTES - len(output)
        if remaining > 0:
            output.extend(chunk[:remaining])
        if len(chunk) > remaining:
            truncated[0] = True


def _stop_process_tree(process: subprocess.Popen[bytes], *, include_exited_parent: bool = False) -> None:
    """Terminate the process group created for a timed-out or detached child."""
    if process.poll() is not None and not include_exited_parent:
        return
    try:
        if os.name == "nt":
            process.kill()
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            process.kill()
        except (ProcessLookupError, OSError):
            pass


def run_prechecked_argv(
    safety: Safety,
    argv: list[str],
    cwd: Path,
    timeout: int | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Execute already policy-checked argv with bounded output and timeout."""
    requested_timeout = safety.command_timeout if timeout is None else timeout
    if requested_timeout < 1:
        raise ValueError("المهلة يجب أن تكون ثانية على الأقل / Timeout must be at least one second")
    limit = min(requested_timeout, safety.command_timeout)
    popen_kwargs: dict[str, Any] = {
        "cwd": cwd,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "shell": False,
        "env": env or safety.command_environment(),
        "bufsize": 0,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        popen_kwargs["start_new_session"] = True

    try:
        process = subprocess.Popen(argv, **popen_kwargs)
    except FileNotFoundError as exc:
        return {
            "stdout": "",
            "stderr": f"الأمر التنفيذي غير موجود / Executable was not found: {exc.filename}",
            "exit_code": 127,
            "timed_out": False,
            "output_truncated": False,
        }
    except OSError as exc:
        return {
            "stdout": "",
            "stderr": f"تعذر تشغيل الأمر / Could not start command: {exc}",
            "exit_code": 126,
            "timed_out": False,
            "output_truncated": False,
        }

    stdout_bytes = bytearray()
    stderr_bytes = bytearray()
    stdout_truncated = [False]
    stderr_truncated = [False]
    assert process.stdout is not None
    assert process.stderr is not None
    stdout_reader = threading.Thread(
        target=_read_bounded, args=(process.stdout, stdout_bytes, stdout_truncated), daemon=True
    )
    stderr_reader = threading.Thread(
        target=_read_bounded, args=(process.stderr, stderr_bytes, stderr_truncated), daemon=True
    )
    stdout_reader.start()
    stderr_reader.start()

    timed_out = False
    try:
        process.wait(timeout=limit)
    except subprocess.TimeoutExpired:
        timed_out = True
        _stop_process_tree(process)
        process.wait()
    finally:
        # A short-lived parent may leave descendants holding inherited pipe handles.
        stdout_reader.join(timeout=0.25)
        stderr_reader.join(timeout=0.25)
        if stdout_reader.is_alive() or stderr_reader.is_alive():
            _stop_process_tree(process, include_exited_parent=True)
        process.stdout.close()
        process.stderr.close()
        stdout_reader.join(timeout=1.0)
        stderr_reader.join(timeout=1.0)

    return {
        "stdout": stdout_bytes.decode("utf-8", errors="replace"),
        "stderr": stderr_bytes.decode("utf-8", errors="replace"),
        "exit_code": None if timed_out else process.returncode,
        "timed_out": timed_out,
        "output_truncated": stdout_truncated[0] or stderr_truncated[0],
    }


def run_command(
    safety: Safety,
    cmd: str,
    cwd: str | None = None,
    timeout: int | None = None,
) -> dict[str, Any]:
    """Run one policy-checked command, bounded in time and retained output size."""
    if len(cmd) > 4000 or (cwd is not None and len(cwd) > 1024):
        raise ValueError("الأمر أو مسار التشغيل طويل جداً / Command or cwd is too long")
    workdir = safety.resolve_path(cwd or ".", must_exist=True)
    if not workdir.is_dir():
        raise SafetyError(
            f"المسار ليس مجلداً / Working directory is not a directory: {workdir}"
        )
    checked_argv = safety.check_command(cmd, cwd=workdir)
    safety.verify_execution_review()
    if Path(checked_argv[0]).name.lower() in {"rg", "rg.exe"}:
        from oikentic.command_policy import harden_rg_argv

        checked_argv = harden_rg_argv(checked_argv)
    argv = safety.prepare_command(checked_argv)

    executable = Path(checked_argv[0]).name.lower()
    for suffix in (".exe", ".cmd", ".bat"):
        if executable.endswith(suffix):
            executable = executable[:-len(suffix)]
            break
    env = safety.command_environment()
    if executable == "npm":
        env.update({
            "npm_config_update_notifier": "false",
            "npm_config_audit": "false",
            "npm_config_fund": "false",
        })
    if executable == "git":
        from oikentic.tools.git_helpers import _git_environment, _harden_git_read_argv, _verify_repo_root

        repo_error = _verify_repo_root(safety)
        if repo_error is not None:
            return repo_error
        env = _git_environment(safety)
        argv = [
            safety.resolve_executable("git"), "-c", "core.fsmonitor=false", "--no-pager",
            *_harden_git_read_argv(["git", *checked_argv[1:]])[1:],
        ]
    return run_prechecked_argv(safety, argv, workdir, timeout=timeout, env=env)


SCHEMAS = [{
    "name": "run_command",
    "description": "Run a policy-checked command.",
    "parameters": {
        "type": "object",
        "properties": {
            "cmd": {"type": "string", "minLength": 1, "maxLength": 4000},
            "cwd": {"type": ["string", "null"], "maxLength": 1024},
            "timeout": {"type": ["integer", "null"], "minimum": 1, "maximum": 3600},
        },
        "required": ["cmd"],
        "additionalProperties": False,
    },
    "returns": {"type": "object"},
}]
