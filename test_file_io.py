from __future__ import annotations

import os
from pathlib import Path

import pytest

from oikentic.file_io import FileReadError, FileTooLargeError, read_bounded_bytes, read_bounded_text


def test_bounded_read_preserves_original_newlines(tmp_path: Path) -> None:
    target = tmp_path / "windows.txt"
    target.write_bytes(b"first\r\nsecond\r\n")

    assert read_bounded_bytes(target, 100) == b"first\r\nsecond\r\n"
    assert read_bounded_text(target, 100) == "first\r\nsecond\r\n"


def test_bounded_read_rejects_oversized_file(tmp_path: Path) -> None:
    target = tmp_path / "large.txt"
    target.write_bytes(b"x" * 16)

    with pytest.raises(FileTooLargeError):
        read_bounded_bytes(target, 15)


def test_bounded_read_rejects_non_regular_file(tmp_path: Path) -> None:
    directory = tmp_path / "folder"
    directory.mkdir()

    with pytest.raises(FileReadError):
        read_bounded_bytes(directory, 10)


def test_bounded_read_rejects_hard_link(tmp_path: Path) -> None:
    original = tmp_path / "original.txt"
    alias = tmp_path / "alias.txt"
    original.write_text("private", encoding="utf-8")
    try:
        os.link(original, alias)
    except (OSError, NotImplementedError):
        pytest.skip("Hard links are unavailable on this platform")

    with pytest.raises(FileReadError, match="Hard-linked"):
        read_bounded_bytes(alias, 100)


def test_bounded_read_rejects_symlink_when_platform_supports_nofollow(tmp_path: Path) -> None:
    original = tmp_path / "original.txt"
    link = tmp_path / "link.txt"
    original.write_text("private", encoding="utf-8")
    try:
        link.symlink_to(original)
    except (OSError, NotImplementedError):
        pytest.skip("Symlinks are unavailable on this platform")

    if not hasattr(os, "O_NOFOLLOW"):
        pytest.skip("The platform does not expose O_NOFOLLOW")
    with pytest.raises(OSError):
        read_bounded_bytes(link, 100)
