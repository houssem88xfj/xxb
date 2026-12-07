"""Strict JSON action planner with one corrective retry."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from importlib.resources import files as resource_files
from typing import Any, Protocol, Sequence

from oikentic.planner_errors import PlanningError

from oikentic.plan_parser import parse_plan_response
from oikentic.budget import (
    CHARS_PER_TOKEN_ESTIMATE,
    completion_reserve_tokens,
    estimate_messages_tokens,
    input_budget_tokens,
)


class ChatClient(Protocol):
    """Minimal client contract required by the planner."""

    def chat(self, messages: Sequence[dict[str, str]], json_mode: bool = True) -> str: ...


_MAX_PLANNER_RESPONSE_CHARS = 32_000


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Reject duplicate JSON object keys instead of silently accepting the last value."""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _reject_non_finite(value: str) -> None:
    """Reject JavaScript-style NaN and Infinity values accepted by Python's parser."""
    raise ValueError(f"non-standard JSON constant: {value}")


@dataclass(slots=True)
class ActionDecision:
    """One structured action selected by the model."""

    thought: str
    action: str
    arguments: dict[str, Any]
    done: bool

    def to_dict(self) -> dict[str, Any]:
        return {"thought": self.thought, "action": self.action,
                "arguments": self.arguments, "done": self.done}


def parse_decision(raw: str, allowed_actions: set[str]) -> ActionDecision:
    """Parse and strictly validate the required four-key JSON object."""
    if not isinstance(raw, str):
        raise PlanningError("استجابة المخطط يجب أن تكون نصاً / Planner response must be text")
    if len(raw) > _MAX_PLANNER_RESPONSE_CHARS:
        raise PlanningError(
            "استجابة المخطط أكبر من الحد / Planner response exceeds the size limit"
        )
    try:
        payload = json.loads(
            raw,
            object_pairs_hook=_unique_object,
            parse_constant=_reject_non_finite,
        )
    except (json.JSONDecodeError, ValueError, RecursionError) as exc:
        detail = exc.msg if isinstance(exc, json.JSONDecodeError) else str(exc)
        raise PlanningError(f"JSON غير صالح / Invalid planner JSON: {detail}") from exc
    if not isinstance(payload, dict):
        raise PlanningError("استجابة المخطط يجب أن تكون كائناً / Planner response must be an object")
    required = {"thought", "action", "arguments", "done"}
    if set(payload) != required:
        raise PlanningError("مفاتيح JSON غير مطابقة / JSON keys do not match the required schema")
    thought = payload["thought"]
    action = payload["action"]
    arguments = payload["arguments"]
    done = payload["done"]
    if not isinstance(thought, str) or len(thought) > 1500:
        raise PlanningError("حقل thought غير صالح / Invalid thought field")
    if not isinstance(action, str) or action not in allowed_actions:
        raise PlanningError(f"أداة غير مسموحة / Unknown or disallowed action: {action}")
    if not isinstance(arguments, dict):
        raise PlanningError("arguments يجب أن يكون كائن JSON / arguments must be a JSON object")
    if not isinstance(done, bool):
        raise PlanningError("done يجب أن تكون true أو false / done must be a boolean")
    if done and action != "finish":
        raise PlanningError("إنهاء المهمة يجب أن يستعمل finish / Completion must use the finish tool")
    if not done and action == "finish":
        raise PlanningError("أداة finish تتطلب done=true / finish requires done=true")
    if done and (not isinstance(arguments.get("summary"), str) or not arguments["summary"].strip()):
        raise PlanningError("ملخص finish مطلوب / A non-empty finish summary is required")
    return ActionDecision(thought=thought, action=action, arguments=arguments, done=done)


