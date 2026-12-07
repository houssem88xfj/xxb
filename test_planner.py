from __future__ import annotations

import json
from typing import Sequence

import pytest

from oikentic.planner import Planner, PlanningError, parse_decision


class QueueLLM:
    def __init__(self, responses: list[str]) -> None:
        self.responses = list(responses)
        self.calls = 0

    def chat(self, messages: Sequence[dict[str, str]], json_mode: bool = True) -> str:
        self.calls += 1
        assert json_mode is True
        return self.responses.pop(0)


def payload(action: str = "finish", args: dict[str, object] | None = None,
            done: bool = True) -> str:
    return json.dumps({"thought": "brief rationale", "action": action,
                       "arguments": args or {"summary": "complete"}, "done": done})


def test_parse_decision_strictly_checks_schema() -> None:
    result = parse_decision(payload(), {"finish"})
    assert result.done and result.action == "finish"
    with pytest.raises(PlanningError):
        parse_decision('{"action":"finish"}', {"finish"})
    with pytest.raises(PlanningError):
        parse_decision(payload(action="unknown"), {"finish"})


def test_planner_retries_malformed_json_once() -> None:
    llm = QueueLLM(["not json", payload()])
    planner = Planner(llm)
    result = planner.next_action("task", "context", [], [{"name": "finish"}])
    assert result.action == "finish"
    assert llm.calls == 2


def test_planner_stops_after_second_invalid_json() -> None:
    llm = QueueLLM(["bad", "still bad"])
    planner = Planner(llm)
    with pytest.raises(PlanningError):
        planner.next_action("task", "context", [], [{"name": "finish"}])
    assert llm.calls == 2


def test_done_requires_finish_tool() -> None:
    raw = payload(action="write_file", args={"path": "a", "content": "b"}, done=True)
    with pytest.raises(PlanningError):
        parse_decision(raw, {"write_file", "finish"})


def test_planner_reserves_completion_budget_from_total_context() -> None:
    class CapturingLLM:
        def __init__(self) -> None:
            self.messages: list[dict[str, str]] = []

        def chat(self, messages: Sequence[dict[str, str]], json_mode: bool = True) -> str:
            self.messages = list(messages)
            return payload()

    llm = CapturingLLM()
    planner = Planner(llm, max_context_tokens=4096)
    planner.next_action("task", "x" * 100_000, [], [{"name": "finish"}])
    from oikentic.budget import estimate_messages_tokens, input_budget_tokens

    assert estimate_messages_tokens(llm.messages) <= input_budget_tokens(4096)


@pytest.mark.parametrize(
    "raw",
    [
        '{"thought":"x","action":"finish","action":"read_file",'
        '"arguments":{"summary":"done"},"done":true}',
        '{"thought":"x","action":"finish","arguments":'
        '{"summary":"first","summary":"second"},"done":true}',
        '{"thought":"x","action":"finish","arguments":'
        '{"summary":"done","extra":NaN},"done":true}',
        '{"thought":"x","action":"finish","arguments":'
        '{"summary":"done","extra":Infinity},"done":true}',
    ],
)
def test_parse_decision_rejects_duplicate_keys_and_nonstandard_numbers(raw: str) -> None:
    with pytest.raises(PlanningError):
        parse_decision(raw, {"finish"})


def test_parse_decision_rejects_oversized_response() -> None:
    with pytest.raises(PlanningError, match="size limit"):
        parse_decision(" " * 32_001, {"finish"})


def test_parse_decision_rejects_non_string_response() -> None:
    with pytest.raises(PlanningError, match="must be text"):
        parse_decision(None, {"finish"})  # type: ignore[arg-type]


def test_planner_parses_structured_descriptions() -> None:
    raw = json.dumps({"steps": [
        {"description": "List files and read the target module"},
        {"description": "Add the requested function"},
        {"description": "Run pytest and fix failures"},
    ]})
    assert Planner._parse_plan(raw) == [
        "List files and read the target module",
        "Add the requested function",
        "Run pytest and fix failures",
    ]


@pytest.mark.parametrize("steps", [
    ["List files", "Implement", "Run pytest"],
    [{"description": "Implement first"}, {"description": "Read files"},
     {"description": "Run pytest"}],
    [{"description": "List files"}, {"description": "Implement"},
     {"description": "Verify the result"}],
    [{"description": "List files", "extra": True},
     {"description": "Implement"}, {"description": "Run pytest"}],
])
def test_planner_rejects_plan_schema_or_order_violations(steps: object) -> None:
    with pytest.raises(PlanningError):
        Planner._parse_plan(json.dumps({"steps": steps}))


def test_planner_accepts_arabic_inspection_and_test_steps() -> None:
    raw = json.dumps({"steps": [
        {"description": "اعرض الملفات واقرأ الوحدة المستهدفة"},
        {"description": "أضف الدالة المطلوبة"},
        {"description": "شغّل الاختبارات وأصلح الإخفاقات"},
    ]}, ensure_ascii=False)
    assert Planner._parse_plan(raw) == [
        "اعرض الملفات واقرأ الوحدة المستهدفة",
        "أضف الدالة المطلوبة",
        "شغّل الاختبارات وأصلح الإخفاقات",
    ]
