"""Shared planner exceptions for prompt and action parsing."""


class PlanningError(RuntimeError):
    """Raised when the model fails to produce a valid plan or action."""
