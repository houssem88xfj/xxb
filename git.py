"""Public Git inspection and approval-gated commit tools."""
from __future__ import annotations

from typing import Any

from oikentic.errors import SafetyError
from oikentic.safety import Safety
from oikentic.tools.git_helpers import (
    _contains_sensitive_path,
    _contains_workspace_hardlink,
    _git,
    _index_digest,
)


def git_status(safety: Safety) -> dict[str, Any]:
    """Return Git working-tree status (read-only)."""
    return _git(safety, "status", "--short", "--branch")


def git_diff(safety: Safety) -> dict[str, Any]:
    """Return the unstaged Git diff without external helpers or sensitive paths."""
    return _git(safety, "diff")


def git_commit(safety: Safety, message: str) -> dict[str, Any]:
    """Commit only pre-staged files after approval of their exact diff."""
    # --no-renames is essential: otherwise a sensitive source such as .env can
    # disappear from --name-only output after being renamed to an innocuous name.
    staged = _git(
        safety, "diff", "--cached", "--name-only", "--no-renames", "-z",
        include_ssh_names=True,
    )
    if staged.get("exit_code") != 0 or staged.get("output_truncated"):
        return {
            "staged": staged, "commit": None, "committed": False,
            "error": (
                "تعذر قراءة قائمة الملفات المجهزة كاملة / "
                "Could not read the complete staged file list"
            ),
        }

    staged_names_raw = str(staged.get("stdout", ""))
    if _contains_sensitive_path(staged_names_raw):
        return {
            "staged": staged,
            "commit": None,
            "committed": False,
            "error": (
                "تم إيقاف commit لوجود ملف حساس أو .ssh مُجهّز / "
                "Commit blocked because a sensitive path (including .ssh) is staged"
            ),
        }

    hardlinked_path = _contains_workspace_hardlink(safety, staged_names_raw)
    if hardlinked_path is not None:
        return {
            "staged": staged,
            "commit": None,
            "committed": False,
            "error": (
                "تم رفض commit لأن ملفاً مجهزاً مرتبط برابط صلب خارج سياق الملف العادي / "
                f"Commit blocked because a staged file is hard-linked: {hardlinked_path}"
            ),
        }

    staged_files = [name for name in staged_names_raw.split("\0") if name]
    if not staged_files:
        return {
            "staged": staged,
            "commit": None,
            "committed": False,
            "error": (
                "لا توجد تغييرات مجهزة للـ commit؛ جهّز الملفات المقصودة يدوياً أولاً / "
                "No staged changes. Stage only the intended files first"
            ),
        }

    diff_result = _git(safety, "diff", "--cached")
    if diff_result.get("exit_code") != 0:
        return {
            "staged": staged,
            "preview": diff_result,
            "commit": None,
            "committed": False,
        }

    staged_diff = str(diff_result.get("stdout", ""))
    if diff_result.get("output_truncated") or len(staged_diff) > 100_000:
        return {
            "staged": staged,
            "commit": None,
            "committed": False,
            "error": (
                "تم رفض commit لأن diff أكبر من حد المعاينة؛ قسّم التغييرات / "
                "Commit refused because staged diff exceeds the complete review limit; "
                "split the changes"
            ),
        }

    try:
        original_snapshot = _index_digest(safety)
    except (OSError, RuntimeError, SafetyError) as exc:
        return {
            "staged": staged,
            "commit": None,
            "committed": False,
            "error": f"تعذر التحقق من Git index / Could not verify Git index: {exc}",
        }

    # Keep the approval exception visible to callers and the interactive CLI.
    safety.check_commit(
        message,
        staged_files=staged_files,
        staged_diff=staged_diff,
        diff_truncated=False,
    )

    try:
        current_snapshot = _index_digest(safety)
    except (OSError, RuntimeError, SafetyError) as exc:
        return {
            "staged": staged,
            "commit": None,
            "committed": False,
            "error": f"تعذر إعادة التحقق من Git index / Could not re-check Git index: {exc}",
        }

    if current_snapshot != original_snapshot:
        return {
            "staged": staged,
            "commit": None,
            "committed": False,
            "error": (
                "تغيرت الملفات المجهزة بعد الموافقة؛ أعد مراجعة التغييرات / "
                "Staged index changed after approval; review and approve again"
            ),
        }

    checked_commit = safety.check_command(
        ["git", "commit", "-m", message],
        cwd=safety.root,
        allow_git_commit=True,
    )
    commit_result = _git(safety, *checked_commit[1:], approved_mutation=True)
    return {
        "staged": staged,
        "preview": staged_diff,
        "commit": commit_result,
        "committed": commit_result.get("exit_code") == 0,
    }


SCHEMAS = [
    {
        "name": "git_status",
        "description": "Read Git status.",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        "returns": {"type": "object"},
    },
    {
        "name": "git_diff",
        "description": "Read Git diff.",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        "returns": {"type": "object"},
    },
    {
        "name": "git_commit",
        "description": "Commit pre-staged changes after explicit approval.",
        "parameters": {
            "type": "object",
            "properties": {"message": {"type": "string", "minLength": 1, "maxLength": 1000}},
            "required": ["message"],
            "additionalProperties": False,
        },
        "returns": {"type": "object"},
    },
]
