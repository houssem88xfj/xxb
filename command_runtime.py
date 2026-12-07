"""Trusted executable discovery and subprocess environment construction."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Sequence

from oikentic.errors import SafetyError

if TYPE_CHECKING:
    from oikentic.safety import Safety


def build_trusted_path(workspace_root: Path) -> str:
    """Build a PATH from standard installation directories, never caller PATH."""
    if os.name == "nt":
        system_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
        program_files = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        program_files_x86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        candidates = [
            system_root / "System32", system_root,
            program_files / "nodejs", program_files_x86 / "nodejs",
            program_files / "Git" / "cmd", program_files / "Git" / "bin",
            program_files_x86 / "Git" / "cmd", program_files_x86 / "Git" / "bin",
        ]
    else:
        candidates = [Path("/usr/local/bin"), Path("/usr/bin"), Path("/bin"),
                      Path("/opt/homebrew/bin"), Path("/opt/local/bin")]
    safe: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        try:
            resolved = candidate.resolve(strict=True)
        except OSError:
            continue
        key = os.path.normcase(str(resolved))
        if key in seen or not resolved.is_dir() or resolved.is_relative_to(workspace_root):
            continue
        seen.add(key)
        safe.append(str(resolved))
    return os.pathsep.join(safe)


def resolve_executable(name: str, trusted_path: str, workspace_root: Path) -> str:
    """Resolve a command from pinned system roots or the already-running Python interpreter."""
    normal = Path(name).name.lower()
    if normal in {"python", "python.exe", "python3", "python3.exe"}:
        candidate = Path(sys.executable).resolve()
    else:
        candidate_text = shutil.which(normal, path=trusted_path)
        if candidate_text is None:
            raise SafetyError(
                f"البرنامج غير موجود في مسارات النظام الموثوقة / "
                f"Executable not found in trusted system paths: {normal}"
            )
        candidate = Path(candidate_text).resolve()
    if not candidate.is_file():
        raise SafetyError("الملف التنفيذي غير صالح / Executable is not a file")
    if candidate == Path(sys.executable).resolve():
        return str(candidate)
    if os.name == "nt":
        trusted_roots = [
            Path(os.environ.get("SystemRoot", r"C:\Windows")),
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
        ]
    else:
        trusted_roots = [Path("/usr"), Path("/bin"), Path("/lib"), Path("/opt")]
    for root in trusted_roots:
        if root.exists() and candidate.is_relative_to(root.resolve()):
            if not candidate.is_relative_to(workspace_root):
                return str(candidate)
    raise SafetyError(
        "الملف التنفيذي ليس ضمن جذور النظام الموثوقة / "
        "Executable is outside trusted system roots"
    )


def _resolve_npm_cli(trusted_path: str, workspace_root: Path) -> Path:
    """Resolve npm's JS entry point without invoking a potentially unsafe Windows .cmd shim."""
    npm_cmd = shutil.which("npm.cmd", path=trusted_path)
    if npm_cmd is None:
        raise SafetyError("npm غير موجود في مسارات النظام الموثوقة / npm not found in trusted paths")
    node_root = Path(npm_cmd).resolve().parent
    candidates = [
        node_root / "node_modules" / "npm" / "bin" / "npm-cli.js",
        node_root.parent / "node_modules" / "npm" / "bin" / "npm-cli.js",
    ]
    for candidate in candidates:
        if candidate.is_file():
            resolved = candidate.resolve()
            if not resolved.is_relative_to(workspace_root):
                return resolved
    raise SafetyError("تعذر العثور على npm-cli.js / Could not locate npm-cli.js")


