"""Validated configuration loading for Oikentic Agent."""
from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml

from oikentic.features import DEFAULT_FEATURE_FLAGS


class _UniqueKeySafeLoader(yaml.SafeLoader):
    """Safe YAML loader that rejects duplicate keys at every mapping depth."""


def _construct_unique_mapping(
    loader: _UniqueKeySafeLoader, node: yaml.MappingNode, deep: bool = False
) -> dict[Any, Any]:
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        try:
            duplicate = key in mapping
        except TypeError as exc:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping", node.start_mark,
                "found an unhashable mapping key", key_node.start_mark,
            ) from exc
        if duplicate:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping", node.start_mark,
                f"duplicate key {key!r}", key_node.start_mark,
            )
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueKeySafeLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_unique_mapping
)


class ConfigError(ValueError):
    """Raised when the user configuration is invalid or unsafe."""


DEFAULT_ALLOW_COMMANDS = {
    "pytest", "python", "pip", "npm", "node", "ls", "cat", "rg", "git",
}
DEFAULT_REQUIRE_APPROVAL = {
    "git_commit", "unknown_command",
    "project_code_execution", "project_script_execution", "package_operation",
    "package_manager_command", "python_module_execution",
}


@dataclass(slots=True)
class AgentConfig:
    """Runtime settings; paths are normalized to absolute paths during loading."""

    model: str = "qwen2.5-coder:7b"
    base_url: str = "http://localhost:11434/v1"
    api_key: str = "ollama"
    temperature: float = 0.2
    max_steps: int = 15
    max_context_tokens: int = 8000
    command_timeout: int = 60
    request_timeout: int = 120
    workspace_root: Path = Path(".")
    allow_commands: set[str] = field(default_factory=lambda: set(DEFAULT_ALLOW_COMMANDS))
    require_approval: set[str] = field(default_factory=lambda: set(DEFAULT_REQUIRE_APPROVAL))
    log_dir: Path = Path(".oikentic/logs")
    allow_remote_base_url: bool = False
    feature_flags: dict[str, bool] = field(default_factory=lambda: DEFAULT_FEATURE_FLAGS.copy())
    max_tool_output_chars: int = 20_000
    pro: bool = False

    def public_dict(self) -> dict[str, Any]:
        """Return serializable settings with credentials redacted."""
        data = asdict(self)
        data["api_key"] = "***" if self.api_key else ""
        data["workspace_root"] = str(self.workspace_root)
        data["log_dir"] = str(self.log_dir)
        data["allow_commands"] = sorted(self.allow_commands)
        data["require_approval"] = sorted(self.require_approval)
        return data


