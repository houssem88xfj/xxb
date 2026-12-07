"""End-to-end Plan -> Act -> Observe -> Repeat agent loop."""
from __future__ import annotations

import hashlib
import json
from typing import Any, Callable, Sequence

from oikentic.config import AgentConfig
from oikentic.history import _compact_history, _log_arguments, _log_result
from oikentic.llm import LLMError
from oikentic.legacy_loop import LegacyAgentLoop
from oikentic.planner import Planner, PlanningError
from oikentic.safety import SafetyError


class AgentLoop:
    """Run a pre-plan followed by bounded tool-selection and observation cycles.

    The modern constructor is AgentLoop(llm, tools, safety, context, logger,
    max_steps=15). The previous config/safety/tools/planner form remains supported.
    """

    def __init__(
        self,
        llm: Any,
        tools: Any,
        safety: Any,
        context: Any,
        logger: Any = None,
        max_steps: int = 15,
        review_action: Callable[[dict[str, Any]], bool] | None = None,
    ) -> None:
        self._legacy: LegacyAgentLoop | None = None
        if isinstance(llm, AgentConfig):
            self._legacy = LegacyAgentLoop(
                llm, tools, safety, context, review_action=review_action
            )
            return
        if not callable(getattr(tools, "call", None)) or not isinstance(getattr(tools, "schemas", None), list):
            raise TypeError("tools must expose schemas and call(name, arguments)")
        if not callable(getattr(llm, "chat", None)):
            raise TypeError("llm must provide chat(messages, json_mode=True)")
        if logger is None or not callable(getattr(logger, "log", None)):
            raise TypeError("logger must provide log(**fields)")
        if isinstance(max_steps, bool) or not isinstance(max_steps, int) or not 1 <= max_steps <= 100:
            raise ValueError("max_steps must be an integer between 1 and 100")
        if not callable(getattr(context, "build", None)):
            raise TypeError("context must provide build(task, history, tool_schemas)")
        self.llm, self.tools, self.safety = llm, tools, safety
        self.context, self.logger = context, logger
        self.max_steps, self.review_action = max_steps, review_action
        token_budget = int(getattr(context, "max_tokens", 8000))
        self.planner = Planner(llm, max_context_tokens=token_budget)

    def run(
        self, task: str, conversation_history: Sequence[dict[str, str]] | None = None
    ) -> dict[str, Any]:
        """Run a task and return success, step count, summary, and execution plan."""
        if self._legacy is not None:
            result = self._legacy.run(task, conversation_history)
            result.setdefault("ok", result.get("status") == "completed")
            result.setdefault("plan", [])
            return result
        return self._run_modern(task, conversation_history)

    def _run_modern(
        self, task: str, conversation_history: Sequence[dict[str, str]] | None
    ) -> dict[str, Any]:
        if not isinstance(task, str) or not task.strip() or len(task) > 20_000:
            close = getattr(self.logger, "close", None)
            if callable(close):
                close()
            raise ValueError("task must be non-empty text of at most 20000 characters")
        history: list[dict[str, Any]] = [
            {"action": "conversation", "observation": str(item.get("content", ""))[:1000]}
            for item in list(conversation_history or [])[-6:]
        ]
        plan: list[str] = []
        status, summary, steps = "planning_error", "", 0
        self.logger.log(event="run_started", task_sha256=hashlib.sha256(task.encode()).hexdigest(),
                        task_characters=len(task), max_steps=self.max_steps)
        try:
            plan = self.planner.plan(task)
            self.logger.log(event="plan_created", plan_count=len(plan),
                            plan_sha256=hashlib.sha256("\n".join(plan).encode()).hexdigest())
            history.append({"action": "plan", "observation": "\n".join(plan)})
            last_signature, repeat_count = "", 0
            status = "max_steps"
            for number in range(1, self.max_steps + 1):
                current_plan_step = plan[min(number - 1, len(plan) - 1)]
                guided_task = (
                    f"Task:\n{task}\n\nExecution plan:\n"
                    + "\n".join(f"{index}. {item}" for index, item in enumerate(plan, 1))
                    + f"\n\nCurrent plan focus: {current_plan_step}"
                )
                try:
                    messages = self.context.build(guided_task, history, self.tools.schemas)
                    decision = self.planner.next_action_from_messages(messages, self.tools.schemas)
                except (PlanningError, LLMError, OSError, ValueError, SafetyError) as exc:
                    status, summary = "planning_error", str(exc)
                    self.logger.log(event="planning_error", step=number, error_type=type(exc).__name__)
                    break
                signature = json.dumps({"action": decision.action, "arguments": decision.arguments},
                                       sort_keys=True, ensure_ascii=False, default=str)
                repeat_count = repeat_count + 1 if signature == last_signature else 1
                last_signature = signature
                if repeat_count >= 3 and not decision.done:
                    status = "repeated_action"
                    summary = "Agent stopped after repeating the same action three times."
                    self.logger.log(event="repeated_action_stop", step=number, action=decision.action)
                    break
                if self.review_action is not None:
                    approved = False
                    try:
                        approved = self.review_action({"step": number, "action": decision.action,
                                                       "arguments": decision.arguments}) is True
                    except Exception:
                        approved = False
                    if not approved:
                        status, summary = "review_denied", "Plan step was not approved; execution stopped."
                        self.logger.log(event="approval_denied", step=number, action=decision.action)
                        break
                steps = number
                self.logger.log(event="action_selected", step=number, action=decision.action,
                                arguments=_log_arguments(decision.action, decision.arguments),
                                thought_sha256=hashlib.sha256(decision.thought.encode()).hexdigest())
                try:
                    result = self.tools.call(decision.action, decision.arguments)
                    observation = json.dumps(result, ensure_ascii=False, default=str)
                    if len(observation) > 20_000:
                        observation = observation[:20_000] + "...[truncated]"
                    self.logger.log(event="tool_observed", step=number, action=decision.action,
                                    result=_log_result(decision.action, result))
                except SafetyError as exc:
                    status, summary = "safety_stop", str(exc)
                    observation = f"Safety stop: {summary}"
                    self.logger.log(event="safety_stop", step=number, action=decision.action,
                                    error_type=type(exc).__name__)
                    history.append({"action": decision.action, "observation": observation})
                    break
                except Exception as exc:
                    result = {"error": f"{type(exc).__name__}: {exc}"}
                    observation = json.dumps(result, ensure_ascii=False)
                    self.logger.log(event="tool_error", step=number, action=decision.action,
                                    error_type=type(exc).__name__)
                history.append({"action": decision.action, "arguments": decision.arguments,
                                "observation": observation})
                history = _compact_history(history)
                if decision.done:
                    status = "completed" if result.get("finished") is True else "invalid_finish"
                    summary = str(result.get("summary", ""))
                    break
            else:
                summary = f"Reached maximum step count ({self.max_steps})."
        except (PlanningError, LLMError, OSError, ValueError) as exc:
            status, summary = "planning_error", str(exc)
            self.logger.log(event="run_error", error_type=type(exc).__name__)
        except Exception as exc:
            status, summary = "runtime_error", f"Unexpected runtime error: {type(exc).__name__}"
            self.logger.log(event="run_error", error_type=type(exc).__name__)
        if not summary:
            summary = {
                "max_steps": f"Reached maximum step count ({self.max_steps}).",
                "safety_stop": "Execution stopped by the safety policy.",
                "planning_error": "Could not create a valid plan or action.",
                "repeated_action": "Stopped after repeating an action.",
                "invalid_finish": "The finish tool did not confirm completion.",
                "review_denied": "Approval was denied; no further action was taken.",
                "runtime_error": "The agent stopped after an unexpected runtime error.",
            }.get(status, status)
        output = {"ok": status == "completed", "steps": steps, "summary": summary,
                  "plan": plan, "status": status, "history": history,
                  "log_file": str(getattr(self.logger, "path", ""))}
        try:
            self.logger.log(event="run_finished", ok=output["ok"], status=status, steps=steps,
                            summary_sha256=hashlib.sha256(summary.encode()).hexdigest())
        finally:
            close = getattr(self.logger, "close", None)
            if callable(close):
                close()
        return output
