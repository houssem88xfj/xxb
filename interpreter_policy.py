"""Validation for interpreter execution and project code approval."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import TYPE_CHECKING, Sequence, cast

from oikentic.execution_review import review_pytest_scope, review_script
from oikentic.pytest_arguments import parse_pytest_arguments
from oikentic.package_policy import check_package_manager
from oikentic.safety import SafetyError

if TYPE_CHECKING:
    from oikentic.safety import Safety


def check_pytest_paths(
    safety: "Safety", arguments: Sequence[str], cwd: Path
) -> None:
    """Validate every parsed pytest path option without mistaking filter values for paths."""
    targets, path_values = parse_pytest_arguments(arguments)
    for target in targets:
        selected_path = target.split("::", 1)[0]
        if selected_path:
            safety.resolve_file_path(selected_path, relative_to=cwd)
    for _option, value in path_values:
        safety.resolve_path(value, relative_to=cwd)



def validate_pytest_plugin_options(arguments: Sequence[str]) -> None:
    """Block explicit plugin imports and pyargs, which execute arbitrary imports."""
    if any(
        argument == "-p" or argument.startswith("-p")
        or argument == "--pyargs" or argument.startswith("--pyargs=")
        for argument in arguments
    ):
        raise SafetyError(
            "تحميل pytest plugins أو pyargs غير مسموح / "
            "Explicit pytest plugin loading and --pyargs are blocked"
        )

def check_interpreter_command(
    safety: "Safety", executable: str, argv: Sequence[str], cwd: Path
) -> None:
    """Validate Python/Node invocation and require approval for project code."""
    # Never expose interactive REPLs or unapproved inline code execution.
    if executable == "python" and len(argv) == 1:
        raise SafetyError("وضع Python التفاعلي محظور / Interactive Python is blocked")
    if executable == "node" and len(argv) == 1:
        raise SafetyError("وضع Node التفاعلي محظور / Interactive Node is blocked")
    if executable == "python" and len(argv) > 1:
        if argv[1] == "-c":
            if len(argv) < 3 or not argv[2]:
                raise SafetyError("كود Python inline فارغ / Inline Python code is empty")
            inline_code = argv[2]
            if not safety.approve(
                "python_inline_execution",
                {
                    "code": inline_code,
                    "sha256": hashlib.sha256(inline_code.encode("utf-8")).hexdigest(),
                    "review_warning": "This code executes with the user's permissions.",
                },
            ):
                raise SafetyError(
                    "تنفيذ كود Python inline يحتاج موافقة / "
                    "Inline Python execution requires explicit approval"
                )
        elif argv[1] in {"-", "-C"}:
            raise SafetyError("تنفيذ كود Python من stdin محظور / Python stdin execution is blocked")
        elif argv[1] in {"--version", "-V"}:
            if len(argv) != 2:
                raise SafetyError(
                    "خيارات Python الإضافية غير مسموحة / Additional Python flags are blocked"
                )
        elif argv[1] == "-m":
            if len(argv) >= 3 and argv[2] == "pytest":
                validate_pytest_plugin_options(argv[3:])
                check_pytest_paths(safety, argv[3:], cwd)
                review = review_pytest_scope(safety, cwd, argv[3:])
                if not safety.approve("project_code_execution", review):
                    raise SafetyError(
                        "تشغيل اختبارات المشروع يحتاج موافقة / "
                        "Running project tests requires explicit approval"
                    )
                safety.record_execution_review(cast(list[dict[str, str]], review["reviewed_sources"]))
            elif len(argv) >= 3 and argv[2] == "pip":
                check_package_manager(safety, "pip", argv[3:], cwd)
            elif not safety.approve("python_module_execution", {"argv": argv}):
                raise SafetyError(
                    "تشغيل وحدة Python يحتاج موافقة / Python module execution requires approval"
                )
        elif argv[1].startswith("-"):
            raise SafetyError("خيارات Python غير مسموحة / Python interpreter flags are blocked")
        else:
            safety.resolve_file_path(argv[1], must_exist=True, relative_to=cwd)
            review = review_script(safety, argv[1], cwd, "python_script")
            review["argv"] = list(argv)
            if not safety.approve("project_code_execution", review):
                raise SafetyError(
                    "تشغيل سكربت المشروع يحتاج موافقة / "
                    "Running a project Python script requires explicit approval"
                )
            safety.record_execution_review(cast(list[dict[str, str]], review["reviewed_sources"]))
    if executable == "node" and len(argv) > 1:
        if argv[1] in {"--version", "-v"}:
            if len(argv) != 2:
                raise SafetyError(
                    "خيارات Node الإضافية غير مسموحة / Additional Node flags are blocked"
                )
        elif argv[1] in {"-p", "--print", "-e", "--eval"}:
            raise SafetyError("خيارات Node غير مسموحة / Node evaluation flags are blocked")
        elif argv[1].startswith("-"):
            raise SafetyError("خيارات Node غير مسموحة / Node interpreter flags are blocked")
        else:
            safety.resolve_file_path(argv[1], must_exist=True, relative_to=cwd)
            review = review_script(safety, argv[1], cwd, "node_script")
            review["argv"] = list(argv)
            if not safety.approve("project_code_execution", review):
                raise SafetyError(
                    "تشغيل سكربت Node يحتاج موافقة / "
                    "Running a project Node script requires explicit approval"
                )
            safety.record_execution_review(cast(list[dict[str, str]], review["reviewed_sources"]))
    if executable in {"pip", "npm"} and len(argv) > 1:
        check_package_manager(safety, executable, argv[1:], cwd)

