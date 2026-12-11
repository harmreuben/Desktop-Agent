"""Works out the provider from an API key and lists the models that key can use.

Detection only looks at how the key starts. The key is never sent to a
service to "try it out": it only goes to the provider it was detected (or
chosen) for.
"""

from __future__ import annotations

from urllib.parse import urlparse

import httpx

from deskagent.ai.adapters import ANTHROPIC_VERSION, GEMINI_BASE, OPENAI_BASE
from deskagent.ai.base import request_json
from deskagent.core.errors import EnvironmentProblem

# Most specific prefixes first.
KEY_PREFIXES: list[tuple[str, str]] = [
    ("sk-or-", "OpenRouter"),
    ("sk-ant-", "Anthropic Claude"),
    ("AIza", "Google Gemini"),
    ("AQ.", "Google Gemini"),  # newer Google AI Studio key format
    ("sk-", "OpenAI"),
]

# Names that are clearly not chat models.
_NOT_CHAT = ("embed", "embedding", "tts", "whisper", "dall-e", "image", "imagen", "veo", "audio",
             "moderation", "transcribe", "realtime", "aqa", "search", "rerank", "computer-use")
# Fast, inexpensive models suit an agent that makes many small calls.
_PREFERRED = ("flash-latest", "flash", "mini", "haiku", "small", "fast")


def version_of(name: str) -> float:
    """'-latest' aliases count as newest; otherwise the first number in the name (gemini-3.5 → 3.5)."""
    if "latest" in name.lower():
        return 999.0
    import re

    match = re.search(r"(\d+(?:\.\d+)?)", name)
    return float(match.group(1)) if match else 0.0


def newest_first(models: list[str]) -> list[str]:
    return sorted(models, key=lambda m: (-version_of(m), m))


def detect_provider(api_key: str) -> str | None:
    """Preset name for the key, or None if its format is not recognised (e.g. Ollama Cloud keys)."""
    key = (api_key or "").strip()
    for prefix, preset in KEY_PREFIXES:
        if key.startswith(prefix):
            return preset
    return None


def is_chat_model(name: str) -> bool:
    lowered = name.lower()
    return not any(word in lowered for word in _NOT_CHAT)


def suggest_model(models: list[str]) -> str | None:
    """A sensible default to pre-select. The user can always choose another."""
    chat = [m for m in models if is_chat_model(m)]
    if not chat:
        return None
    for word in _PREFERRED:
        matches = sorted((m for m in chat if word in m.lower()),
                         key=lambda m: ("preview" in m.lower() or "exp" in m.lower(),
                                        -version_of(m), len(m), m))
        if matches:
            return matches[0]
    return chat[0]


def _openai_style(base_url: str, api_key: str | None, name: str,
                  transport: httpx.BaseTransport | None) -> list[str]:
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    try:
        body = request_json("GET", f"{base_url.rstrip('/')}/models", name, headers=headers,
                            transport=transport)
        return [str(m["id"]) for m in body.get("data", []) if m.get("id")]
    except EnvironmentProblem:
        # Ollama servers (local or ollama.com) also offer their native list.
        parsed = urlparse(base_url)
        if parsed.hostname not in ("ollama.com", "localhost", "127.0.0.1"):
            raise
        root = f"{parsed.scheme}://{parsed.netloc}"
        body = request_json("GET", f"{root}/api/tags", name, headers=headers, transport=transport)
        return [str(m.get("name") or m.get("model")) for m in body.get("models", [])]


def list_models(provider_type: str, base_url: str | None, api_key: str | None, provider_name: str,
                transport: httpx.BaseTransport | None = None) -> list[str]:
    """Models this key can use, sorted, chat models only."""
    if provider_type in ("openai", "openai_compatible"):
        if provider_type == "openai_compatible" and not base_url:
            raise EnvironmentProblem("A base URL is needed to look up models.")
        models = _openai_style(base_url or OPENAI_BASE, api_key, provider_name, transport)
    elif provider_type == "gemini":
        body = request_json("GET", f"{GEMINI_BASE}/models", provider_name,
                            headers={"x-goog-api-key": api_key or ""}, params={"pageSize": 1000},
                            transport=transport)
        models = [m["name"].removeprefix("models/") for m in body.get("models", [])
                  if "generateContent" in (m.get("supportedGenerationMethods") or [])]
    elif provider_type == "anthropic":
        body = request_json("GET", "https://api.anthropic.com/v1/models", provider_name,
                            headers={"x-api-key": api_key or "", "anthropic-version": ANTHROPIC_VERSION},
                            params={"limit": 1000}, transport=transport)
        models = [m["id"] for m in body.get("data", []) if m.get("id")]
    else:
        raise EnvironmentProblem(f"Cannot list models for provider type '{provider_type}'.")
    models = newest_first(list({m for m in models if m and is_chat_model(m)}))
    if not models:
        raise EnvironmentProblem(f"{provider_name} returned no chat models for this key.")
    return models
