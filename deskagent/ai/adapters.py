"""Adapters for each provider API."""

from __future__ import annotations

import time
from urllib.parse import urlparse

import httpx

from deskagent import APP_NAME
from deskagent.ai.base import ChatMessage, HttpLLMClient, LLMResponse
from deskagent.core.errors import PermissionDenied, TransientError

OPENAI_BASE = "https://api.openai.com/v1"
ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"



def _b64(data: bytes) -> str:
    import base64

    return base64.b64encode(data).decode("ascii")


def _openai_message(m) -> dict:
    if not m.images:
        return {"role": m.role, "content": m.content}
    parts: list[dict] = [{"type": "text", "text": m.content}]
    parts += [{"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{_b64(img)}"}}
              for img in m.images]
    return {"role": m.role, "content": parts}


def _anthropic_message(m) -> dict:
    if not m.images:
        return {"role": m.role, "content": m.content}
    parts: list[dict] = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                      "data": _b64(img)}} for img in m.images]
    parts.append({"type": "text", "text": m.content})
    return {"role": m.role, "content": parts}


def _gemini_parts(m) -> list[dict]:
    parts: list[dict] = [{"inline_data": {"mime_type": "image/jpeg", "data": _b64(img)}} for img in m.images]
    parts += [{"inline_data": {"mime_type": mime, "data": _b64(sound)}} for sound, mime in getattr(m, "audio", ())]
    parts.append({"text": m.content})
    return parts


class OpenAICompatibleClient(HttpLLMClient):
    """OpenAI, OpenRouter, Ollama Cloud, Ollama/LM Studio on this PC."""

    def __init__(self, provider_name: str, model: str, api_key: str | None,
                 base_url: str | None = None, transport: httpx.BaseTransport | None = None) -> None:
        super().__init__(provider_name, model, api_key, transport)
        self.base_url = (base_url or OPENAI_BASE).rstrip("/")

    def complete(self, messages: list[ChatMessage], *, max_tokens: int = 1500,
                 temperature: float = 0.2, timeout: float = 90.0) -> LLMResponse:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        if urlparse(self.base_url).hostname == "openrouter.ai":
            headers["X-Title"] = APP_NAME  # OpenRouter's optional app attribution
        payload = {
            "model": self.model,
            "messages": [_openai_message(m) for m in messages],
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        started = time.monotonic()
        body = self._post(f"{self.base_url}/chat/completions", headers, payload, timeout)
        try:
            text = body["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise TransientError(f"{self.provider_name} reply had no message: {str(body)[:200]}") from exc
        usage = body.get("usage") or {}
        return LLMResponse(text=text, model=body.get("model") or self.model,
                           latency_ms=int((time.monotonic() - started) * 1000),
                           input_tokens=usage.get("prompt_tokens"),
                           output_tokens=usage.get("completion_tokens"))


class AnthropicClient(HttpLLMClient):
    def complete(self, messages: list[ChatMessage], *, max_tokens: int = 1500,
                 temperature: float = 0.2, timeout: float = 90.0) -> LLMResponse:
        system = "\n\n".join(m.content for m in messages if m.role == "system")
        payload: dict = {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": [_anthropic_message(m) for m in messages if m.role != "system"],
        }
        if system:
            payload["system"] = system
        if not self._api_key:
            raise PermissionDenied(f"No API key is saved for {self.provider_name}. Open Settings → AI providers, "
                                   "select it, paste the key and click Save provider.")
        headers = {"x-api-key": self._api_key, "anthropic-version": ANTHROPIC_VERSION,
                   "content-type": "application/json"}
        started = time.monotonic()
        body = self._post(ANTHROPIC_URL, headers, payload, timeout)
        parts = [b.get("text", "") for b in body.get("content", []) if b.get("type") == "text"]
        usage = body.get("usage") or {}
        return LLMResponse(text="".join(parts), model=body.get("model") or self.model,
                           latency_ms=int((time.monotonic() - started) * 1000),
                           input_tokens=usage.get("input_tokens"),
                           output_tokens=usage.get("output_tokens"))


class GeminiClient(HttpLLMClient):
    def complete(self, messages: list[ChatMessage], *, max_tokens: int = 1500,
                 temperature: float = 0.2, timeout: float = 90.0) -> LLMResponse:
        system = "\n\n".join(m.content for m in messages if m.role == "system")
        payload: dict = {
            "contents": [
                {"role": "model" if m.role == "assistant" else "user", "parts": _gemini_parts(m)}
                for m in messages if m.role != "system"
            ],
            "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
        }
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        if not self._api_key:
            raise PermissionDenied(f"No API key is saved for {self.provider_name}. Open Settings → AI providers, "
                                   "select it, paste the key and click Save provider.")
        headers = {"x-goog-api-key": self._api_key, "Content-Type": "application/json"}
        started = time.monotonic()
        body = self._post(f"{GEMINI_BASE}/models/{self.model}:generateContent", headers, payload, timeout)
        try:
            parts = body["candidates"][0]["content"]["parts"]
        except (KeyError, IndexError, TypeError) as exc:
            reason = (body.get("promptFeedback") or {}).get("blockReason", "no candidates")
            raise TransientError(f"Gemini returned no answer ({reason}).") from exc
        usage = body.get("usageMetadata") or {}
        return LLMResponse(text="".join(p.get("text", "") for p in parts), model=self.model,
                           latency_ms=int((time.monotonic() - started) * 1000),
                           input_tokens=usage.get("promptTokenCount"),
                           output_tokens=usage.get("candidatesTokenCount"))
