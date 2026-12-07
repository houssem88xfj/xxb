"""Shared, user-facing policy exception types."""


class SafetyError(RuntimeError):
    """Raised when a requested operation violates a safety policy."""
