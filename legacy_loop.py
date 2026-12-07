"""Plan -> Act -> Observe -> Reflect -> Repeat core agent loop."""
from __future__ import annotations

import hashlib
import json
from typing import Any, Callable, Sequence

from oikentic.config import AgentConfig
from oikentic.context import ContextManager
from oikentic.llm import LLMError
from oikentic.history import _compact_history, _log_arguments, _log_result
from oikentic.logger import JSONLLogger
from oikentic.memory import MemoryStore
from oikentic.planner import Planner, PlanningError
from oikentic.safety import Safety, SafetyError
from oikentic.tools import ToolRegistry


class LegacyAgentLoop:
    """Coordinate planning, one-tool execution, observation, and replanning."""

    def __init__(
        self,
        config: AgentConfig,
        safety: Safety,
        tools: ToolRegistry,
        planner: Planner,
        review_action: Callable[[dict[str, Any]], bool] | None = None,
    ) -> None:
        self.config = config
        self.safety = safety
        self.tools = tools
        self.planner = planner
        self.review_action = review_action
        if hasattr(self.planner, "max_context_tokens"):
            self.planner.max_context_tokens = config.max_context_tokens
        self.memory = MemoryStore(
            safety, project_enabled=config.feature_flags.get("project_memory", False)
        )
        self.context = ContextManager(safety, config, self.memory)

    def run(
        self,
        task: str,
        conversation_history: Sequence[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        """Run a task until finish, a safety stop, an error, or max_steps."""
        if not isinstance(task, str) or not task.strip():
            raise ValueError("المهمة فارغة / Task cannot be empty")
        if len(task) > 20_000:
            raise ValueError("المهمة تتجاوز 20000 محرف / Task exceeds 20000 characters")
        logger = JSONLLogger(self.safety, self.config.log_dir)
        history: list[dict[str, Any]] = []
        for message in list(conversation_history or [])[-6:]:
            history.append({"action": "conversation", "observation": str(message.get("content", ""))[:1000]})
        task_digest = hashlib.sha256(task.encode("utf-8")).hexdigest()
        logger.log("run_started", {
            "task_characters": len(task), "task_sha256": task_digest,
            "max_steps": self.config.max_steps,
        })
        status = "max_steps"
        summary = ""
        steps = 0
        last_action_signature = ""
        repeated_action_count = 0

        for step_number in range(1, self.config.max_steps + 1):
            steps = step_number
            try:
                context_result = self.context.build(task, history)
                decision = self.planner.next_action(
                    task=task,
                    context=str(context_result["text"]),
                    history=history,
                    tool_schemas=self.tools.schemas,
                )
            except (PlanningError, LLMError, OSError, ValueError) as exc:
                status = "planning_error"
                summary = str(exc)
                logger.log("planning_error", {"step": step_number, "error": summary})
                break

            signature = json.dumps(
                {"action": decision.action, "arguments": decision.arguments},
                sort_keys=True, ensure_ascii=False, default=str,
            )
            if signature == last_action_signature:
                repeated_action_count += 1
            else:
                repeated_action_count = 1
                last_action_signature = signature
            if repeated_action_count >= 3 and not decision.done:
                status = "repeated_action"
                summary = "توقف الوكيل لتكرار الإجراء نفسه ثلاث مرات / Agent stopped after repeating the same action three times."
                logger.log("repeated_action_stop", {"step": step_number, "action": decision.action})
                break

            if self.config.feature_flags.get("multi_step_plan_review", False):
                review_details = {
                    "step": step_number,
                    "action": decision.action,
                    "arguments": decision.arguments,
                }
                approved = False
                if self.review_action is not None:
                    try:
                        approved = self.review_action(review_details) is True
                    except Exception:
                        approved = False
                if not approved:
                    status = "review_denied" if self.review_action is not None else "review_unavailable"
                    summary = (
                        "لم تتم الموافقة على خطوة الخطة / Plan step was not approved."
                        if self.review_action is not None else
                        "مراجعة الخطوات مفعلة لكن لا توجد واجهة مراجعة؛ تم الإيقاف / "
                        "Step review is enabled without a reviewer; execution was blocked."
                    )
                    logger.log("plan_step_review_denied", {
                        "step": step_number,
                        "action": decision.action,
                        "arguments": _log_arguments(decision.action, decision.arguments),
                    })
                    break

            logger.log("action_selected", {
                "step": step_number,
                "thought_characters": len(decision.thought),
                "thought_sha256": hashlib.sha256(decision.thought.encode("utf-8")).hexdigest(),
                "action": decision.action,
                "arguments": _log_arguments(decision.action, decision.arguments),
                "context_tokens_estimated": context_result["estimated_tokens"],
            })
            try:
                result = self.tools.call(decision.action, decision.arguments)
                observation = json.dumps(result, ensure_ascii=False, default=str)
                if len(observation) > self.config.max_tool_output_chars:
                    observation = observation[:self.config.max_tool_output_chars] + "...[tool output truncated]"
                logger.log("tool_observed", {
                    "step": step_number, "action": decision.action,
                    "result": _log_result(decision.action, result),
                })
            except SafetyError as exc:
                status = "safety_stop"
                summary = str(exc)
                observation = f"Safety stop: {summary}"
                logger.log("safety_stop", {"step": step_number, "action": decision.action, "error": summary})
                history.append({"action": decision.action, "observation": observation})
                history = _compact_history(history)
                break
            except Exception as exc:  # Tool failures are observations for the next reflection cycle.
                result = {"error": f"{type(exc).__name__}: {exc}"}
                observation = json.dumps(result, ensure_ascii=False)
                logger.log("tool_error", {"step": step_number, "action": decision.action, "error": result["error"]})

            history.append({"action": decision.action, "arguments": decision.arguments, "observation": observation})
            history = _compact_history(history)
            if decision.done:
                status = "completed" if result.get("finished") is True else "invalid_finish"
                summary = str(result.get("summary", ""))
                break
        else:
            status = "max_steps"
            summary = f"Reached the configured maximum of {self.config.max_steps} steps."

        if not summary:
            summary = {
                "max_steps": "توقف الوكيل بعد بلوغ الحد الأقصى للخطوات / Agent stopped at max_steps.",
                "safety_stop": "توقف الوكيل بسبب سياسة الأمان / Agent stopped by the safety policy.",
                "planning_error": "تعذر إنشاء إجراء صالح / Could not create a valid action.",
                "repeated_action": "توقف الوكيل بسبب تكرار الإجراء / Agent stopped after a repeated action.",
                "invalid_finish": "فشل إجراء الإنهاء / Finish tool failed.",
                "review_denied": "تم رفض خطوة الخطة / Plan step was denied.",
                "review_unavailable": "مراجعة الخطة غير متاحة؛ لم ينفذ أي إجراء / Plan review unavailable; no action was executed.",
            }.get(status, status)
        final = {"status": status, "summary": summary, "steps": steps,
                 "history": history, "log_file": str(logger.path)}
        try:
            self.memory.add({"task": task, "summary": summary, "status": status})
        except (OSError, ValueError, TypeError, RecursionError) as exc:
            logger.log("memory_persistence_error", {
                "error_type": type(exc).__name__,
                "error_sha256": hashlib.sha256(str(exc).encode("utf-8")).hexdigest(),
            })
            final["memory_warning"] = "Project memory could not be saved; task result is unchanged."
        finally:
            try:
                logger.log("run_finished", {
                    "status": status, "summary_characters": len(summary),
                    "summary_sha256": hashlib.sha256(summary.encode("utf-8")).hexdigest(),
                    "steps": steps,
                })
            finally:
                logger.close()
        return final
