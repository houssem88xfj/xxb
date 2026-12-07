"""Bounded session memory and optional local project memory."""
from __future__ import annotations

import json
import os
import re
import stat
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from oikentic.safety import Safety

_MEMORY_SECRET = re.compile(
    r"(?i)(api[_-]?key|access[_-]?token|password|passwd|secret|authorization|"
    r"client[_-]?secret|private[_-]?key)(\s*[:=]\s*)(?:bearer\s+)?([^\s,;]+)"
)
_MEMORY_AWS_KEY = re.compile(r"\bAKIA[0-9A-Z]{16}\b")
_MEMORY_GITHUB_TOKEN = re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")


def _safe_memory_text(value: Any, limit: int) -> str:
    """Redact common credential formats before persisting session summaries."""
    text = str(value)[:limit]
    text = _MEMORY_SECRET.sub(r"\1\2[REDACTED]", text)
    text = _MEMORY_AWS_KEY.sub("[REDACTED_AWS_KEY]", text)
    return _MEMORY_GITHUB_TOKEN.sub("[REDACTED_GITHUB_TOKEN]", text)


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Reject duplicate object keys in project memory files."""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate project-memory key: {key}")
        result[key] = value
    return result


def _reject_json_constant(value: str) -> None:
    """Reject non-standard numeric constants in project memory."""
    raise ValueError(f"Invalid JSON constant in project memory: {value}")


class MemoryStore:
    """Keep a bounded in-process history and optionally persist summaries locally."""

    def __init__(self, safety: Safety, project_enabled: bool = False) -> None:
        self.safety = safety
        self.project_enabled = project_enabled
        self.session: list[dict[str, Any]] = []
        self.project_path = safety.root / ".oikentic" / "memory.json"
        if (safety.root / ".oikentic").is_symlink() or self.project_path.is_symlink():
            raise ValueError("مسار الذاكرة رابط رمزي / Memory path cannot be a symlink")
        safety.resolve_path(self.project_path)
        self.project_data: list[dict[str, Any]] = []
        if project_enabled:
            self._load_project()

    def add(self, item: dict[str, Any]) -> None:
        """Add one bounded session record and optionally persist a summary."""
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "task": _safe_memory_text(item.get("task", ""), 2000),
            "summary": _safe_memory_text(item.get("summary", ""), 4000),
            "status": str(item.get("status", ""))[:100],
        }
        self.session.append(entry)
        self.session = self.session[-30:]
        if self.project_enabled:
            self.project_data.append(entry)
            self.project_data = self.project_data[-50:]
            self._save_project()

    def context(self, task: str = "") -> str:
        """Return the most relevant bounded memories, preferring matching past work."""
        records = self.project_data if self.project_enabled else self.session
        if not records:
            return "No previous project memory."

        words = {
            word.casefold() for word in re.findall(r"[\w.-]{3,}", task, flags=re.UNICODE)[:100]
        }
        ranked: list[tuple[int, int, dict[str, Any]]] = []
        for index, row in enumerate(records):
            searchable = f"{row.get('task', '')} {row.get('summary', '')}".casefold()
            score = sum(min(3, searchable.count(word)) for word in words)
            ranked.append((score, index, row))
        matching = [item for item in ranked if item[0] > 0]
        pool = matching if matching else ranked
        pool.sort(key=lambda item: (item[0], item[1]), reverse=True)
        selected = [row for _score, _index, row in pool[:8]]
        selected.reverse()
        return "\n".join(
            f"- [{row.get('status', 'unknown')}] {row.get('task', '')}: {row.get('summary', '')}"
            for row in selected
        )

    def _load_project(self) -> None:
        directory = self.safety.root / ".oikentic"
        if directory.exists() and directory.is_symlink():
            raise ValueError("مجلد الذاكرة رابط رمزي / Memory directory cannot be a symlink")
        if not self.project_path.exists():
            return
        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(self.project_path, flags)
        try:
            metadata = os.fstat(descriptor)
            if (not stat.S_ISREG(metadata.st_mode)
                    or metadata.st_nlink > 1 or metadata.st_size > 500_000):
                raise ValueError(
                    "ملف الذاكرة غير آمن أو كبير / Memory file is unsafe or too large"
                )
            raw_payload = bytearray()
            while len(raw_payload) <= 500_000:
                chunk = os.read(descriptor, min(65_536, 500_001 - len(raw_payload)))
                if not chunk:
                    break
                raw_payload.extend(chunk)
            if len(raw_payload) > 500_000:
                raise ValueError("ملف الذاكرة تجاوز الحد / Memory file exceeded its size limit")
        finally:
            os.close(descriptor)
        try:
            payload = json.loads(
                bytes(raw_payload),
                object_pairs_hook=_unique_json_object,
                parse_constant=_reject_json_constant,
            )
        except (json.JSONDecodeError, UnicodeDecodeError, RecursionError) as exc:
            raise ValueError("ملف الذاكرة ليس JSON صالحاً / Project memory is not valid JSON") from exc
        if (
            not isinstance(payload, dict)
            or isinstance(payload.get("version"), bool)
            or not isinstance(payload.get("version"), int)
            or payload.get("version") != 1
            or not isinstance(payload.get("entries"), list)
            or len(payload["entries"]) > 50
        ):
            raise ValueError("صيغة الذاكرة غير صالحة / Invalid project memory format")
        validated: list[dict[str, Any]] = []
        for entry in payload["entries"]:
            if not isinstance(entry, dict):
                raise ValueError("سجل ذاكرة غير صالح / Invalid project-memory record")
            expected_fields = {"timestamp", "task", "summary", "status"}
            if set(entry) != expected_fields:
                raise ValueError("حقول سجل الذاكرة غير صالحة / Invalid project-memory fields")
            limits = {"timestamp": 80, "task": 2000, "summary": 4000, "status": 100}
            if any(
                not isinstance(entry[field], str) or len(entry[field]) > limit
                for field, limit in limits.items()
            ):
                raise ValueError("قيم سجل الذاكرة غير صالحة / Invalid project-memory values")
            validated.append({
                "timestamp": entry["timestamp"],
                "task": _safe_memory_text(entry["task"], 2000),
                "summary": _safe_memory_text(entry["summary"], 4000),
                "status": entry["status"],
            })
        self.project_data = validated

    def _save_project(self) -> None:
        if self.project_path.parent.is_symlink() or self.project_path.is_symlink():
            raise ValueError("مسار الذاكرة أصبح رابطاً رمزياً / Memory path became a symlink")
        self.project_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name != "nt":
            if self.project_path.parent.stat().st_uid != os.getuid():
                raise ValueError("مالك مجلد الذاكرة غير متوقع / Unexpected memory directory owner")
            os.chmod(self.project_path.parent, 0o700)
            if self.project_path.parent.stat().st_mode & 0o077:
                raise ValueError("صلاحيات مجلد الذاكرة غير آمنة / Memory directory permissions are unsafe")
        temporary = self.project_path.with_name(f"memory-{uuid4().hex}.tmp")
        payload = json.dumps({"version": 1, "entries": self.project_data}, ensure_ascii=False, indent=2)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        fd = os.open(temporary, flags, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.project_path)
        finally:
            temporary.unlink(missing_ok=True)
