"""Approval and path policy for pip and npm commands."""
from __future__ import annotations

from pathlib import Path
from urllib.parse import unquote, urlparse
from typing import TYPE_CHECKING, Sequence

from oikentic.npm_policy import _npm_operation, _npm_script_preview
from oikentic.safety import SafetyError

if TYPE_CHECKING:
    from oikentic.safety import Safety


def _validate_local_package_path(
    safety: "Safety", value: str, cwd: Path, *, must_exist: bool = True
) -> None:
    """Resolve a normal path or file URL without allowing local URL escape tricks."""
    raw = value[4:] if value.startswith("git+file:") else value
    parsed = urlparse(raw)
    if parsed.scheme == "file":
        if parsed.netloc not in {"", "localhost"}:
            raise SafetyError(
                "مسارات file ذات مضيف بعيد ممنوعة / Remote-host file URLs are blocked"
            )
        raw = unquote(parsed.path)
        if not raw:
            raise SafetyError("مسار file URL فارغ / Empty file URL path")
    elif parsed.scheme in {"http", "https", "git+https", "git+http"}:
        return
    safety.resolve_file_path(raw, must_exist=must_exist, relative_to=cwd)


def _pip_operation(arguments: Sequence[str]) -> str:
    """Find pip's command after leading global or path-valued options."""
    takes_value = {
        "--target", "--root", "--prefix", "--src", "--cache-dir", "--cache",
        "--dest", "--wheel-dir", "--build", "--report", "--log", "-t", "-d",
        "-e", "--editable", "--userconfig", "--globalconfig", "--python",
        "--config-file", "--cert", "--client-cert", "--requirement", "-r",
        "--constraint", "-c", "--find-links", "-f", "--proxy", "--retries",
        "--timeout", "--exists-action", "--trusted-host", "--use-feature",
        "--use-deprecated", "--progress-bar", "--keyring-provider",
    }
    index = 0
    while index < len(arguments):
        item = arguments[index]
        if item in {"--version", "-V"}:
            return item
        if item in takes_value:
            index += 2
            continue
        if item.startswith("--") and "=" in item:
            index += 1
            continue
        if item.startswith("-"):
            index += 1
            continue
        return item.lower()
    return ""


def check_package_manager(
    safety: "Safety", manager: str, arguments: Sequence[str], cwd: Path
) -> None:
    """Validate paths and require informed approval for every mutating/network operation."""
    if manager not in {"pip", "npm"}:
        raise SafetyError("مدير حزم غير مدعوم / Unsupported package manager")
    if not arguments:
        return
    operation = _npm_operation(arguments) if manager == "npm" else _pip_operation(arguments)

    if manager == "pip":
        if "--python" in arguments or any(item.startswith("--python=") for item in arguments):
            raise SafetyError(
                "تغيير مفسر pip المستهدف ممنوع / Overriding pip's target interpreter is blocked"
            )
        if "--break-system-packages" in arguments:
            raise SafetyError(
                "تجاوز حماية حزم النظام ممنوع / Breaking system package protection is blocked"
            )

    path_options = {
        "--target", "--root", "--prefix", "--src", "--cache-dir", "--cache",
        "--dest", "--wheel-dir", "--build", "--report", "--log", "-t", "-d",
        "-e", "--editable", "--userconfig", "--globalconfig",
    }
    read_path_options = {
        "--config-file", "--cert", "--client-cert", "--requirement", "-r",
        "--constraint", "-c", "--find-links", "-f",
    }
    skip_path_value = False
    pending_read_path = False
    for argument in arguments:
        if skip_path_value:
            safety.resolve_path(argument, relative_to=cwd)
            skip_path_value = False
            continue
        if pending_read_path:
            _validate_local_package_path(safety, argument, cwd)
            pending_read_path = False
            continue
        if argument in path_options:
            skip_path_value = True
            continue
        if manager == "pip" and argument in read_path_options:
            pending_read_path = True
            continue
        matched_option = next(
            (option for option in path_options if argument.startswith(option + "=")), None
        )
        if matched_option is not None:
            safety.resolve_path(argument.split("=", 1)[1], relative_to=cwd)
            continue
        matched_read_option = (
            next(
                (option for option in read_path_options if argument.startswith(option + "=")),
                None,
            ) if manager == "pip" else None
        )
        if matched_read_option is not None:
            _validate_local_package_path(safety, argument.split("=", 1)[1], cwd)
            continue
        if argument.startswith(("file:", "git+file:")):
            _validate_local_package_path(safety, argument, cwd)
            continue
        candidate = Path(argument)
        if (
            candidate.is_absolute()
            or argument.startswith(("./", "../", ".\\", "..\\", "/", "\\"))
            or ".." in candidate.parts
        ):
            safety.resolve_path(argument, relative_to=cwd)
        elif manager == "pip" and (cwd / candidate).exists():
            _validate_local_package_path(safety, argument, cwd)
    if skip_path_value or pending_read_path:
        raise SafetyError("مسار خيار الحزمة مفقود / Missing package path option value")

    if manager == "pip":
        if operation == "uninstall":
            raise SafetyError(
                "pip uninstall ممنوع لأنه قد يحذف حزم بيئة الوكيل / "
                "pip uninstall is blocked because it may remove the agent's runtime packages"
            )
        if operation == "install":
            has_workspace_target = any(
                item in {"--target", "-t", "--prefix", "--root"}
                or item.startswith(("--target=", "--prefix=", "--root="))
                for item in arguments
            )
            if not has_workspace_target and "--user" not in arguments:
                raise SafetyError(
                    "pip install يحتاج --target أو --prefix أو --root داخل مساحة العمل، "
                    "أو --user المعزول / pip install must target the workspace or isolated --user site"
                )

    if manager == "npm" and any(item in {"-g", "--global"} for item in arguments):
        raise SafetyError(
            "التثبيت العام لـ npm ممنوع / Global npm operations are blocked"
        )
    if manager == "npm" and operation in {"link", "unlink"}:
        raise SafetyError(
            "عمليات npm link قد تعدل تثبيت Node العام / "
            "npm link/unlink can mutate global Node installations and are blocked"
        )

    read_only = {
        "pip": {"--version", "-V", "list", "show", "freeze", "check", "debug"},
        "npm": {"--version", "-v", "list", "ls"},
    }
    mutations = {
        "pip": {"install", "uninstall", "download", "wheel"},
        "npm": {"install", "i", "ci", "uninstall", "update", "exec", "dlx"},
    }
    if operation in read_only[manager] or (
        manager == "npm" and operation == "version" and len(arguments) == 1
    ):
        return

    details: dict[str, object] = {
        "manager": manager,
        "argv": [manager, *arguments],
        "may_access_network": operation not in read_only[manager],
    }
    if manager == "npm":
        if operation in {"test", "run", "run-script", "start", "stop", "restart"}:
            approval_type = "project_script_execution"
        elif operation in mutations[manager]:
            approval_type = "package_operation"
        else:
            approval_type = "package_manager_command"
        # npm lifecycle hooks may run for install, pack, publish, version, and other commands.
        details.update(_npm_script_preview(safety, arguments, cwd))
    elif operation in mutations[manager]:
        approval_type = "package_operation"
        if operation == "install" and "--user" in arguments:
            details["install_location"] = "isolated Oikentic command HOME under workspace"
    else:
        approval_type = "package_manager_command"
    if not safety.approve(approval_type, details):
        raise SafetyError(
            "عملية مدير الحزم تتطلب موافقة / Package-manager operation requires approval"
        )
