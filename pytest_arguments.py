"""Fail-closed parsing of supported pytest command-line options."""
from __future__ import annotations

from typing import Sequence

from oikentic.errors import SafetyError


_PYTEST_PATH_VALUE_OPTIONS = {
    "-c", "--confcutdir", "--rootdir", "--basetemp", "--junitxml",
    "--junit-xml", "--log-file", "--ignore", "--ignore-glob",
}
_PYTEST_TEXT_VALUE_OPTIONS = {
    "-k", "-m", "--maxfail", "--tb", "--capture", "--color",
    "--code-highlight", "--import-mode", "--durations", "--durations-min",
    "-r", "--reportchars",
}
_PYTEST_FLAG_OPTIONS = {
    "-q", "-v", "-x", "-s", "--quiet", "--verbose", "--exitfirst",
    "--disable-warnings", "--strict-config", "--strict-markers", "--no-header",
    "--no-summary", "--showlocals", "--full-trace", "--collect-only",
    "--continue-on-collection-errors", "--failed-first", "--new-first",
    "--last-failed", "--stepwise", "--stepwise-skip", "--setup-show",
    "--setup-only", "--fixtures", "--fixtures-per-test", "--markers",
    "--no-fold-skipped",
}


def parse_pytest_arguments(arguments: Sequence[str]) -> tuple[list[str], list[tuple[str, str]]]:
    """Separate test targets and option paths without mistaking -k/-m values for paths.

    Collection overrides are refused because they can make an inventory based on the
    conventional test filenames incomplete. Unknown options also fail closed rather than
    silently weakening the approval preview.
    """
    targets: list[str] = []
    path_values: list[tuple[str, str]] = []
    index = 0
    after_separator = False
    while index < len(arguments):
        argument = arguments[index]
        if after_separator:
            targets.append(argument)
            index += 1
            continue
        if argument == "--":
            after_separator = True
            index += 1
            continue
        if argument in {"-o", "--override-ini"} or argument.startswith("--override-ini="):
            raise SafetyError(
                "تغيير إعدادات جمع الاختبارات عبر سطر الأوامر ممنوع / "
                "Pytest collection overrides are blocked"
            )
        if argument in _PYTEST_PATH_VALUE_OPTIONS:
            if index + 1 >= len(arguments):
                raise SafetyError(f"قيمة مسار pytest مفقودة / Missing path value for {argument}")
            path_values.append((argument, arguments[index + 1]))
            index += 2
            continue
        if argument in _PYTEST_TEXT_VALUE_OPTIONS:
            if index + 1 >= len(arguments):
                raise SafetyError(f"قيمة خيار pytest مفقودة / Missing value for {argument}")
            index += 2
            continue
        inline_prefix = next(
            (prefix for prefix in _PYTEST_PATH_VALUE_OPTIONS if argument.startswith(prefix + "=")),
            None,
        )
        if inline_prefix is not None:
            value = argument.split("=", 1)[1]
            path_values.append((inline_prefix, value))
            index += 1
            continue
        if argument in _PYTEST_FLAG_OPTIONS or argument in {"-vv", "-vvv", "-qq"}:
            index += 1
            continue
        if argument.startswith("-"):
            raise SafetyError(
                f"خيار pytest غير مدعوم للمراجعة الآمنة / Unsupported pytest option: {argument}"
            )
        targets.append(argument)
        index += 1
    return targets, path_values

