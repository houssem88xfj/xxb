"""Bounded agent history and privacy-preserving action log summaries."""
from __future__ import annotations

import hashlib
from typing import Any


def _log_result(action: str, result: dict[str, Any]) -> dict[str, Any]:
    """Keep useful result metadata while avoiding routine persistence of file contents."""
    if action == "read_file":
        content = str(result.get("content", ""))
        return {"path": result.get("path"), "characters": len(content),
                "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest()}
    if action == "search_code":
        matches = result.get("matches", [])
        paths = sorted({str(match).split(":", 1)[0] for match in matches if isinstance(match, str)})
        return {"match_count": len(matches), "matched_paths": paths[:100],
                "exit_code": result.get("exit_code"),
                "output_truncated": result.get("output_truncated", False)}
    if action in {"run_command", "run_tests"}:
        stdout = str(result.get("stdout", ""))
        stderr = str(result.get("stderr", ""))
        return {"exit_code": result.get("exit_code"), "timed_out": result.get("timed_out", False),
                "stdout_characters": len(stdout), "stderr_characters": len(stderr),
                "stdout_sha256": hashlib.sha256(stdout.encode("utf-8")).hexdigest(),
                "stderr_sha256": hashlib.sha256(stderr.encode("utf-8")).hexdigest(),
                "output_truncated": result.get("output_truncated", False)}
    if action in {"apply_patch", "git_diff"}:
        output = str(result.get("diff", result.get("stdout", "")))
        return {
            "path": result.get("path"),
            "dry_run": result.get("dry_run"),
            "applied": result.get("applied"),
            "exit_code": result.get("exit_code"),
            "diff_characters": len(output),
            "diff_sha256": hashlib.sha256(output.encode("utf-8")).hexdigest(),
        }
    if action == "finish":
        summary = str(result.get("summary", ""))
        return {
            "finished": result.get("finished") is True,
            "summary_characters": len(summary),
            "summary_sha256": hashlib.sha256(summary.encode("utf-8")).hexdigest(),
        }
    if action == "git_commit":
        preview = str(result.get("preview", ""))
        commit = result.get("commit")
        return {
            "committed": result.get("committed", False),
            "staged_files": result.get("staged", {}).get("stdout", "")
                if isinstance(result.get("staged"), dict) else "",
            "commit_exit_code": commit.get("exit_code") if isinstance(commit, dict) else None,
            "preview_characters": len(preview),
            "preview_sha256": hashlib.sha256(preview.encode("utf-8")).hexdigest(),
            "error": result.get("error"),
        }
    return result


def _log_arguments(action: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Keep action logs useful without persisting full source files or patch bodies."""
    if action == "write_file":
        content = str(arguments.get("content", ""))
        return {
            "path": arguments.get("path"),
            "content_characters": len(content),
            "content_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
        }
    if action == "apply_patch":
        patch = str(arguments.get("unified_diff", ""))
        return {
            "path": arguments.get("path"),
            "patch_characters": len(patch),
            "patch_sha256": hashlib.sha256(patch.encode("utf-8")).hexdigest(),
            "dry_run": arguments.get("dry_run", True),
        }
    if action == "finish":
        summary = str(arguments.get("summary", ""))
        return {
            "summary_characters": len(summary),
            "summary_sha256": hashlib.sha256(summary.encode("utf-8")).hexdigest(),
        }
    if action in {"run_command", "run_tests"}:
        command = str(arguments.get("cmd", ""))
        return {
            "command_characters": len(command),
            "command_sha256": hashlib.sha256(command.encode("utf-8")).hexdigest(),
            "cwd": arguments.get("cwd"),
            "timeout": arguments.get("timeout"),
        }
    return arguments


def _compact_history(history: list[dict[str, Any]], keep_recent: int = 6) -> list[dict[str, Any]]:
    """Compress older observations into a bounded summary while retaining recent tool turns."""
    if len(history) <= keep_recent + 2:
        return history
    prior_summary = ""
    start = 0
    if history and history[0].get("action") == "history_summary":
        prior_summary = str(history[0].get("observation", ""))
        start = 1
    older = history[start:-keep_recent]
    rows = [prior_summary] if prior_summary else []
    for item in older:
        action = str(item.get("action", "unknown"))[:80]
        observation = str(item.get("observation", "")).replace("\n", " ")[:240]
        rows.append(f"{action}: {observation}")
    summary = "Earlier steps (automatically compacted):\n" + "\n".join(rows)
    summary = summary[-3_000:]
    return [
        {"action": "history_summary", "arguments": {}, "observation": summary},
        *history[-keep_recent:],
    ]

