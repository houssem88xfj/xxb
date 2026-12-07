from __future__ import annotations

import httpx
import pytest

from oikentic.config import AgentConfig
from oikentic.llm import LLMError, OpenAICompatibleClient


@pytest.mark.parametrize("body", [
    b'{"choices":[],"choices":[{"message":{"content":"ok"}}]}',
    b'{"choices":[{"message":{"content":NaN}}]}',
    b'[]',
])
def test_chat_rejects_ambiguous_or_nonstandard_json(body: bytes) -> None:
    client = OpenAICompatibleClient(
        AgentConfig(), transport=httpx.MockTransport(lambda _: httpx.Response(200, content=body))
    )
    try:
        with pytest.raises(LLMError):
            client.chat([{"role": "user", "content": "hello"}])
    finally:
        client.close()


def test_models_reject_duplicate_and_malformed_ids() -> None:
    for body in (
        b'{"data":[],"data":[{"id":"model"}]}',
        b'{"data":[{"id":42}]}',
        b'{"data":NaN}',
    ):
        client = OpenAICompatibleClient(
            AgentConfig(), transport=httpx.MockTransport(lambda _, payload=body: httpx.Response(200, content=payload))
        )
        try:
            with pytest.raises(LLMError):
                client.list_models()
        finally:
            client.close()
