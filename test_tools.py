from __future__ import annotations

from pathlib import Path

import pytest

from oikentic.safety import Safety, SafetyError
from oikentic.tools import ToolRegistry
from oikentic.tools.files import apply_patch, list_files, read_file, write_file
from oikentic.tools.search import search_code


def test_file_read_write_and_line_range(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    write_file(safety, "hello.txt", "one\ntwo\nthree\n")
    result = read_file(safety, "hello.txt", 2, 2)
    assert result["content"] == "two"
    assert result["start_line"] == 2


def test_read_file_ignores_invalid_utf8_but_rejects_binary_nul(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    (tmp_path / "partial.txt").write_bytes(b"valid\xfftext")
    assert read_file(safety, "partial.txt")["content"] == "validtext"

    (tmp_path / "binary.dat").write_bytes(b"prefix\x00suffix")
    with pytest.raises(ValueError, match="Binary files"):
        read_file(safety, "binary.dat")


def test_read_rejects_directory_and_oversized_file(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    with pytest.raises(ValueError):
        read_file(safety, ".")
    write_file(safety, "large.txt", "0123456789")
    with pytest.raises(ValueError):
        read_file(safety, "large.txt", max_bytes=2)


def test_list_files_respects_gitignore_and_skips_symlink(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    (tmp_path / ".gitignore").write_text("*.secret\ncache/\n", encoding="utf-8")
    write_file(safety, "visible.py", "visible")
    write_file(safety, "hidden.secret", "secret")
    write_file(safety, "cache/data.txt", "cache")
    listing = list_files(safety, depth=4)["files"]
    assert "visible.py" in listing
    assert "hidden.secret" not in listing
    assert "cache/data.txt" not in listing


def test_list_files_uses_git_tracked_and_untracked_nonignored_files(tmp_path: Path) -> None:
    import subprocess

    safety = Safety(tmp_path)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / ".gitignore").write_text("ignored.txt\n", encoding="utf-8")
    write_file(safety, "tracked.py", "tracked = True\n")
    write_file(safety, "untracked.py", "untracked = True\n")
    write_file(safety, "ignored.txt", "ignored\n")
    subprocess.run(["git", "add", "tracked.py", ".gitignore"], cwd=tmp_path, check=True)

    listing = list_files(safety, depth=3)

    assert "tracked.py" in listing["files"]
    assert "untracked.py" in listing["files"]
    assert "ignored.txt" not in listing["files"]


def test_apply_patch_dry_run_then_apply(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    write_file(safety, "hello.py", "print('hello')\n")
    diff = "--- a/hello.py\n+++ b/hello.py\n@@ -1 +1 @@\n-print('hello')\n+print('world')\n"
    preview = apply_patch(safety, "hello.py", diff)
    assert preview["dry_run"] is True
    assert read_file(safety, "hello.py")["content"] == "print('hello')"
    applied = apply_patch(safety, "hello.py", diff, dry_run=False)
    assert applied["applied"] is True
    assert read_file(safety, "hello.py")["content"] == "print('world')"


def test_apply_patch_rejects_mismatched_context(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    write_file(safety, "hello.py", "print('hello')\n")
    diff = "--- a/hello.py\n+++ b/hello.py\n@@ -1 +1 @@\n-print('wrong')\n+print('world')\n"
    with pytest.raises(ValueError):
        apply_patch(safety, "hello.py", diff)


def test_apply_patch_rejects_hunk_count_mismatch(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    write_file(safety, "hello.py", "print('hello')\n")
    diff = "--- a/hello.py\n+++ b/hello.py\n@@ -1,2 +1 @@\n-print('hello')\n+print('world')\n"
    with pytest.raises(ValueError):
        apply_patch(safety, "hello.py", diff)


def test_search_finds_code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    safety = Safety(tmp_path)
    write_file(safety, "src/app.py", "def target():\n    return 42\n")
    monkeypatch.setattr("oikentic.tools.search.shutil.which", lambda _name, path=None: None)
    result = search_code(safety, "target")
    assert any("src/app.py:1" in match for match in result["matches"])
    assert result["backend"] == "python"


def test_search_fallback_skips_large_and_binary_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    safety = Safety(tmp_path)
    (tmp_path / "large.txt").write_bytes(b"needle\n" * 200_000)
    (tmp_path / "binary.dat").write_bytes(b"binary\x00needle\n")
    write_file(safety, "small.txt", "needle in text\n")
    monkeypatch.setattr("oikentic.tools.search.shutil.which", lambda _name, path=None: None)

    result = search_code(safety, "needle")

    assert result["matches"] == ["small.txt:1:needle in text"]
    assert result["output_truncated"] is False


def test_search_fallback_skips_binary_with_nul_after_first_kib(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    safety = Safety(tmp_path)
    (tmp_path / "late-binary.dat").write_bytes(b"ordinary text\n" * 100 + b"\x00needle\n")
    monkeypatch.setattr("oikentic.tools.search.shutil.which", lambda _name, path=None: None)

    result = search_code(safety, "needle")

    assert result["matches"] == []
    assert result["backend"] == "python"
    assert result["scanned_bytes"] > 1024


def test_registry_rejects_missing_and_unknown_arguments(tmp_path: Path) -> None:
    registry = ToolRegistry(Safety(tmp_path))
    assert registry.call("write_file", {"path": "x.txt"})["error"].startswith(
        "invalid arguments:"
    )
    assert registry.call("write_file", {
        "path": "x.txt", "content": "x", "extra": 1,
    })["error"].startswith("invalid arguments:")
    assert registry.call("list_files", {"depth": True})["error"].startswith(
        "invalid arguments:"
    )


def test_registry_returns_validation_error_for_non_object_arguments(tmp_path: Path) -> None:
    registry = ToolRegistry(Safety(tmp_path))

    result = registry.call("search_code", None)

    assert result["error"].startswith("invalid arguments:")


def test_registry_has_all_mvp_tools(tmp_path: Path) -> None:
    registry = ToolRegistry(Safety(tmp_path))
    expected = {
        "list_files", "read_file", "write_file", "apply_patch", "search_code",
        "run_command", "run_tests", "git_status", "git_diff", "git_commit", "finish",
    }
    assert {schema["name"] for schema in registry.schemas} == expected


def test_finish_returns_terminal_result(tmp_path: Path) -> None:
    registry = ToolRegistry(Safety(tmp_path))
    assert registry.call("finish", {"summary": "Done"}) == {"finished": True, "summary": "Done"}


def test_apply_patch_supports_multiple_hunks(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    source = "a\nb\nc\nd\ne\nf\ng\nh\n"
    write_file(safety, "multi.txt", source)
    diff = (
        "--- a/multi.txt\n+++ b/multi.txt\n"
        "@@ -2 +2 @@\n-b\n+B\n"
        "@@ -7 +7 @@\n-g\n+G\n"
    )
    apply_patch(safety, "multi.txt", diff, dry_run=True)
    result = apply_patch(safety, "multi.txt", diff, dry_run=False)
    assert result["applied"] is True
    assert read_file(safety, "multi.txt")["content"] == "a\nB\nc\nd\ne\nf\nG\nh"


def test_search_query_is_data_not_a_shell_command(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    write_file(safety, "security.txt", "sudo rm -rf /etc\n")
    result = search_code(safety, "sudo rm -rf /etc")
    assert result["matches"]


def test_rg_search_uses_workspace_paths(tmp_path: Path) -> None:
    import shutil

    safety = Safety(tmp_path)
    if not shutil.which("rg", path=safety.trusted_path):
        pytest.skip("ripgrep is unavailable in trusted system paths")
    write_file(safety, "src/example.py", "needle = 123\n")
    result = search_code(safety, "needle")
    assert any("src/example.py:1" in match for match in result["matches"])
    assert result["backend"] == "ripgrep"


def test_rg_external_preprocessor_is_blocked(tmp_path: Path) -> None:
    from oikentic.safety import SafetyError

    safety = Safety(tmp_path)
    with pytest.raises(SafetyError):
        safety.check_command(["rg", "--pre", "cat /etc/passwd", "needle", "."])


def test_finish_rejects_empty_summary(tmp_path: Path) -> None:
    registry = ToolRegistry(Safety(tmp_path))
    with pytest.raises(ValueError):
        registry.call("finish", {"summary": "  "})


def test_run_command_rejects_file_as_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from oikentic.errors import SafetyError
    from oikentic.tools.shell import run_command

    (tmp_path / "not-a-directory").write_text("file", encoding="utf-8")
    monkeypatch.setattr(
        "oikentic.tools.shell.subprocess.Popen",
        lambda *_args, **_kwargs: pytest.fail("subprocess must not run for a file cwd"),
    )
    with pytest.raises(SafetyError, match="Working directory is not a directory"):
        run_command(Safety(tmp_path), "python --version", cwd="not-a-directory")


def test_gitignore_anchored_and_parent_negation(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    (tmp_path / ".gitignore").write_text(
        "/root_only.txt\nblocked/\n!blocked/keep.txt\n", encoding="utf-8"
    )
    write_file(safety, "root_only.txt", "ignored")
    write_file(safety, "nested/root_only.txt", "visible")
    write_file(safety, "blocked/keep.txt", "still ignored because parent is ignored")
    listing = list_files(safety, depth=5)["files"]
    assert "root_only.txt" not in listing
    assert "nested/root_only.txt" in listing
    assert "blocked/keep.txt" not in listing


def test_apply_patch_preserves_no_final_newline(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    write_file(safety, "plain.txt", "old")
    diff = (
        "--- a/plain.txt\n+++ b/plain.txt\n@@ -1 +1 @@\n"
        "-old\n\\ No newline at end of file\n"
        "+new\n\\ No newline at end of file\n"
    )
    apply_patch(safety, "plain.txt", diff, dry_run=True)
    apply_patch(safety, "plain.txt", diff, dry_run=False)
    assert (tmp_path / "plain.txt").read_bytes() == b"new"


def test_apply_patch_rejects_malformed_second_hunk(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    write_file(safety, "bad.txt", "a\nb\nc\n")
    diff = "@@ -1 +1 @@\n-a\n+A\n@@ malformed\n-b\n+B\n"
    with pytest.raises(ValueError):
        apply_patch(safety, "bad.txt", diff)


def test_apply_patch_rejects_mismatched_file_header(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    write_file(safety, "actual.txt", "old\n")
    diff = "--- a/other.txt\n+++ b/other.txt\n@@ -1 +1 @@\n-old\n+new\n"
    with pytest.raises(ValueError):
        apply_patch(safety, "actual.txt", diff)


def test_apply_patch_rejects_multi_file_diff(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    write_file(safety, "same.txt", "x\ny\n")
    diff = (
        "diff --git a/same.txt b/same.txt\n--- a/same.txt\n+++ b/same.txt\n"
        "@@ -1 +1 @@\n-x\n+X\n"
        "diff --git a/other.txt b/other.txt\n--- a/other.txt\n+++ b/other.txt\n"
        "@@ -1 +1 @@\n-y\n+Y\n"
    )
    with pytest.raises(ValueError):
        apply_patch(safety, "same.txt", diff)


def test_list_files_does_not_expose_ignored_root_paths(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    (tmp_path / ".gitignore").write_text("secret-dir/\n", encoding="utf-8")
    write_file(safety, "secret-dir/private.txt", "private")
    assert list_files(safety, "secret-dir", depth=4)["files"] == []
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git/config").write_text("private config", encoding="utf-8")
    assert list_files(safety, ".git", depth=3)["files"] == []
    (tmp_path / ".ssh").mkdir()
    (tmp_path / ".ssh/id_rsa").write_text("private key", encoding="utf-8")
    all_paths = list_files(safety, ".", depth=3)["files"]
    assert ".ssh/id_rsa" not in all_paths


def test_apply_patch_requires_matching_dry_run_before_write(tmp_path: Path) -> None:
    from oikentic.safety import SafetyError

    safety = Safety(tmp_path)
    write_file(safety, "preview.txt", "before\n")
    diff = "--- a/preview.txt\n+++ b/preview.txt\n@@ -1 +1 @@\n-before\n+after\n"
    with pytest.raises(SafetyError):
        apply_patch(safety, "preview.txt", diff, dry_run=False)
    apply_patch(safety, "preview.txt", diff, dry_run=True)
    write_file(safety, "preview.txt", "changed elsewhere\n")
    with pytest.raises(SafetyError):
        apply_patch(safety, "preview.txt", diff, dry_run=False)


def test_rg_cannot_include_ssh_even_with_explicit_glob(
    tmp_path: Path,
) -> None:
    import shutil

    safety = Safety(tmp_path)
    if not shutil.which("rg", path=safety.trusted_path):
        pytest.skip("ripgrep is unavailable in trusted system paths")
    ssh_dir = tmp_path / ".ssh"
    ssh_dir.mkdir()
    (ssh_dir / "id_rsa").write_text("PRIVATE_KEY_MARKER\n", encoding="utf-8")
    result = search_code(safety, "PRIVATE_KEY_MARKER", glob="**/*")
    assert result["matches"] == []


def test_python_search_fallback_caps_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    safety = Safety(tmp_path)
    write_file(safety, "many.txt", ("needle\n" * 30_000))
    monkeypatch.setattr("oikentic.tools.search.shutil.which", lambda _name, path=None: None)
    monkeypatch.setattr("oikentic.tools.search.MAX_SEARCH_OUTPUT_CHARS", 256)
    result = search_code(safety, "needle")
    assert result["output_truncated"] is True
    assert len("\n".join(result["matches"])) <= 256


def test_run_tests_discovers_tests_subdirectory(tmp_path: Path) -> None:
    from oikentic.tools.tests import run_tests

    safety = Safety(tmp_path, approval=lambda *_: True)
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_sample.py").write_text(
        "def test_sample():\n    assert 2 + 2 == 4\n", encoding="utf-8"
    )
    result = run_tests(safety)
    assert result["exit_code"] == 0
    assert "1 passed" in result["stdout"]


def test_write_file_temp_collision_does_not_delete_existing_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace
    import uuid

    safety = Safety(tmp_path)
    (tmp_path / ".note.txt.oikentic-tmp-fixed").write_text("preserve me", encoding="utf-8")
    monkeypatch.setattr(uuid, "uuid4", lambda: SimpleNamespace(hex="fixed"))
    with pytest.raises(FileExistsError):
        write_file(safety, "note.txt", "new content")
    assert (tmp_path / ".note.txt.oikentic-tmp-fixed").read_text(encoding="utf-8") == "preserve me"
    assert not (tmp_path / "note.txt").exists()


def test_apply_patch_rejects_oversized_diff(tmp_path: Path) -> None:
    safety = Safety(tmp_path)
    write_file(safety, "a.txt", "old\n")
    with pytest.raises(ValueError, match="exceeds 2 MB"):
        apply_patch(safety, "a.txt", "x" * 2_000_001)


