"""Conservative, tokenizer-independent context budget estimates."""
from __future__ import annotations

import math
from collections.abc import Sequence

CHARS_PER_TOKEN_ESTIMATE = 2


def estimate_text_tokens(text: str) -> int:
    """Approximate tokens with a cautious 2-char ratio; exact counts need the model tokenizer."""
    return math.ceil(len(text) / CHARS_PER_TOKEN_ESTIMATE) if text else 0


def completion_reserve_tokens(max_context_tokens: int) -> int:
    """Reserve a bounded part of the context window for the model's JSON response."""
    return min(1024, max(128, max_context_tokens // 4))


def prompt_overhead_reserve_tokens(max_context_tokens: int) -> int:
    """Reserve room for chat framing and tokenizer variation across message boundaries."""
    return min(256, max(16, max_context_tokens // 16))


def input_budget_tokens(max_context_tokens: int) -> int:
    """Return the token estimate left for all input messages after both reserves."""
    return max(
        0,
        max_context_tokens
        - completion_reserve_tokens(max_context_tokens)
        - prompt_overhead_reserve_tokens(max_context_tokens),
    )


def estimate_messages_tokens(messages: Sequence[dict[str, str]]) -> int:
    """Estimate message tokens and include a small per-message framing allowance."""
    return sum(estimate_text_tokens(message.get("content", "")) + 4 for message in messages)
