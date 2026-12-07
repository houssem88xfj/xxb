from __future__ import annotations

import os
from pathlib import Path

import pytest

from oikentic.safety import Safety
from oikentic.tools import files as files_module
from oikentic.tools.files import read_file


def test_read_file_rejects_nul_in_first_kib_before_reading_rest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "binary.dat"
    source.write_bytes(b"\x00" + (b"x" * 32_000))
    original_read = os.read
    calls: list[int] = []

    def tracked_read(descriptor: int, size: int) -> bytes:
        calls.append(size)
        return original_read(descriptor, size)

    monkeypatch.setattr(files_module.os, "read", tracked_read)

    with pytest.raises(ValueError, match="Binary files cannot be read as text"):
        read_file(Safety(tmp_path), "binary.dat")

    assert calls == [1024]
