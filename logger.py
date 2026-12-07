"""Append-only local JSONL run logger with basic secret redaction."""
from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from oikentic.safety import Safety

_SECRET_KEYS = re.compile(r"(?i)(password|passwd|secret|api[_-]?key|access[_-]?token|authorization)")
_SECRET_TEXT = re.compile(
    r"(?i)(api[_-]?key|access[_-]?token|password|passwd|secret|authorization|"
    r"client[_-]?secret|private[_-]?key)(\s*[:=]\s*)(?:bearer\s+)?([^\s,;]+)"
)
_BEARER_TEXT = re.compile(r"(?i)(authorization\s*:\s*bearer\s+)[A-Za-z0-9._~+/=-]+")
_AWS_KEY = re.compile(r"\bAKIA[0-9A-Z]{16}\b")
_GITHUB_TOKEN = re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")
_MAX_FIELD_CHARS = 20_000


def _redact(value: Any, key: str = "") -> Any:
    if _SECRET_KEYS.search(key):
        return "[REDACTED]"
    if isinstance(value, dict):
        return {str(k): _redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(item) for item in value[:200]]
    if isinstance(value, str):
        clipped = value[:_MAX_FIELD_CHARS]
        clipped = _SECRET_TEXT.sub(r"\1\2[REDACTED]", clipped)
        clipped = _BEARER_TEXT.sub(r"\1[REDACTED]", clipped)
        clipped = _AWS_KEY.sub("[REDACTED_AWS_KEY]", clipped)
        clipped = _GITHUB_TOKEN.sub("[REDACTED_GITHUB_TOKEN]", clipped)
        return clipped + ("…[truncated]" if len(value) > _MAX_FIELD_CHARS else "")
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return str(value)[:1000]


class JSONLLogger:
    """Write per-run JSON records only under the workspace's configured log directory."""

    def __init__(self, safety: Safety, log_dir: str | Path = ".oikentic/logs") -> None:
        self.safety = safety
        lexical = Path(log_dir).expanduser()
        self.directory = lexical if lexical.is_absolute() else safety.root / lexical
        raw_directory = self.directory
        cursor = safety.root
        try:
            parts = raw_directory.relative_to(safety.root).parts
        except ValueError as exc:
            raise ValueError("مجلد السجل خارج مساحة العمل / Log directory is outside workspace") from exc
        if any(part.lower() in {".git", ".ssh"} for part in parts):
            raise ValueError("مجلد السجل لا يمكن أن يكون داخل .git أو .ssh / Logs cannot be inside .git or .ssh")
        for part in parts:
            cursor = cursor / part
            if cursor.is_symlink():
                raise ValueError("مجلد السجل رابط رمزي / Log directory cannot be a symlink")
        self.directory = safety.resolve_path(raw_directory)
        current = self.directory
        while current != safety.root:
            if current.is_symlink():
                raise ValueError("مجلد السجل رابط رمزي / Log directory cannot be a symlink")
            current = current.parent
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name != "nt":
            for private_directory in (safety.root / ".oikentic", self.directory):
                if private_directory.is_symlink():
                    raise ValueError("مجلد السجل رابط رمزي / Log directory cannot be a symlink")
                if private_directory.stat().st_uid != os.getuid():
                    raise ValueError("مالك مجلد السجل غير متوقع / Unexpected log directory owner")
                os.chmod(private_directory, 0o700)
                if private_directory.stat().st_mode & 0o077:
                    raise ValueError("صلاحيات مجلد السجل غير آمنة / Log directory permissions are unsafe")
        self.run_id = uuid4().hex
        self.path = self.directory / f"run-{self.run_id}.jsonl"
        self._lock = threading.Lock()
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        self._fd = os.open(self.path, flags, 0o600)

    def close(self) -> None:
        """Close the exclusively created JSONL file descriptor."""
        with self._lock:
            if self._fd >= 0:
                os.close(self._fd)
                self._fd = -1

    def __del__(self) -> None:
        """Best-effort descriptor cleanup if a caller forgets to close the logger."""
        try:
            self.close()
        except Exception:
            pass

    def log(self, event: str, data: dict[str, Any]) -> None:
        """Append one timestamped event; never transmit log data externally."""
        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "run_id": self.run_id,
            "event": event,
            "data": _redact(data),
        }
        encoded = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
        encoded_bytes = encoded.encode("utf-8")
        with self._lock:
            if self._fd < 0:
                raise ValueError("سجل JSONL مغلق / JSONL logger is closed")
            view = memoryview(encoded_bytes)
            while view:
                written = os.write(self._fd, view)
                if written <= 0:
                    raise OSError("تعذرت كتابة سجل JSONL / Could not write JSONL record")
                view = view[written:]
            os.fsync(self._fd)


class StepLogger:
    """Append redacted JSONL step records to a supplied .oikentic/logs directory."""

    def __init__(self, log_dir: str | Path) -> None:
        lexical = Path(log_dir).expanduser()
        if not lexical.is_absolute():
            lexical = Path.cwd() / lexical
        self.directory = lexical.absolute()
        chain = list(reversed((self.directory, *self.directory.parents)))
        for directory in chain:
            if directory.is_symlink():
                raise ValueError("Log directory cannot contain symlinks")
            if directory.exists() and not directory.is_dir():
                raise ValueError("Log path component is not a directory")
            if not directory.exists():
                directory.mkdir(mode=0o700)
        if os.name != "nt":
            for private_directory in (self.directory.parent, self.directory):
                if private_directory.name == ".oikentic" or private_directory == self.directory:
                    if private_directory.stat().st_uid != os.getuid():
                        raise ValueError("Unexpected log directory owner")
                    os.chmod(private_directory, 0o700)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        self.path = self.directory / f"run-{stamp}.jsonl"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_CLOEXEC", 0)
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        self._fd = os.open(self.path, flags, 0o600)
        self._lock = threading.Lock()
        self.run_id = uuid4().hex

    def log(self, **fields: Any) -> None:
        """Write one timestamped JSON object; common credentials are redacted."""
        record = _redact(fields)
        if not isinstance(record, dict):
            raise TypeError("Step log fields must form a JSON object")
        record["timestamp"] = datetime.now(timezone.utc).isoformat()
        record["run_id"] = self.run_id
        try:
            serialized = json.dumps(
                record, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            )
            encoded = (serialized + "\n").encode("utf-8")
        except (TypeError, ValueError, RecursionError) as exc:
            raise ValueError(f"Step log contains unsupported data: {exc}") from exc
        if len(encoded) > 1_000_000:
            raise ValueError("Step log record exceeds the 1 MB limit")
        with self._lock:
            if self._fd < 0:
                raise ValueError("Step logger is closed")
            view = memoryview(encoded)
            while view:
                written = os.write(self._fd, view)
                if written <= 0:
                    raise OSError("Could not append step log")
                view = view[written:]
            os.fsync(self._fd)

    def close(self) -> None:
        """Close the log file descriptor; safe to call more than once."""
        with self._lock:
            if self._fd >= 0:
                os.close(self._fd)
                self._fd = -1

    def __enter__(self) -> "StepLogger":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()
