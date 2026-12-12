"""Provider-neutral chat interface and shared HTTP handling.

All adapters talk to their APIs with ``httpx`` directly (no vendor SDKs), so
errors, timeouts and retries behave the same for every provider.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Literal, Protocol

import httpx

from deskagent.core.cancellation import CancellationToken
from deskagent.core.errors import EnvironmentProblem, PermissionDenied, TransientError

Role = Literal["system", "user", "assistant"]


@dataclass(frozen=True)
class ChatMessage:
    role: Role
    content: str
    images: tuple[bytes, ...] = ()   # JPEG screenshots the model should look at (user messages only)
    audio: tuple[tuple[bytes, str], ...] = ()  # (sound, mime type): a voice note to transcribe (Gemini only)


@dataclass(frozen=True)
class LLMResponse:
    text: str
    model: str
    latency_ms: int
    input_tokens: int | None = None
    output_tokens: int | None = None


class LLMClient(Protocol):
    provider_name: str
    model: str

    def complete(self, messages: list[ChatMessage], *, max_tokens: int = 1500,
                 temperature: float = 0.2, timeout: float = 90.0) -> LLMResponse: ...


def _error_detail(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text[:300]
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict):
        return str(error.get("message") or error)[:300]
    if error:
        return str(error)[:300]
    if isinstance(body, dict) and body.get("message"):
        return str(body["message"])[:300]
    return str(body)[:300]


class HttpLLMClient:
    """Base class: POST JSON, map HTTP failures to DeskAgent error classes."""

    def __init__(self, provider_name: str, model: str, api_key: str | None,
                 transport: httpx.BaseTransport | None = None) -> None:
        if not model:
            raise EnvironmentProblem(
                f"No model chosen for {provider_name}. Set a default model in Settings → AI providers.")
        if api_key and (any(ch.isspace() for ch in api_key) or not api_key.isascii()
                        or not api_key.isprintable()):
            raise EnvironmentProblem(
                f"The API key saved for {provider_name} contains spaces, line breaks or other characters "
                "that a key cannot have (was a whole command pasted?). Paste only the key in "
                "Settings → AI providers and save again.")
        self.provider_name = provider_name
        self.model = model
        self._api_key = api_key
        self._transport = transport

    def _post(self, url: str, headers: dict[str, str], payload: dict[str, Any],
              timeout: float) -> dict[str, Any]:
        return request_json("POST", url, self.provider_name, headers=headers, payload=payload,
                            timeout=timeout, transport=self._transport)


def request_json(method: str, url: str, provider_name: str, *, headers: dict[str, str],
                 payload: dict[str, Any] | None = None, params: dict[str, Any] | None = None,
                 timeout: float = 30.0, transport: httpx.BaseTransport | None = None) -> dict[str, Any]:
    """One HTTP call with DeskAgent's error classes for every failure."""
    try:
        with httpx.Client(transport=transport, timeout=timeout) as client:
            response = client.request(method, url, headers=headers, json=payload, params=params)
    except httpx.TimeoutException as exc:
        raise TransientError(f"{provider_name} did not answer in time.") from exc
    except httpx.TransportError as exc:
        raise TransientError(f"Could not reach {provider_name}: {exc}") from exc

    status = response.status_code
    if status < 400:
        try:
            return response.json()
        except ValueError as exc:
            raise TransientError(f"{provider_name} sent an unreadable reply.") from exc
    detail = _error_detail(response)
    if status in (401, 403):
        raise PermissionDenied(f"{provider_name} rejected the API key ({status}): {detail}")
    if status == 402:
        raise EnvironmentProblem(f"{provider_name}: out of credit ({status}): {detail}")
    if status == 404:
        raise EnvironmentProblem(f"{provider_name}: model or address not found ({status}): {detail}")
    if status == 429 or status >= 500:
        raise TransientError(f"{provider_name} is busy or failing ({status}): {detail}")
    raise EnvironmentProblem(f"{provider_name} refused the request ({status}): {detail}")


def complete_with_retry(llm: LLMClient, messages: list[ChatMessage], *,
                        token: CancellationToken | None = None, attempts: int = 5,
                        backoff: tuple[float, ...] = (5.0, 15.0, 30.0, 60.0), **kwargs: Any) -> LLMResponse:
    """Retry only transient failures (timeouts, 429, 5xx). Cancellation wakes the wait."""
    for attempt in range(1, attempts + 1):
        if token is not None:
            token.raise_if_cancelled()
        try:
            return llm.complete(messages, **kwargs)
        except TransientError:
            if attempt == attempts:
                raise
            delay = backoff[min(attempt - 1, len(backoff) - 1)]
            if token is not None:
                token.sleep(delay)
            else:
                time.sleep(delay)
    raise AssertionError("unreachable")
