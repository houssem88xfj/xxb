"""Bounded descriptor-based reads for untrusted workspace files."""
from __future__ import annotations

import os
import stat
from pathlib import Path


class FileReadError(ValueError):
    """Raised when a file cannot be read within the application's safety limits."""


class FileTooLargeError(FileReadError):
    """Raised when a file exceeds the configured byte limit, including during reading."""


def read_bounded_bytes(path: str | Path, max_bytes: int) -> bytes:
    """Read a regular, single-link file through one descriptor with a hard byte cap.

    Callers must resolve and validate the path against their workspace before invoking
    this helper. O_NOFOLLOW protects the final path component where the platform supports it.
    """
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes < 0:
        raise ValueError("max_bytes must be a non-negative integer")

    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(Path(path), flags)
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            raise FileReadError("Path is not a regular file")
        if metadata.st_nlink > 1:
            raise FileReadError("Hard-linked files are blocked")
        if metadata.st_size > max_bytes:
            raise FileTooLargeError("File exceeds the configured byte limit")

        content = bytearray()
        while len(content) <= max_bytes:
            chunk = os.read(descriptor, min(65_536, max_bytes + 1 - len(content)))
            if not chunk:
                break
            content.extend(chunk)
        if len(content) > max_bytes:
            raise FileTooLargeError("File exceeded the configured byte limit while being read")
        return bytes(content)
    finally:
        os.close(descriptor)


def read_bounded_text(
    path: str | Path, max_bytes: int, *, errors: str = "strict"
) -> str:
    """Read bounded UTF-8 without newline translation or unbounded text buffering."""
    try:
        return read_bounded_bytes(path, max_bytes).decode("utf-8", errors=errors)
    except UnicodeDecodeError as exc:
        raise FileReadError("File is not valid UTF-8") from exc