def _is_loopback_host(host: str | None) -> bool:
    if host is None:
        return False
    import ipaddress

    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _validate_base_url(base_url: str, allow_remote: bool) -> None:
    if (
        base_url != base_url.strip()
        or any(character.isspace() or ord(character) < 0x20 for character in base_url)
        or "\\" in base_url
    ):
        raise ConfigError("عنوان API يحتوي محارف غير صالحة / API base URL contains invalid characters")
    parsed = urlparse(base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ConfigError("عنوان API غير صالح / Invalid API base URL")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ConfigError("عنوان API يحتوي مكونات ممنوعة / API URL contains forbidden components")
    try:
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            raise ConfigError("منفذ API خارج النطاق / API port is outside the valid range")
    except ValueError as exc:
        raise ConfigError("منفذ API غير صالح / Invalid API port") from exc
    if not _is_loopback_host(parsed.hostname):
        if not allow_remote:
            raise ConfigError(
                "الاتصال البعيد معطل افتراضياً؛ فعّل allow_remote_base_url صراحةً / "
                "Remote endpoints are disabled by default; explicitly enable allow_remote_base_url"
            )
        if parsed.scheme != "https":
            raise ConfigError("الاتصال البعيد يتطلب HTTPS / Remote endpoints require HTTPS")


def _as_string_set(value: Any, field_name: str) -> set[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ConfigError(f"{field_name} يجب أن تكون قائمة نصوص / {field_name} must be a list of strings")
    return {item.strip() for item in value if item.strip()}


def load_config(
    config_path: str | Path | None = None,
    *,
    workspace_override: str | Path | None = None,
) -> AgentConfig:
    """Load YAML then apply OIKENTIC_* environment overrides and validate values."""
    path = Path(config_path).expanduser().resolve() if config_path else Path.cwd() / "config.yaml"
    raw: dict[str, Any] = {}
    if path.is_file():
        try:
            if path.stat().st_size > 1_000_000:
                raise ConfigError("ملف الإعدادات كبير جداً / Configuration file exceeds 1 MB")
            loaded = yaml.load(path.read_text(encoding="utf-8"), Loader=_UniqueKeySafeLoader) or {}
        except (OSError, yaml.YAMLError) as exc:
            raise ConfigError(f"تعذر قراءة الإعدادات / Cannot read configuration: {exc}") from exc
        if not isinstance(loaded, dict):
            raise ConfigError("ملف الإعدادات يجب أن يحتوي كائناً / Configuration must be a YAML mapping")
        raw = dict(loaded)

    env_map = {
        "model": "OIKENTIC_MODEL", "base_url": "OIKENTIC_BASE_URL",
        "api_key": "OIKENTIC_API_KEY", "temperature": "OIKENTIC_TEMPERATURE",
        "max_steps": "OIKENTIC_MAX_STEPS", "max_context_tokens": "OIKENTIC_MAX_CONTEXT_TOKENS",
        "command_timeout": "OIKENTIC_COMMAND_TIMEOUT", "request_timeout": "OIKENTIC_REQUEST_TIMEOUT",
        "workspace_root": "OIKENTIC_WORKSPACE", "log_dir": "OIKENTIC_LOG_DIR",
    }
    converters = {
        "temperature": float, "max_steps": int, "max_context_tokens": int,
        "command_timeout": int, "request_timeout": int,
    }
    workspace_from_env = "OIKENTIC_WORKSPACE" in os.environ
    for key, env_name in env_map.items():
        if env_name in os.environ:
            try:
                raw[key] = converters[key](os.environ[env_name]) if key in converters else os.environ[env_name]
            except ValueError as exc:
                raise ConfigError(f"قيمة بيئة غير صالحة {env_name} / Invalid environment value {env_name}") from exc
    def env_bool(name: str) -> bool | None:
        if name not in os.environ:
            return None
        value = os.environ[name].strip().lower()
        if value in {"1", "true", "yes"}:
            return True
        if value in {"0", "false", "no"}:
            return False
        raise ConfigError(f"قيمة منطقية غير صالحة {name} / Invalid boolean environment value {name}")

    pro_override = env_bool("OIKENTIC_PRO")
    if pro_override is not None:
        raw["pro"] = pro_override
    remote_override = env_bool("OIKENTIC_ALLOW_REMOTE_BASE_URL")
    if remote_override is not None:
        raw["allow_remote_base_url"] = remote_override
    feature_overrides = {
        "project_memory": env_bool("OIKENTIC_PROJECT_MEMORY"),
        "multi_step_plan_review": env_bool("OIKENTIC_REVIEW_EVERY_STEP"),
        "repo_map_ast": env_bool("OIKENTIC_REPO_MAP_AST"),
        "task_templates": env_bool("OIKENTIC_TASK_TEMPLATES"),
    }
    if any(value is not None for value in feature_overrides.values()):
        raw.setdefault("feature_flags", {})
        if not isinstance(raw["feature_flags"], dict):
            raise ConfigError("feature_flags يجب أن تكون كائناً / feature_flags must be a mapping")
        for feature, value in feature_overrides.items():
            if value is not None:
                raw["feature_flags"][feature] = value

    workspace_value = workspace_override if workspace_override is not None else raw.get("workspace_root", ".")
    if not isinstance(workspace_value, (str, os.PathLike)):
        raise ConfigError("workspace_root يجب أن يكون مساراً نصياً / workspace_root must be a path string")
    if len(str(workspace_value)) > 4096:
        raise ConfigError("مسار مساحة العمل طويل جداً / Workspace path is too long")
    workspace = Path(workspace_value).expanduser()
    if not workspace.is_absolute():
        anchor = (
            Path.cwd()
            if workspace_override is not None or workspace_from_env or config_path is None
            else path.parent
        )
        workspace = anchor / workspace
    workspace = workspace.resolve()

    allowed_keys = {field_name for field_name in AgentConfig.__dataclass_fields__}
    unknown_keys = set(raw) - allowed_keys
    if unknown_keys:
        raise ConfigError(f"إعدادات غير معروفة / Unknown configuration keys: {', '.join(sorted(unknown_keys))}")

    config = AgentConfig()
    for key, value in raw.items():
        if key in {"allow_commands", "require_approval"}:
            setattr(config, key, _as_string_set(value, key))
        elif key in {"workspace_root", "log_dir"}:
            continue
        else:
            setattr(config, key, value)
    forbidden_workspace_parts = {
        ".ssh", ".aws", ".azure", ".kube", ".gnupg", ".git", ".oikentic",
    }
    if workspace == Path("/") or Path("/etc").resolve() in workspace.parents or any(
        part.lower() in forbidden_workspace_parts for part in workspace.parts
    ):
        raise ConfigError("جذر مساحة العمل غير مسموح / Workspace root is not allowed")
    config.workspace_root = workspace
    log_raw = raw.get("log_dir", ".oikentic/logs")
    if not isinstance(log_raw, (str, os.PathLike)):
        raise ConfigError("log_dir يجب أن يكون مساراً نصياً / log_dir must be a path string")
    if len(str(log_raw)) > 4096:
        raise ConfigError("مسار السجل طويل جداً / Log directory path is too long")
    log_value = Path(log_raw).expanduser()
    config.log_dir = ((workspace / log_value) if not log_value.is_absolute() else log_value).resolve()
    try:
        config.log_dir.relative_to(workspace)
    except ValueError as exc:
        raise ConfigError("مجلد السجل يجب أن يكون داخل مساحة العمل / Log directory must be inside workspace") from exc

    if not isinstance(config.model, str) or not config.model.strip() or len(config.model) > 256:
        raise ConfigError("اسم النموذج مطلوب ويجب ألا يتجاوز 256 محرفاً / Model name is required and must be at most 256 characters")
    config.model = config.model.strip()
    if not isinstance(config.base_url, str) or len(config.base_url) > 2048:
        raise ConfigError("base_url يجب أن يكون نصاً لا يتجاوز 2048 محرفاً / base_url must be a string of at most 2048 characters")
    if not isinstance(config.api_key, str) or len(config.api_key) > 8192:
        raise ConfigError("api_key يجب أن يكون نصاً لا يتجاوز 8192 محرفاً / api_key must be a string of at most 8192 characters")
    if config.api_key and any(not 0x21 <= ord(character) <= 0x7E for character in config.api_key):
        raise ConfigError("api_key يحتوي محارف HTTP غير صالحة / api_key contains invalid HTTP header characters")
    if isinstance(config.temperature, bool) or not isinstance(config.temperature, (int, float)) or not 0 <= float(config.temperature) <= 2:
        raise ConfigError("temperature يجب أن تكون بين 0 و2 / temperature must be between 0 and 2")
    for name, value, minimum, maximum in (
        ("max_steps", config.max_steps, 1, 100),
        ("max_context_tokens", config.max_context_tokens, 1024, 128_000),
        ("command_timeout", config.command_timeout, 1, 3600),
        ("request_timeout", config.request_timeout, 1, 1800),
        ("max_tool_output_chars", config.max_tool_output_chars, 1000, 200_000),
    ):
        if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
            raise ConfigError(f"{name} خارج النطاق / {name} is outside the allowed range")
    if not isinstance(config.allow_remote_base_url, bool) or not isinstance(config.pro, bool):
        raise ConfigError("إعداد منطقي غير صالح / Invalid boolean configuration")
    if not isinstance(config.feature_flags, dict):
        raise ConfigError("feature_flags يجب أن تكون كائناً / feature_flags must be a mapping")
    unknown_features = set(config.feature_flags) - set(DEFAULT_FEATURE_FLAGS)
    if unknown_features or not all(isinstance(flag, bool) for flag in config.feature_flags.values()):
        raise ConfigError("أعلام الميزات غير صالحة / Invalid feature flags")
    config.feature_flags = {**DEFAULT_FEATURE_FLAGS, **config.feature_flags}
    _validate_base_url(config.base_url, config.allow_remote_base_url)
    if not isinstance(config.require_approval, set) or not all(isinstance(item, str) for item in config.require_approval):
        raise ConfigError("require_approval يجب أن تكون قائمة نصوص / require_approval must be a list of strings")
    mandatory_approvals = {
        "unknown_command", "git_commit", "project_code_execution",
        "project_script_execution", "package_operation", "package_manager_command",
        "python_module_execution",
    }
    missing_approvals = mandatory_approvals - config.require_approval
    if missing_approvals:
        raise ConfigError(
            "لا يمكن تعطيل موافقات الأمان الإلزامية / "
            f"Mandatory safety approvals cannot be disabled: {', '.join(sorted(missing_approvals))}"
        )
    if not config.allow_commands <= DEFAULT_ALLOW_COMMANDS:
        raise ConfigError("allow_commands يحتوي أسماء غير مدعومة / allow_commands contains unsupported tools")
    return config