class Planner:
    """Ask the model for one action per iteration, correcting malformed JSON once."""

    def __init__(self, llm: ChatClient, max_context_tokens: int = 8000) -> None:
        if max_context_tokens < 256:
            raise ValueError("ميزانية السياق صغيرة جداً / Context token budget is too small")
        self.llm = llm
        self.max_context_tokens = max_context_tokens
        self.system_prompt = self._load_prompt("system.md")
        self.planner_prompt = self._load_prompt("planner.md")
        self.plan_prompt = self._load_prompt("plan.md")

    @staticmethod
    def _load_prompt(name: str) -> str:
        try:
            return resource_files("oikentic").joinpath("prompts", name).read_text(encoding="utf-8")
        except (OSError, ModuleNotFoundError):
            raise PlanningError(f"ملف prompt مفقود / Missing prompt file: {name}")

    def next_action(
        self,
        task: str,
        context: str,
        history: Sequence[dict[str, Any]],
        tool_schemas: list[dict[str, Any]],
    ) -> ActionDecision:
        """Generate and validate one action, with exactly one corrective retry."""
        actions = {str(schema["name"]) for schema in tool_schemas}
        compact_history = []
        for item in history[-8:]:
            compact_history.append({
                "action": str(item.get("action", ""))[:100],
                "arguments": json.dumps(item.get("arguments", {}), ensure_ascii=False, default=str)[:1500],
                "observation": str(item.get("observation", ""))[:1500],
            })
        system_content = self.system_prompt + "\n\n" + self.planner_prompt
        payload: dict[str, Any] = {
            "task": task,
            "repository_context": context,
            "recent_history": compact_history,
            "available_tools": tool_schemas,
        }
        # Reserve budget for system text, tools, task, and recent observations.
        fixed_payload = dict(payload)
        fixed_payload["repository_context"] = ""
        fixed_chars = len(system_content) + len(json.dumps(fixed_payload, ensure_ascii=False))
        completion_reserve = completion_reserve_tokens(self.max_context_tokens)
        if completion_reserve >= self.max_context_tokens:
            raise PlanningError("ميزانية الإكمال غير كافية / Insufficient completion budget")
        # Input budget excludes the planned completion and per-message framing reserves.
        allowance = input_budget_tokens(self.max_context_tokens) * CHARS_PER_TOKEN_ESTIMATE - fixed_chars - 256
        if allowance < 0:
            raise PlanningError(
                "تعريف الأدوات والتعليمات يتجاوز ميزانية السياق / "
                "Tool schemas and system instructions exceed the context budget"
            )
        if len(context) > allowance:
            payload["repository_context"] = context[:allowance]
        messages = [
            {"role": "system", "content": system_content},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ]
        if estimate_messages_tokens(messages) > input_budget_tokens(self.max_context_tokens):
            raise PlanningError("تجاوزت الرسائل ميزانية السياق / Prompt exceeded the context token budget")
        first = self.llm.chat(messages, json_mode=True)
        try:
            return parse_decision(first, actions)
        except PlanningError as first_error:
            retry_messages = [*messages,
                {"role": "assistant", "content": first[:2000]},
                {"role": "user", "content": (
                    "Your previous response did not match the schema. Correct it once. "
                    "Return exactly one JSON object with keys thought, action, arguments, done. "
                    f"Validation error: {first_error}"
                )},
            ]
            if estimate_messages_tokens(retry_messages) > input_budget_tokens(self.max_context_tokens):
                raise PlanningError("تعذر إعادة المحاولة ضمن ميزانية السياق / JSON correction exceeds context budget")
            second = self.llm.chat(retry_messages, json_mode=True)
            try:
                return parse_decision(second, actions)
            except PlanningError as second_error:
                raise PlanningError(
                    f"فشل تنسيق النموذج بعد محاولتين / Model JSON validation failed twice: {second_error}"
                ) from second_error
    def plan(self, task: str) -> list[str]:
        """Create a validated 3-8 step execution plan from one JSON response."""
        if not isinstance(task, str) or not task.strip() or len(task) > 20_000:
            raise PlanningError("المهمة فارغة أو طويلة / Task must be non-empty and at most 20000 characters")
        messages = [
            {"role": "system", "content": self.system_prompt + "\n\n" + self.plan_prompt},
            {"role": "user", "content": json.dumps({"task": task}, ensure_ascii=False)},
        ]
        if estimate_messages_tokens(messages) > input_budget_tokens(self.max_context_tokens):
            raise PlanningError("المهمة تتجاوز ميزانية السياق / Task exceeds the context budget")
        raw = self.llm.chat(messages, json_mode=True)
        try:
            return self._parse_plan(raw)
        except PlanningError as first_error:
            retry = [*messages, {"role": "assistant", "content": str(raw)[:2000]},
                     {"role": "user", "content": (
                         "Return only {\"steps\":[{\"description\":\"...\"}, ...]} with 3 to 8 concise steps. "
                         f"Previous validation error: {first_error}"
                     )}]
            if estimate_messages_tokens(retry) > input_budget_tokens(self.max_context_tokens):
                raise first_error
            try:
                return self._parse_plan(self.llm.chat(retry, json_mode=True))
            except PlanningError as second_error:
                raise PlanningError(f"تعذر إنشاء خطة صالحة بعد محاولتين / Plan validation failed twice: {second_error}") from second_error

    @staticmethod
    def _parse_plan(raw: str) -> list[str]:
        """Validate a structured plan and return its descriptions."""
        return parse_plan_response(raw)

    def next_action_from_messages(
        self, messages: Sequence[dict[str, str]], tool_schemas: Sequence[dict[str, Any]]
    ) -> ActionDecision:
        """Select a tool action from ContextBuilder messages using the strict action schema."""
        user_messages = [item for item in messages if item.get("role") == "user"]
        if not user_messages or not isinstance(user_messages[-1].get("content"), str):
            raise PlanningError("رسائل السياق لا تحتوي رسالة user / Context messages need a user message")
        action_messages = [
            {"role": "system", "content": self.system_prompt + "\n\n" + self.planner_prompt},
            {"role": "user", "content": user_messages[-1]["content"]},
        ]
        actions = {str(schema["name"]) for schema in tool_schemas}
        budget = input_budget_tokens(self.max_context_tokens)
        compaction_rounds = 0
        while estimate_messages_tokens(action_messages) > budget:
            compaction_rounds += 1
            if compaction_rounds > 64:
                raise PlanningError("تعذر ضغط السياق ضمن الحدود / Context compaction limit reached")
            try:
                payload = json.loads(action_messages[1]["content"])
            except (json.JSONDecodeError, TypeError) as exc:
                raise PlanningError("رسالة السياق تتجاوز الميزانية / Context message exceeds token budget") from exc
            if not isinstance(payload, dict):
                raise PlanningError("صيغة رسالة السياق غير صالحة / Invalid context payload")
            repository = payload.get("repository_context")
            if isinstance(repository, str) and repository:
                payload["repository_context"] = repository[: len(repository) // 2]
            else:
                recent = payload.get("recent_history")
                if not isinstance(recent, list) or not recent:
                    raise PlanningError("رسالة السياق تتجاوز الميزانية / Context message exceeds token budget")
                if len(recent) > 1:
                    payload["recent_history"] = recent[1:]
                else:
                    last = recent[0]
                    if not isinstance(last, dict) or not isinstance(last.get("observation"), str):
                        raise PlanningError("تعذر تقليص سجل السياق / Could not compact context history")
                    observation = last["observation"]
                    if observation:
                        last["observation"] = observation[: len(observation) // 2]
                    else:
                        payload["recent_history"] = []
            action_messages[1]["content"] = json.dumps(
                payload, ensure_ascii=False, separators=(",", ":")
            )
        first = self.llm.chat(action_messages, json_mode=True)
        try:
            return parse_decision(first, actions)
        except PlanningError as first_error:
            retry = [*action_messages, {"role": "assistant", "content": first[:2000]},
                     {"role": "user", "content": (
                         "Correct the previous output. Return one JSON object with exactly "
                         "thought, action, arguments, done. " + str(first_error)
                     )}]
            if estimate_messages_tokens(retry) > budget:
                raise first_error
            try:
                return parse_decision(self.llm.chat(retry, json_mode=True), actions)
            except PlanningError as second_error:
                raise PlanningError(f"Action JSON validation failed twice: {second_error}") from second_error

