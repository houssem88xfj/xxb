"""Strict parser for structured Oikentic execution plans."""
from __future__ import annotations

import json
import re
from typing import Any

from oikentic.planner_errors import PlanningError

_MAX_RESPONSE_CHARS = 32_000
_INSPECTION_WORDS = (
    "list", "read", "search", "inspect", "examine", "review",
    "اعرض", "اقرأ", "ابحث", "افحص", "استعرض", "تفقد", "تفقّد",
)


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ValueError(f"non-standard JSON constant: {value}")


def parse_plan_response(raw: str) -> list[str]:
    """Parse 3-8 {description: str} steps, enforcing inspect-first and test-last."""
    if not isinstance(raw, str) or not raw.strip() or len(raw) > _MAX_RESPONSE_CHARS:
        raise PlanningError("استجابة الخطة فارغة أو كبيرة / Plan response is empty or too large")
    match = re.search(r"```(?:json)?\s*(.*?)```", raw, re.IGNORECASE | re.DOTALL)
    candidate = match.group(1).strip() if match else raw.strip()
    try:
        payload = json.loads(candidate, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    except (json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise PlanningError(f"JSON الخطة غير صالح / Invalid plan JSON: {exc}") from exc
    if not isinstance(payload, dict) or set(payload) != {"steps"}:
        raise PlanningError("يجب أن يحتوي JSON على steps فقط / Plan JSON must contain only steps")
    entries = payload["steps"]
    if not isinstance(entries, list) or not 3 <= len(entries) <= 8:
        raise PlanningError("الخطة يجب أن تحتوي 3 إلى 8 خطوات / Plan must contain 3 to 8 steps")
    descriptions: list[str] = []
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"description"}:
            raise PlanningError("كل خطوة يجب أن تحتوي description فقط / Each step needs a description")
        description = entry["description"]
        if not isinstance(description, str) or not description.strip() or len(description) > 500:
            raise PlanningError("وصف خطوة غير صالح / Every description must be non-empty text <= 500 chars")
        descriptions.append(description.strip())
    if len({step.casefold() for step in descriptions}) != len(descriptions):
        raise PlanningError("الخطة تحتوي خطوات مكررة / Plan contains duplicate steps")
    first = descriptions[0].casefold()
    if not any(word in first for word in _INSPECTION_WORDS):
        raise PlanningError("الخطوة الأولى يجب أن تكون فحصاً / First step must inspect, list, read, or search")
    last = descriptions[-1].casefold()
    has_test = any(word in last for word in ("test", "pytest", "اختبار", "اختبارات"))
    runs_test = any(word in last for word in (
        "run", "execute", "pytest", "شغّل", "شغل", "نفّذ", "نفذ", "تشغيل",
    ))
    if not has_test or not runs_test:
        raise PlanningError("الخطوة الأخيرة يجب أن تشغّل الاختبارات / Last step must run tests")
    return descriptions
