"""Feature switches for optional, explicitly configured agent behavior."""
from __future__ import annotations

from dataclasses import dataclass, field


DEFAULT_FEATURE_FLAGS = {
    # Bounded, static AST indexing; it never imports or executes repository code.
    "repo_map_ast": True,
    # Built-in task templates are available in the CLI by default.
    "task_templates": True,
    # Per-action human review is opt-in because it interrupts every agent cycle.
    "multi_step_plan_review": False,
    # Project memory writes task summaries to .oikentic/memory.json; opt-in for privacy.
    "project_memory": False,
}


@dataclass(slots=True)
class FeatureFlags:
    """Typed access to known feature switches."""

    values: dict[str, bool] = field(default_factory=lambda: DEFAULT_FEATURE_FLAGS.copy())

    def enabled(self, feature: str) -> bool:
        """Return whether a known feature flag is enabled."""
        if feature not in DEFAULT_FEATURE_FLAGS:
            raise KeyError(f"خاصية غير معروفة / Unknown feature flag: {feature}")
        return self.values.get(feature, False) is True
