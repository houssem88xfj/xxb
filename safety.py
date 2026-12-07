"""Workspace boundaries and human approval gate."""
from __future__ import annotations

import hashlib
import re
import stat
from pathlib import Path
from typing import Callable, Sequence

from oikentic.command_runtime import build_trusted_path
from oikentic.errors import SafetyError
from oikentic.file_io import FileReadError, read_bounded_bytes

ApprovalCallback = Callable[[str, dict[str, object]], bool]
DEFAULT_COMMANDS = frozenset({
    "pytest", "python", "python3", "pip", "pip3", "npm", "node", "ls", "cat", "rg", "git",
})


class Safety:
    """Central policy enforcement for every tool that can touch the host."""

    def __init__(
        self,
        workspace_root: str | Path,
        allow_commands: set[str] | None = None,
        approval: ApprovalCallback | None = None,
        command_timeout: int = 60,
    ) -> None:
        self.root = Path(workspace_root).expanduser().resolve()
        etc_root = Path("/etc").resolve()
        forbidden_workspace_parts = {
            ".ssh", ".aws", ".azure", ".kube", ".gnupg", ".git", ".oikentic",
        }
        if any(part.lower() in forbidden_workspace_parts for part in self.root.parts):
            raise SafetyError(
                "لا يمكن استخدام مجلد بيانات أو أسرار كمساحة عمل / "
                "A metadata or credential directory cannot be a workspace"
            )
        if self.root == Path("/") or self.root == etc_root or etc_root in self.root.parents:
            raise SafetyError(
                "مساحة العمل لا يمكن أن تكون / أو داخل /etc / Workspace cannot be / or inside /etc"
            )
        self.root.mkdir(parents=True, exist_ok=True)
        configured_commands = DEFAULT_COMMANDS if allow_commands is None else allow_commands
        self.allow_commands = {name.lower() for name in configured_commands}
        self.approval = approval
        self.trusted_path = build_trusted_path(self.root)
        if command_timeout < 1:
            raise ValueError(
                "مهلة الأمر يجب أن تكون ثانية على الأقل / "
                "Command timeout must be at least one second"
            )
        self.command_timeout = command_timeout
        self.command_home: Path | None = None
        self._patch_previews: set[str] = set()
        self._approved_execution_sources: dict[Path, str] = {}

    def resolve_path(
        self,
        value: str | Path,
        *,
        must_exist: bool = False,
        relative_to: str | Path | None = None,
    ) -> Path:
        """Resolve a path against root or an in-workspace cwd; reject escapes."""
        raw = str(value)
        if "\x00" in raw:
            raise SafetyError("مسار غير صالح / Invalid path")
        candidate = Path(raw).expanduser() if Path(raw).is_absolute() else Path(raw)
        if any(part.lower() == ".ssh" for part in candidate.parts):
            raise SafetyError("الوصول إلى .ssh محظور / Access to .ssh is blocked")
        if ".." in candidate.parts:
            raise SafetyError("رفض المسار: '..' غير مسموح / Path traversal is not allowed")
        try:
            if candidate.is_absolute():
                resolved = candidate.resolve()
            else:
                anchor = self.root
                if relative_to is not None:
                    anchor = Path(relative_to).resolve()
                    try:
                        anchor.relative_to(self.root)
                    except ValueError as exc:
                        raise SafetyError(
                            "مجلد التشغيل خارج مساحة العمل / Execution cwd is outside workspace"
                        ) from exc
                resolved = (anchor / candidate).resolve()
        except (OSError, RuntimeError) as exc:
            raise SafetyError("تعذر حل المسار بأمان / Could not safely resolve path") from exc
        etc_root = Path("/etc").resolve()
        if resolved == etc_root or etc_root in resolved.parents:
            raise SafetyError("الوصول إلى /etc محظور / Access to /etc is blocked")
        try:
            resolved.relative_to(self.root)
        except ValueError as exc:
            raise SafetyError("المسار خارج مساحة العمل / Path is outside workspace") from exc
        if must_exist and not resolved.exists():
            raise FileNotFoundError(f"المسار غير موجود / Path does not exist: {resolved}")
        return resolved

    def approve(self, operation: str, details: dict[str, object]) -> bool:
        """Ask the configured human approval callback; fail closed on errors."""
        if self.approval is None:
            return False
        try:
            return self.approval(operation, details) is True
        except Exception:
            return False

    def check_command(
        self,
        command: str | Sequence[str],
        cwd: str | Path | None = None,
        *,
        allow_git_commit: bool = False,
    ) -> list[str]:
        """Validate a command and interpret its relative paths from its execution cwd."""
        from oikentic.command_policy import check_command

        workdir = self.resolve_path(cwd or ".", must_exist=True)
        if not workdir.is_dir():
            raise SafetyError("مجلد التشغيل غير صالح / Execution cwd is not a directory")
        return check_command(
            self, command, cwd=workdir, allow_git_commit=allow_git_commit
        )


    def resolve_file_path(
        self, value: str | Path, *, must_exist: bool = False,
        relative_to: str | Path | None = None,
    ) -> Path:
        """Resolve a user-visible workspace file while rejecting metadata, secrets, and symlinks."""
        raw = Path(value).expanduser()
        anchor = self.root if relative_to is None else Path(relative_to).resolve()
        try:
            anchor.relative_to(self.root)
        except ValueError as exc:
            raise SafetyError("مجلد التشغيل خارج مساحة العمل / Execution cwd is outside workspace") from exc
        lexical = raw if raw.is_absolute() else anchor / raw
        # Inspect the lexical path before resolve(), otherwise an in-workspace symlink is hidden.
        forbidden_directories = {
            ".git", ".oikentic", ".ssh", ".aws", ".azure", ".kube", ".gnupg",
        }
        if any(part.lower() in forbidden_directories for part in lexical.parts):
            raise SafetyError("الوصول إلى بيانات النظام الداخلية محظور / Internal metadata access is blocked")
        if any(
            part.lower() == ".docker" and index + 1 < len(lexical.parts)
            and lexical.parts[index + 1].lower() == "config.json"
            for index, part in enumerate(lexical.parts)
        ):
            raise SafetyError("الوصول إلى بيانات Docker السرية محظور / Docker credential access is blocked")
        if any(
            tuple(part.lower() for part in lexical.parts[index:index + 2]) == (".config", "gcloud")
            for index in range(max(0, len(lexical.parts) - 1))
        ):
            raise SafetyError("الوصول إلى بيانات gcloud السرية محظور / gcloud credential access is blocked")
        cursor = self.root
        try:
            relative = lexical.relative_to(self.root)
        except ValueError as exc:
            raise SafetyError("المسار خارج مساحة العمل / Path is outside workspace") from exc
        for part in relative.parts:
            cursor = cursor / part
            if cursor.is_symlink():
                raise SafetyError("روابط الملفات الرمزية غير مسموحة / Symlink paths are not allowed")
        name = lexical.name.lower()
        sensitive = (
            name == ".env" or (name.startswith(".env.") and name != ".env.example")
            or name.endswith((".pem", ".key", ".p12", ".pfx", ".keystore"))
            or name in {
                "credentials", "credentials.json", "credentials.yaml", "credentials.yml",
                "secrets.json", "secrets.yaml", "secrets.yml", "id_rsa", "id_ed25519",
                ".npmrc", ".pypirc", ".netrc", ".git-credentials", ".envrc",
            }
        )
        if sensitive:
            raise SafetyError("قراءة أو تعديل ملف حساس محظور / Access to sensitive files is blocked")
        resolved = self.resolve_path(lexical, must_exist=must_exist)
        if resolved.exists():
            try:
                metadata = resolved.lstat()
            except OSError as exc:
                raise SafetyError("تعذر فحص الملف بأمان / Could not inspect file safely") from exc
            if stat.S_ISREG(metadata.st_mode) and metadata.st_nlink > 1:
                raise SafetyError(
                    "الملفات ذات الروابط الصلبة مرفوضة لمنع قراءة بيانات خارج مساحة العمل / "
                    "Hard-linked files are blocked to prevent out-of-workspace data access"
                )
        return resolved

    def record_execution_review(self, sources: list[dict[str, str]]) -> None:
        """Bind an accepted execution review to exact workspace file digests."""
        pending: dict[Path, str] = {}
        for item in sources:
            relative_path = item.get("path", "")
            expected_digest = item.get("sha256", "")
            if (
                not relative_path
                or not isinstance(expected_digest, str)
                or re.fullmatch(r"[0-9a-f]{64}", expected_digest) is None
            ):
                raise SafetyError("بصمة مراجعة تنفيذ غير صالحة / Invalid execution review digest")
            path = self.resolve_file_path(relative_path, must_exist=True)
            pending[path] = expected_digest
        self._approved_execution_sources = pending

    def verify_execution_review(self) -> None:
        """Refuse execution if any reviewed project source changed after approval."""
        pending = self._approved_execution_sources
        self._approved_execution_sources = {}
        for path, expected_digest in pending.items():
            safe_path = self.resolve_file_path(path, must_exist=True)
            try:
                source_bytes = read_bounded_bytes(safe_path, 20_000_000)
            except (OSError, FileReadError) as exc:
                raise SafetyError(
                    "ملف تمت مراجعته أصبح غير آمن أو كبيراً / "
                    "Reviewed source became unsafe or exceeded the size limit"
                ) from exc
            digest = hashlib.sha256(source_bytes).hexdigest()
            if digest != expected_digest:
                raise SafetyError(
                    "تغير كود المشروع بعد الموافقة؛ أعد مراجعته / "
                    "Project code changed after approval; review it again"
                )

    def record_patch_preview(self, path: Path, diff: str, source_text: str) -> None:
        """Remember a validated patch preview against the exact source revision."""
        material = f"{path.resolve()}\0{diff}\0{source_text}".encode("utf-8")
        self._patch_previews.add(hashlib.sha256(material).hexdigest())
        while len(self._patch_previews) > 256:
            self._patch_previews.pop()

    def require_patch_preview(self, path: Path, diff: str, source_text: str) -> None:
        """Require an earlier dry-run of this exact patch against unchanged content."""
        material = f"{path.resolve()}\0{diff}\0{source_text}".encode("utf-8")
        token = hashlib.sha256(material).hexdigest()
        if token not in self._patch_previews:
            raise SafetyError(
                "يجب معاينة التعديل أولاً / A matching dry-run preview is required first"
            )
        self._patch_previews.remove(token)

    def resolve_executable(self, name: str) -> str:
        """Resolve an executable using only the trusted system search path."""
        from oikentic.command_runtime import resolve_executable

        return resolve_executable(name, self.trusted_path, self.root)

    def prepare_command(self, argv: Sequence[str]) -> list[str]:
        """Prepare a policy-checked command with pinned executable resolution."""
        from oikentic.command_runtime import prepare_command

        return prepare_command(self, argv)

    def command_environment(self) -> dict[str, str]:
        """Return a reduced child environment without inherited credentials or proxies."""
        from oikentic.command_runtime import command_environment

        return command_environment(self)

    def check_write(self, path: str | Path) -> Path:
        """Resolve a write target; writes outside the workspace are denied."""
        return self.resolve_path(path)

    def check_commit(
        self,
        message: str,
        *,
        staged_files: list[str],
        staged_diff: str,
        diff_truncated: bool = False,
    ) -> None:
        """Require approval for a specific, visible staged snapshot before commit."""
        if not message.strip():
            raise SafetyError("رسالة commit فارغة / Commit message cannot be empty")
        if len(message) > 1000 or "\x00" in message:
            raise SafetyError("رسالة commit طويلة أو غير صالحة / Commit message is too long or invalid")
        details: dict[str, object] = {
            "message": message,
            "staged_files": staged_files,
            "staged_diff": staged_diff,
            "diff_truncated": diff_truncated,
        }
        if not self.approve("git_commit", details):
            raise SafetyError("تم رفض أو لم تُمنح موافقة commit / Commit approval denied")