def prepare_command(safety: "Safety", argv: Sequence[str]) -> list[str]:
    """Pin command execution to a resolved executable and isolate Python flags."""
    if not argv:
        raise SafetyError("أمر فارغ / Empty command")
    name = Path(argv[0]).name.lower()
    for suffix in (".exe", ".cmd", ".bat"):
        if name.endswith(suffix):
            name = name[:-len(suffix)]
            break
    if name in {"python", "python3"} or (name.startswith("python3.") and name[8:].isdigit()):
        prepared = [safety.resolve_executable("python"), "-E", "-s", *argv[1:]]
        if len(argv) >= 3 and argv[1:3] == ["-m", "pytest"]:
            prepared.extend(["-o", "addopts="])
        return prepared
    if name in {"pip", "pip3"}:
        return [safety.resolve_executable("python"), "-E", "-s", "-m", "pip", *argv[1:]]
    if name in {"pytest", "py.test"}:
        return [
            safety.resolve_executable("python"), "-E", "-s", "-m", "pytest",
            *argv[1:], "-o", "addopts=",
        ]
    if name == "nodejs":
        name = "node"
    if name == "npm" and os.name == "nt":
        npm_cli = _resolve_npm_cli(safety.trusted_path, safety.root)
        return [safety.resolve_executable("node"), str(npm_cli), *argv[1:]]
    return [safety.resolve_executable(name), *argv[1:]]


def command_environment(safety: "Safety") -> dict[str, str]:
    """Build a minimal child environment with a fresh, private workspace-local HOME."""
    keep_exact = {
        "LANG", "LC_ALL", "LC_CTYPE", "LC_MESSAGES", "TERM", "TZ",
        "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "SYSTEMDRIVE",
        "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS", "OS",
    }
    env = {
        key: value for key, value in os.environ.items()
        if key.upper() in keep_exact or key.upper().startswith("LC_")
    }
    env["PATH"] = safety.trusted_path
    # Do not import arbitrary globally-installed pytest plugins or inherit CLI args.
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    env["PYTEST_ADDOPTS"] = ""
    env["PYTEST_PLUGINS"] = ""
    metadata = safety.root / ".oikentic"
    if metadata.is_symlink():
        raise SafetyError(
            "مجلد Oikentic الداخلي رابط رمزي / Oikentic metadata directory cannot be a symlink"
        )
    metadata.mkdir(mode=0o700, parents=True, exist_ok=True)
    if metadata.is_symlink() or not metadata.is_dir():
        raise SafetyError("مجلد Oikentic الداخلي غير آمن / Oikentic metadata directory is unsafe")
    if os.name != "nt":
        metadata_stat = metadata.stat()
        if metadata_stat.st_uid != os.getuid():
            raise SafetyError("مالك مجلد Oikentic غير متوقع / Unexpected Oikentic directory owner")
        os.chmod(metadata, 0o700)
        if metadata.stat().st_mode & 0o077:
            raise SafetyError("صلاحيات مجلد Oikentic غير آمنة / Oikentic directory permissions are unsafe")

    if safety.command_home is None:
        from uuid import uuid4

        home = metadata / f"command-home-{uuid4().hex}"
        home.mkdir(mode=0o700)
        safety.command_home = home
    command_home = safety.command_home
    if command_home.is_symlink():
        raise SafetyError("مجلد HOME الداخلي رابط رمزي / Isolated command HOME cannot be a symlink")
    try:
        command_home.resolve().relative_to(safety.root)
    except ValueError as exc:
        raise SafetyError("مجلد HOME خارج مساحة العمل / Isolated command HOME escaped workspace") from exc

    temp_dir = command_home / "tmp"
    config_dir = command_home / ".config"
    cache_dir = command_home / ".cache"
    for directory in (temp_dir, config_dir, cache_dir):
        if directory.is_symlink():
            raise SafetyError("مجلد فرعي في HOME رابط رمزي / Isolated HOME subdirectory cannot be a symlink")
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if directory.is_symlink() or not directory.is_dir():
            raise SafetyError("مجلد فرعي في HOME غير آمن / Isolated HOME subdirectory is unsafe")
        try:
            directory.resolve().relative_to(safety.root)
        except ValueError as exc:
            raise SafetyError("مجلد مؤقت خارج مساحة العمل / Temporary directory escaped workspace") from exc

    env["HOME"] = str(command_home)
    env["USERPROFILE"] = str(command_home)
    env["TMPDIR"] = str(temp_dir)
    env["TEMP"] = str(temp_dir)
    env["TMP"] = str(temp_dir)
    env["XDG_CONFIG_HOME"] = str(config_dir)
    env["XDG_CACHE_HOME"] = str(cache_dir)
    return env

