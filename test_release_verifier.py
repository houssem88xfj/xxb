from __future__ import annotations

import tarfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipInfo, ZipFile

from scripts.verify_release import _normalized_member_name, _validate_names, verify_archive


def _write_valid_zip(path: Path) -> None:
    files = {
        "project/pyproject.toml": "[build-system]\n",
        "project/README.md": "# Oikentic\n",
        "project/LICENSE": "Apache-2.0\n",
        "project/src/oikentic/prompts/system.md": "system prompt\n",
        "project/src/oikentic/prompts/planner.md": "planner prompt\n",
        "project/src/oikentic/prompts/plan.md": "plan prompt\n",
    }
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        for name, value in files.items():
            archive.writestr(name, value)


def test_archive_member_normalization_does_not_hide_parent_traversal() -> None:
    assert _normalized_member_name("./project/README.md") == (
        "project/README.md", None
    )
    assert _normalized_member_name("../outside.txt")[1] is not None
    assert _normalized_member_name("project/../../outside.txt")[1] is not None
    assert _normalized_member_name("/absolute.txt")[1] is not None
    assert _normalized_member_name("C:\\outside.txt")[1] is not None


def test_release_member_check_rejects_secrets_cache_and_traversal() -> None:
    errors = _validate_names([
        "project/../outside.txt",
        "project/.env.production",
        "project/.coverage",
        "project/__pycache__/module.pyc",
        "project/private.pem",
    ])
    assert len(errors) >= 5


def test_valid_source_zip_passes_release_verification(tmp_path: Path) -> None:
    archive = tmp_path / "release.zip"
    _write_valid_zip(archive)
    assert verify_archive(archive) == []


def test_release_verifier_rejects_zip_symbolic_link(tmp_path: Path) -> None:
    archive = tmp_path / "symlink.zip"
    _write_valid_zip(archive)
    with ZipFile(archive, "a") as package:
        info = ZipInfo("project/link")
        info.create_system = 3
        info.external_attr = (0o120777 << 16)
        package.writestr(info, "../../outside")
    errors = verify_archive(archive)
    assert any("symbolic links" in item for item in errors)


def test_release_verifier_rejects_tar_hard_links(tmp_path: Path) -> None:
    archive = tmp_path / "unsafe.tar.gz"
    with tarfile.open(archive, "w:gz") as package:
        info = tarfile.TarInfo("project/hardlink")
        info.type = tarfile.LNKTYPE
        info.linkname = "../../outside"
        package.addfile(info)
    errors = verify_archive(archive)
    assert any("links and special files" in item for item in errors)
