"""Command-line interface for local Oikentic coding-agent workflows."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

import yaml

from oikentic import __version__
from oikentic.config import AgentConfig, ConfigError, load_config
from oikentic.context import ContextBuilder
from oikentic.llm import LLMClient, LLMError, OpenAICompatibleClient
from oikentic.logger import StepLogger
from oikentic.loop import AgentLoop
from oikentic.planner import PlanningError
from oikentic.safety import Safety, SafetyError
from oikentic.tools import ToolRegistry
from oikentic.templates import apply_template, list_templates


def _confirm(operation: str, details: dict[str, object]) -> bool:
    """Interactive fail-closed approval prompt for privileged project actions."""
    print(f"\nموافقة مطلوبة / Approval required: {operation}")
    rendered = json.dumps(details, ensure_ascii=False, indent=2, default=str)
    if operation == "git_commit":
        # Never approve a commit based on a truncated preview.
        if len(rendered) > 200_000:
            print("المعاينة أكبر من الحد الآمن؛ تم رفض commit / Commit preview too large; refused")
            return False
        print(rendered)
    else:
        if len(rendered) > 12_000:
            print(
                "معاينة الموافقة تتجاوز الحد الآمن؛ تم الرفض / "
                "Approval preview exceeds the complete-review limit; refused"
            )
            return False
        print(rendered)
    answer = input("موافقة؟ (y/N): ").strip().lower()
    return answer in {"y", "yes"}


def _review_action(details: dict[str, Any]) -> bool:
    """Require an exact human approval for every planned tool action."""
    rendered = json.dumps(details, ensure_ascii=False, indent=2, default=str)
    print("\nمراجعة خطوة الخطة / Review planned step")
    if len(rendered) > 20_000:
        print("المعاينة كبيرة ولا يمكن مراجعتها بالكامل؛ تم الرفض / Preview too large; refused")
        return False
    print(rendered)
    return input("تنفيذ هذه الخطوة؟ (y/N): ").strip().lower() in {"y", "yes"}


def _build_agent(config: AgentConfig) -> tuple[AgentLoop, LLMClient]:
    """Construct one local agent run; HTTP is limited to the configured model endpoint."""
    def approval(operation: str, details: dict[str, object]) -> bool:
        if operation not in config.require_approval:
            print(f"موافقة غير معروفة، تم الرفض / Unknown approval operation: {operation}")
            return False
        return _confirm(operation, details)

    safety = Safety(config.workspace_root, allow_commands=config.allow_commands,
                    approval=approval, command_timeout=config.command_timeout)
    client = LLMClient(config.base_url, config.model, config.api_key,
                       timeout=config.request_timeout, temperature=config.temperature)
    context = ContextBuilder(safety, max_tokens=config.max_context_tokens)
    logger = StepLogger(config.log_dir)
    reviewer = _review_action if config.feature_flags.get("multi_step_plan_review", False) else None
    agent = AgentLoop(client, ToolRegistry(safety), safety, context, logger,
                      max_steps=config.max_steps, review_action=reviewer)
    return agent, client


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, default=str))


def _command_run(args: argparse.Namespace) -> int:
    config = load_config(args.config, workspace_override=args.workspace)
    if args.template and not config.feature_flags.get("task_templates", False):
        raise ConfigError("قوالب المهام معطلة في الإعدادات / Task templates are disabled in configuration")
    task = apply_template(args.template, args.task, pro=config.pro)
    agent, client = _build_agent(config)
    try:
        result = agent.run(task)
        _print_json(result)
        return 0 if result["ok"] else 1
    finally:
        client.close()


def _command_chat(args: argparse.Namespace) -> int:
    config = load_config(args.config, workspace_override=args.workspace)
    conversation: list[dict[str, str]] = []
    print("Oikentic Agent chat. اكتب exit أو quit للخروج.")
    try:
        while True:
            try:
                task = input("\nYou> ").strip()
            except EOFError:
                break
            if task.lower() in {"exit", "quit"}:
                break
            if not task:
                continue
            agent, client = _build_agent(config)
            try:
                result = agent.run(task, conversation_history=conversation)
                print(f"\nOikentic [{result['status']}]> {result['summary']}")
                conversation.extend([
                    {"role": "user", "content": task},
                    {"role": "assistant", "content": str(result["summary"])},
                ])
                conversation = conversation[-12:]
            finally:
                client.close()
    except KeyboardInterrupt:
        print("\nتم إيقاف المحادثة / Chat interrupted")
    return 0


def _command_config_show(args: argparse.Namespace) -> int:
    config = load_config(args.config, workspace_override=args.workspace)
    print(yaml.safe_dump(config.public_dict(), allow_unicode=True, sort_keys=False))
    return 0


def _command_doctor(args: argparse.Namespace) -> int:
    config = load_config(args.config, workspace_override=args.workspace)
    safety = Safety(config.workspace_root, allow_commands=config.allow_commands,
                    command_timeout=config.command_timeout)
    checks: list[dict[str, Any]] = []
    checks.append({"name": "workspace", "ok": config.workspace_root.is_dir(),
                   "detail": str(config.workspace_root)})
    checks.append({"name": "ripgrep", "ok": True,
                   "available": bool(shutil.which("rg", path=safety.trusted_path)),
                   "required": False, "detail": "optional; Python fallback is available"})
    checks.append({"name": "git", "ok": True,
                   "available": bool(shutil.which("git", path=safety.trusted_path)),
                   "required": False, "detail": "optional"})
    client = OpenAICompatibleClient(config)
    try:
        models = client.list_models()
        found = config.model in models
        checks.append({"name": "ollama_api", "ok": True, "detail": config.base_url})
        checks.append({"name": "model", "ok": found, "detail": config.model,
                       "available_models": models[:30]})
    except LLMError as exc:
        checks.append({"name": "ollama_api", "ok": False, "detail": str(exc)})
        checks.append({"name": "model", "ok": False, "detail": "not checked"})
    finally:
        client.close()
    _print_json({"ok": all(bool(item["ok"]) for item in checks), "checks": checks})
    return 0 if all(bool(item["ok"]) for item in checks if item.get("required", True)) else 1



def _command_init(args: argparse.Namespace) -> int:
    """Create a restrictive starter config without overwriting an existing file."""
    raw_target = Path(args.path).expanduser()
    if len(str(raw_target)) > 4096 or "\x00" in str(raw_target):
        raise ConfigError("مسار الإعدادات غير صالح / Invalid configuration path")
    if ".." in raw_target.parts or raw_target.name in {"", ".", ".."}:
        raise ConfigError("مسار الإعدادات يحتوي انتقالاً غير مسموح / Config path traversal is not allowed")
    cursor = Path(raw_target.anchor) if raw_target.is_absolute() else Path.cwd()
    parent_parts = raw_target.parts[1:] if raw_target.is_absolute() else raw_target.parts
    for part in parent_parts[:-1]:
        if part in {"", "."}:
            continue
        cursor = cursor / part
        if cursor.is_symlink():
            raise ConfigError("مسار الإعدادات يحتوي رابطاً رمزياً / Config path cannot contain symlinks")
        if cursor.exists() and not cursor.is_dir():
            raise ConfigError("جزء مسار الإعدادات ليس مجلداً / Config path component is not a directory")
        cursor.mkdir(mode=0o700, exist_ok=True)
    target = cursor / raw_target.name
    if target.is_symlink():
        raise ConfigError("ملف الإعدادات رابط رمزي / Config file cannot be a symlink")
    config_text = """# Oikentic Agent configuration. Keep credentials out of version control.
