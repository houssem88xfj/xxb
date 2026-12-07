"""Strict single-file UTF-8 unified-diff preview and application."""
from __future__ import annotations

import difflib
import re
from typing import Any

from oikentic.safety import Safety


def apply_patch(
    safety: Safety,
    path: str,
    unified_diff: str,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Validate and apply a single-file unified diff; dry-run is the default."""
    if len(path) > 1024 or "\x00" in unified_diff:
        raise ValueError("مسار أو patch غير صالح / Invalid path or patch content")
    if len(unified_diff.encode("utf-8")) > 2_000_000:
        raise ValueError("حجم patch يتجاوز 2 MB / Patch exceeds 2 MB")
    target = safety.resolve_file_path(path, must_exist=True)
    if not target.is_file() or target.stat().st_size > 2_000_000:
        raise ValueError("المسار ليس ملفاً / Target is not a regular file")
    try:
        original_text = target.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("ملف التعديل ليس نص UTF-8 / Patch target is not UTF-8 text") from exc
    if not dry_run:
        safety.require_patch_preview(target, unified_diff, original_text)
    original_lines = original_text.splitlines(keepends=True)
    diff_lines = unified_diff.splitlines(keepends=True)
    header = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?:.*)?(?:\r?\n)?$")
    hunks: list[tuple[int, int, int, int, list[tuple[str, str, bool]]]] = []
    git_file_pairs: list[tuple[str, str]] = []
    old_file_headers: list[str] = []
    new_file_headers: list[str] = []
    index = 0
    while index < len(diff_lines):
        current_line = diff_lines[index]
        match = header.match(current_line)
        if not match:
            if current_line.startswith("@@"):
                raise ValueError("رأس hunk غير صالح / Malformed unified diff hunk header")
            if current_line.startswith("diff --git "):
                parts = current_line.rstrip("\r\n").split()
                if len(parts) != 4:
                    raise ValueError(
                        "ندعم ترويسة Git البسيطة لملف واحد فقط / "
                        "Only simple single-file Git diff headers are supported"
                    )
                git_file_pairs.append((parts[2], parts[3]))
            elif current_line.startswith("--- "):
                old_file_headers.append(current_line[4:].rstrip("\r\n").split("\t", 1)[0].strip())
            elif current_line.startswith("+++ "):
                new_file_headers.append(current_line[4:].rstrip("\r\n").split("\t", 1)[0].strip())
            allowed_metadata = (
                "--- ", "+++ ", "diff --git ", "index ", "new file mode ",
                "deleted file mode ", "old mode ", "new mode ", "similarity index ",
                "rename from ", "rename to ",
            )
            if current_line.strip() and not current_line.startswith(allowed_metadata):
                raise ValueError(
                    "محتوى غير متوقع خارج hunk / "
                    "Unexpected content outside unified diff hunk"
                )
            index += 1
            continue
        old_start = int(match.group(1))
        old_count = int(match.group(2) or "1")
        new_start = int(match.group(3))
        new_count = int(match.group(4) or "1")
        index += 1
        body: list[tuple[str, str, bool]] = []
        seen_old = 0
        seen_new = 0
        while index < len(diff_lines) and (seen_old < old_count or seen_new < new_count):
            line = diff_lines[index]
            if not line or line[0] not in {" ", "+", "-"}:
                raise ValueError("محتوى hunk غير صالح / Malformed unified diff hunk")
            marker, payload = line[0], line[1:]
            body.append((marker, payload, False))
            if marker in {" ", "-"}:
                seen_old += 1
            if marker in {" ", "+"}:
                seen_new += 1
            index += 1
            if (
                index < len(diff_lines)
                and diff_lines[index].startswith("\\ No newline at end of file")
            ):
                old_marker, old_payload, _ = body[-1]
                body[-1] = (old_marker, old_payload.rstrip("\r\n"), True)
                index += 1
        if seen_old != old_count or seen_new != new_count:
            raise ValueError(
                "عدد أسطر diff لا يطابق الترويسة / "
                "Unified diff line counts do not match hunk header"
            )
        hunks.append((old_start, old_count, new_start, new_count, body))
    if not hunks:
        raise ValueError("Diff غير صالح / Invalid unified diff")
    if len(git_file_pairs) > 1 or len(old_file_headers) > 1 or len(new_file_headers) > 1:
        raise ValueError(
            "التعديلات متعددة الملفات غير مدعومة / "
            "Multi-file patches are not supported"
        )
    if bool(old_file_headers) != bool(new_file_headers):
        raise ValueError(
            "يجب أن يحتوي diff على ترويستي الملف القديم والجديد / "
            "Unified diff needs both file headers"
        )

    expected_target = target.resolve()

    def verify_target_path(diff_path: str) -> None:
        cleaned = diff_path.strip('"')
        if cleaned == "/dev/null":
            raise ValueError(
                "إنشاء أو حذف الملفات عبر apply_patch غير مدعوم / "
                "Creating or deleting files with apply_patch is unsupported"
            )
        if cleaned.startswith(("a/", "b/")):
            cleaned = cleaned[2:]
        resolved_diff_path = safety.resolve_path(cleaned)
        if resolved_diff_path != expected_target:
            raise ValueError(
                "مسار الترويسة لا يطابق الملف الهدف / "
                "Diff header path does not match target path"
            )

    if old_file_headers:
        verify_target_path(old_file_headers[0])
        verify_target_path(new_file_headers[0])
    if git_file_pairs:
        verify_target_path(git_file_pairs[0][0])
        verify_target_path(git_file_pairs[0][1])

    output: list[str] = []
    source_cursor = 0
    for old_start, old_count, new_start, new_count, body in hunks:
        old_index = old_start if old_count == 0 else old_start - 1
        new_index = new_start if new_count == 0 else new_start - 1
        if old_index < source_cursor or old_index > len(original_lines):
            raise ValueError(
                "موضع hunk خارج الملف أو بترتيب خاطئ / "
                "Patch hunk is out of order or outside source file"
            )
        output.extend(original_lines[source_cursor:old_index])
        source_cursor = old_index
        expected_new_index = len(output)
        if new_index != expected_new_index:
            raise ValueError(
                "موضع السطر الجديد غير متسق / "
                "Unified diff new-line location is inconsistent"
            )
        for marker, payload, no_newline in body:
            if marker in {" ", "-"}:
                if source_cursor >= len(original_lines):
                    raise ValueError(
                        "التعديل يشير إلى سطر خارج الملف / "
                        "Patch references a line beyond end of file"
                    )
                actual = original_lines[source_cursor]
                expected = payload if no_newline else payload.rstrip("\r\n")
                compared = actual if no_newline else actual.rstrip("\r\n")
                if compared != expected:
                    raise ValueError(
                        "سياق التعديل لا يطابق محتوى الملف / "
                        "Patch context does not match file content"
                    )
                if marker == " ":
                    output.append(actual)
                source_cursor += 1
            if marker == "+":
                output.append(
                    payload
                    if no_newline or payload.endswith(("\n", "\r"))
                    else payload + "\n"
                )
    output.extend(original_lines[source_cursor:])
    result = "".join(output)
    preview = "".join(difflib.unified_diff(
        original_lines, result.splitlines(keepends=True), fromfile=str(path), tofile=str(path)
    ))
    if dry_run:
        safety.record_patch_preview(target, unified_diff, original_text)
    else:
        if target.is_symlink() or target.read_text(encoding="utf-8") != original_text:
            raise ValueError("تغير الملف بعد المعاينة / Target changed after patch preview")
        from uuid import uuid4
        temporary = target.with_name(f".{target.name}.oikentic-patch-tmp-{uuid4().hex}")
        created = False
        try:
            with temporary.open("x", encoding="utf-8", newline="") as handle:
                created = True
                handle.write(result)
                handle.flush()
                import os
                os.fsync(handle.fileno())
            os.replace(temporary, target)
        finally:
            if created:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
    return {"path": str(path), "dry_run": dry_run, "diff": preview, "applied": not dry_run}

