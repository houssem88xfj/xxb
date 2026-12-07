from __future__ import annotations

from pathlib import Path

import pytest

from oikentic.safety import Safety


def test_python_search_reports_truncated_file_listing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import oikentic.tools.search as search_module

    monkeypatch.setattr(search_module.shutil, "which", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        search_module, "list_files",
        lambda *_args, **_kwargs: {"path": ".", "files": [], "truncated": True},
    )
    result = search_module.search_code(Safety(tmp_path), "needle")
    assert result["output_truncated"] is True