model: qwen2.5-coder:7b
base_url: http://localhost:11434/v1
api_key: ollama
temperature: 0.2
max_steps: 15
max_context_tokens: 8000
command_timeout: 60
request_timeout: 120
workspace_root: .
log_dir: .oikentic/logs
allow_remote_base_url: false
max_tool_output_chars: 20000
pro: false
allow_commands: [pytest, python, pip, npm, node, ls, cat, rg, git]
require_approval: [git_commit, unknown_command, project_code_execution, project_script_execution, package_operation, package_manager_command, python_module_execution]
feature_flags:
  repo_map_ast: true
  task_templates: true
  multi_step_plan_review: false
  project_memory: false
"""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(target, flags, 0o600)
    try:
        data = config_text.encode("utf-8")
        view = memoryview(data)
        while view:
            written = os.write(descriptor, view)
            if written <= 0:
                raise OSError("Could not write starter configuration")
            view = view[written:]
        os.fsync(descriptor)
    except Exception:
        os.close(descriptor)
        target.unlink(missing_ok=True)
        raise
    else:
        os.close(descriptor)
    print(f"تم إنشاء الإعدادات / Created configuration: {target}")
    return 0


def _command_templates_list(args: argparse.Namespace) -> int:
    """Show templates available under the current Pro configuration."""
    config = load_config(getattr(args, "config", None))
    _print_json([
        {"name": template.name, "description": template.description}
        for template in list_templates(pro=config.pro)
    ])
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI parser with the documented public commands."""
    parser = argparse.ArgumentParser(prog="oikentic", description="Local-first Oikentic coding agent")
    parser.add_argument("--version", action="version", version=f"Oikentic Agent {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="Run one coding task")
    run_parser.add_argument("task", help="Task in Arabic or English")
    run_parser.add_argument("--config", default=None)
    run_parser.add_argument("--workspace", default=None)
    run_parser.add_argument("--template", choices=[item.name for item in list_templates(pro=True)])
    run_parser.set_defaults(handler=_command_run)

    chat_parser = subparsers.add_parser("chat", help="Start an interactive coding session")
    chat_parser.add_argument("--config", default=None)
    chat_parser.add_argument("--workspace", default=None)
    chat_parser.set_defaults(handler=_command_chat)

    config_parser = subparsers.add_parser("config", help="Inspect configuration")
    config_sub = config_parser.add_subparsers(dest="config_action", required=True)
    show_parser = config_sub.add_parser("show", help="Show effective configuration")
    show_parser.add_argument("--config", default=None)
    show_parser.add_argument("--workspace", default=None)
    show_parser.set_defaults(handler=_command_config_show)

    doctor_parser = subparsers.add_parser("doctor", help="Check local runtime dependencies")
    doctor_parser.add_argument("--config", default=None)
    doctor_parser.add_argument("--workspace", default=None)
    doctor_parser.set_defaults(handler=_command_doctor)

    init_parser = subparsers.add_parser("init", help="Create a starter config.yaml safely")
    init_parser.add_argument("--path", default="config.yaml")
    init_parser.set_defaults(handler=_command_init)

    templates_parser = subparsers.add_parser("templates", help="List built-in task templates")
    templates_sub = templates_parser.add_subparsers(dest="templates_action", required=True)
    templates_list_parser = templates_sub.add_parser("list", help="List available templates")
    templates_list_parser.add_argument("--config", default=None)
    templates_list_parser.set_defaults(handler=_command_templates_list)
    return parser


def main() -> None:
    """CLI entry point with bilingual configuration and runtime errors."""
    parser = build_parser()
    args = parser.parse_args()
    try:
        exit_code = args.handler(args)
    except KeyboardInterrupt:
        print("\nتم الإيقاف / Interrupted", file=sys.stderr)
        exit_code = 130
    except (ConfigError, LLMError, PlanningError, SafetyError, OSError, ValueError) as exc:
        print(f"خطأ / Error: {exc}", file=sys.stderr)
        exit_code = 2
    raise SystemExit(exit_code)


if __name__ == "__main__":
    main()
