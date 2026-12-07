"""Minimal OpenAI-compatible chat adapter for local Ollama endpoints."""
from __future__ import annotations

import json
import re
from typing import Any, Sequence

import httpx

from oikentic.budget import (
    completion_reserve_tokens,
    estimate_messages_tokens,
    input_budget_tokens,
)
from oikentic.config import AgentConfig


class LLMError(RuntimeError):
    """Raised for model transport, protocol, or response errors."""


MAX_CHAT_RESPONSE_BYTES = 4_000_000
MAX_MODELS_RESPONSE_BYTES = 1_000_000
MAX_MODEL_IDS = 500


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Reject duplicate JSON fields in untrusted API responses."""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON response field: {key}")
        result[key] = value
    return result


def _reject_json_constant(value: str) -> None:
    """Reject non-standard NaN/Infinity values in API responses."""
    raise ValueError(f"Non-standard JSON constant: {value}")


class OpenAICompatibleClient:
    """Call a single configured OpenAI-compatible endpoint without proxy inheritance."""

    def __init__(self, config: AgentConfig, transport: httpx.BaseTransport | None = None) -> None:
        self.config = config
        self.base_url = config.base_url.rstrip("/")
        self.timeout = httpx.Timeout(
            connect=min(10.0, float(config.request_timeout)),
            read=float(config.request_timeout), write=30.0, pool=10.0,
        )
        self._client = httpx.Client(
            timeout=self.timeout,
            trust_env=False,
            follow_redirects=False,
            transport=transport,
            headers={"Authorization": f"Bearer {config.api_key}"} if config.api_key else {},
        )

    def close(self) -> None:
        """Close the underlying HTTP connection pool."""
        self._client.close()

    def chat(self, messages: Sequence[dict[str, str]], json_mode: bool = True) -> str:
        """Send chat messages and return assistant content as plain text."""
        if not messages:
            raise ValueError("قائمة الرسائل فارغة / Messages cannot be empty")
        normalized: list[dict[str, str]] = []
        for message in messages:
            role = message.get("role")
            content = message.get("content")
            if role not in {"system", "user", "assistant"} or not isinstance(content, str):
                raise ValueError("رسالة غير صالحة / Invalid chat message")
            normalized.append({"role": role, "content": content})
        if estimate_messages_tokens(normalized) > input_budget_tokens(self.config.max_context_tokens):
            raise ValueError("حجم الرسائل يتجاوز ميزانية السياق / Messages exceed context budget")
        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": normalized,
            "temperature": float(self.config.temperature),
            "stream": False,
            "max_tokens": completion_reserve_tokens(self.config.max_context_tokens),
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        try:
            with self._client.stream(
                "POST", f"{self.base_url}/chat/completions", json=payload
            ) as response:
                if response.headers.get("content-length", "").isdigit() and int(
                    response.headers["content-length"]
                ) > MAX_CHAT_RESPONSE_BYTES:
                    raise LLMError("استجابة النموذج كبيرة جداً / Model response is too large")
                response_body = bytearray()
                for chunk in response.iter_bytes():
                    if len(response_body) + len(chunk) > MAX_CHAT_RESPONSE_BYTES:
                        raise LLMError(
                            "استجابة النموذج تجاوزت الحد / Model response exceeded size limit"
                        )
                    response_body.extend(chunk)
                if response.is_error:
                    detail = bytes(response_body[:1000]).decode("utf-8", errors="replace")
                    raise LLMError(f"استجابة HTTP غير ناجحة {response.status_code} / HTTP error: {detail}")
            body = json.loads(
                response_body,
                object_pairs_hook=_unique_json_object,
                parse_constant=_reject_json_constant,
            )
            if not isinstance(body, dict):
                raise TypeError("Response root must be an object")
            choices = body.get("choices")
            if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                raise TypeError("Response choices must be a non-empty array")
            message = choices[0].get("message")
            if not isinstance(message, dict):
                raise TypeError("Response message must be an object")
            content = message.get("content")
        except LLMError:
            raise
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, RecursionError) as exc:
            detail = str(exc)
            raise LLMError(f"تعذر الاتصال بالنموذج / Model request failed: {detail}") from exc
        if not isinstance(content, str) or not content.strip():
            raise LLMError("أعاد النموذج استجابة فارغة / Model returned empty content")
        if len(content) > 32_000:
            raise LLMError("استجابة النموذج تتجاوز حد المخطط / Model content exceeds planner limit")
        return content

    def list_models(self) -> list[str]:
        """Return model IDs reported by the configured OpenAI-compatible server."""
        try:
            with self._client.stream("GET", f"{self.base_url}/models") as response:
                if response.headers.get("content-length", "").isdigit() and int(
                    response.headers["content-length"]
                ) > MAX_MODELS_RESPONSE_BYTES:
                    raise LLMError("قائمة النماذج كبيرة جداً / Models response is too large")
                response_body = bytearray()
                for chunk in response.iter_bytes():
                    if len(response_body) + len(chunk) > MAX_MODELS_RESPONSE_BYTES:
                        raise LLMError("قائمة النماذج تجاوزت الحد / Models response exceeded size limit")
                    response_body.extend(chunk)
                if response.is_error:
                    raise LLMError(f"HTTP {response.status_code} / Could not list models")
            body = json.loads(
                response_body,
                object_pairs_hook=_unique_json_object,
                parse_constant=_reject_json_constant,
            )
            if not isinstance(body, dict):
                raise TypeError("Models response root must be an object")
            data = body.get("data", [])
            if not isinstance(data, list) or len(data) > MAX_MODEL_IDS:
                raise TypeError("Invalid or oversized models data")
            model_ids: list[str] = []
            for item in data:
                if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                    raise TypeError("Every model entry must contain a string id")
                model_id = item["id"].strip()
                if not model_id or len(model_id) > 256:
                    raise TypeError("Invalid model id")
                model_ids.append(model_id)
            return list(dict.fromkeys(model_ids))
        except LLMError:
            raise
        except (httpx.HTTPError, ValueError, KeyError, TypeError, RecursionError) as exc:
            raise LLMError(f"تعذر جلب النماذج / Could not list models: {exc}") from exc


# Backwards-friendly public name: the transport protocol is OpenAI-compatible.
OllamaAdapter = OpenAICompatibleClient



def parse_action(raw: str) -> dict[str, Any]:
    """Parse a JSON action object, including responses wrapped in a JSON fence."""

    if not isinstance(raw, str) or not raw.strip() or len(raw) > 64_000:
        raise ValueError("Model action must be non-empty text within 64 KB")
    match = re.search(r"```(?:json)?\s*(.*?)```", raw, re.IGNORECASE | re.DOTALL)
    candidate = match.group(1).strip() if match else raw.strip()
    try:
        result = json.loads(
            candidate,
            object_pairs_hook=_unique_json_object,
            parse_constant=_reject_json_constant,
        )
    except (json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise ValueError(f"Invalid action JSON: {exc}") from exc
    if not isinstance(result, dict):
        raise ValueError("Model action must be a JSON object")
    action = result.get("action")
    if not isinstance(action, str) or not action.strip() or len(action) > 128:
        raise ValueError("Model action must contain a non-empty string 'action'")
    return result


class LLMClient:
    """Small OpenAI-compatible chat client for Ollama and local model servers."""

    def __init__(
        self, base_url: str, model: str, api_key: str = "ollama",
        timeout: float = 180, temperature: float = 0.2,
    ) -> None:
        import math

        parsed = httpx.URL(base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.host or parsed.userinfo:
            raise ValueError("base_url must be an HTTP(S) URL without embedded credentials")
        if parsed.query or parsed.fragment:
            raise ValueError("base_url cannot include a query string or fragment")
        if not isinstance(model, str) or not model.strip() or len(model) > 256:
            raise ValueError("model must be a non-empty string of at most 256 characters")
        if not isinstance(api_key, str) or any(ord(char) < 32 for char in api_key):
            raise ValueError("api_key must be a string without control characters")
        if (
            isinstance(timeout, bool) or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout) or timeout <= 0
        ):
            raise ValueError("timeout must be a positive finite number")
        if (
            isinstance(temperature, bool) or not isinstance(temperature, (int, float))
            or not math.isfinite(temperature) or not 0 <= temperature <= 2
        ):
            raise ValueError("temperature must be between 0 and 2")
        self.base_url = str(parsed).rstrip("/")
        self.model = model.strip()
        self.temperature = float(temperature)
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._client = httpx.Client(
            timeout=httpx.Timeout(float(timeout)), trust_env=False,
            follow_redirects=False, headers=headers,
        )

    def chat(self, messages: Sequence[dict[str, str]], json_mode: bool = False) -> str:
        """Send one non-streaming chat completion and return assistant text."""
        if (
            not isinstance(messages, Sequence) or isinstance(messages, (str, bytes))
            or not messages or len(messages) > 100
        ):
            raise ValueError("messages must be a non-empty sequence of at most 100 messages")
        normalized: list[dict[str, str]] = []
        for message in messages:
            if (
                not isinstance(message, dict)
                or message.get("role") not in {"system", "user", "assistant"}
                or not isinstance(message.get("content"), str)
            ):
                raise ValueError("Each message must contain a supported role and string content")
            normalized.append({"role": message["role"], "content": message["content"]})
        if sum(len(item["content"]) for item in normalized) > 2_000_000:
            raise ValueError("Chat messages exceed the 2 MB input limit")
        payload: dict[str, Any] = {
            "model": self.model, "messages": normalized,
            "temperature": self.temperature, "stream": False,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        body = bytearray()
        try:
            with self._client.stream(
                "POST", f"{self.base_url}/chat/completions", json=payload
            ) as response:
                content_length = response.headers.get("content-length", "")
                if content_length.isdigit() and int(content_length) > MAX_CHAT_RESPONSE_BYTES:
                    raise LLMError("Model response exceeds the 4 MB limit")
                for chunk in response.iter_bytes():
                    if len(body) + len(chunk) > MAX_CHAT_RESPONSE_BYTES:
                        raise LLMError("Model response exceeds the 4 MB limit")
                    body.extend(chunk)
                if response.is_error:
                    detail = bytes(body[:1000]).decode("utf-8", errors="replace")
                    raise LLMError(f"HTTP {response.status_code}: {detail}")
            result = json.loads(
                bytes(body), object_pairs_hook=_unique_json_object,
                parse_constant=_reject_json_constant,
            )
            message = result["choices"][0]["message"]
            content = message["content"]
            if not isinstance(content, str) or not content.strip():
                raise ValueError("Response content is empty or not text")
            return content
        except LLMError:
            raise
        except (
            httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, RecursionError
        ) as exc:
            raise LLMError(f"OpenAI-compatible chat request failed: {exc}") from exc

    def close(self) -> None:
        """Close the HTTP connection pool."""
        self._client.close()

    def __enter__(self) -> "LLMClient":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()
