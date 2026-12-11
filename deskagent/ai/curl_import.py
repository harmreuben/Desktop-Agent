"""Reads a provider's example ``curl`` command and pulls out the key, model and address.

Works with the examples shown by Google AI Studio, OpenAI, OpenRouter,
Anthropic and Ollama, written for bash (\\), cmd (^) or PowerShell (`).
Everything happens locally; the snippet is never stored or logged.
"""

from __future__ import annotations

import json
import re
import shlex
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse

from deskagent.database.providers_repository import validate_api_key

_CHAT_SUFFIXES = ("/chat/completions", "/completions", "/responses", "/messages")
_HOST_NAMES = {
    "openrouter.ai": "OpenRouter",
    "ollama.com": "Ollama Cloud",
    "api.openai.com": "OpenAI",
    "api.anthropic.com": "Anthropic Claude",
    "generativelanguage.googleapis.com": "Google Gemini",
}
_PLACEHOLDER = re.compile(r"^\$\{?\w+\}?$|^\$env:\w+$|^<.*>$|^%\w+%$|YOUR_|API_KEY$", re.IGNORECASE)


@dataclass(frozen=True)
class ImportedProvider:
    name: str
    provider_type: str
    base_url: str | None
    model: str | None
    api_key: str | None  # None when the example only has a placeholder like $GEMINI_API_KEY


def looks_like_curl(text: str) -> bool:
    return (text or "").strip().lower().startswith("curl")


def _tokens(text: str) -> list[str]:
    joined = re.sub(r"[\\^`]\s*\r?\n", " ", text.strip())  # line continuations
    return shlex.split(joined.replace("\r\n", "\n").replace("\n", " "), posix=True)


def _key_or_none(raw: str | None) -> str | None:
    if not raw:
        return None
    raw = raw.strip()
    if _PLACEHOLDER.search(raw):
        return None
    return validate_api_key(raw)


def parse_curl(text: str) -> ImportedProvider:
    if not looks_like_curl(text):
        raise ValueError("Paste the example command that starts with curl.")
    try:
        tokens = _tokens(text)
    except ValueError as exc:
        raise ValueError(f"Could not read the command ({exc}). Copy the whole example again.") from exc

    url, headers, data = None, {}, None
    i = 1
    while i < len(tokens):
        tok = tokens[i]
        nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
        if tok in ("-H", "--header"):
            if ":" in nxt:
                name, value = nxt.split(":", 1)
                headers[name.strip().lower()] = value.strip()
            i += 2
            continue
        if tok in ("-d", "--data", "--data-raw", "--data-binary", "--json"):
            data = nxt
            i += 2
            continue
        if tok == "--url":
            url = nxt
            i += 2
            continue
        if tok in ("-X", "--request", "-u", "--user", "-o", "--output"):
            i += 2
            continue
        if tok.startswith(("http://", "https://")) and url is None:
            url = tok
        i += 1
    if not url:
        raise ValueError("No web address found in the command.")

    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    body_model = None
    if data:
        try:
            body = json.loads(data)
            body_model = body.get("model") if isinstance(body, dict) else None
        except ValueError:
            body_model = None

    auth = headers.get("authorization", "")
    bearer = auth[7:].strip() if auth.lower().startswith("bearer ") else None

    if host == "generativelanguage.googleapis.com":
        match = re.search(r"/models/([^/:]+)", parsed.path)
        key = headers.get("x-goog-api-key") or (parse_qs(parsed.query).get("key") or [None])[0]
        return ImportedProvider("Google Gemini", "gemini", None, match.group(1) if match else body_model,
                                _key_or_none(key))
    if host == "api.anthropic.com":
        return ImportedProvider("Anthropic Claude", "anthropic", None, body_model,
                                _key_or_none(headers.get("x-api-key")))
    if host == "api.openai.com":
        return ImportedProvider("OpenAI", "openai", None, body_model, _key_or_none(bearer))

    # Everything else is treated as OpenAI-compatible (OpenRouter, Ollama, LM Studio, ...).
    path = parsed.path.rstrip("/")
    for suffix in _CHAT_SUFFIXES:
        if path.endswith(suffix):
            path = path[: -len(suffix)]
            break
    if path in ("/api/chat", "/api/generate", "/api"):  # Ollama's native API → its OpenAI-compatible one
        path = "/v1"
    base = f"{parsed.scheme}://{parsed.netloc}{path}"
    name = _HOST_NAMES.get(host) or ("Ollama (local)" if parsed.port == 11434 else
                                     "LM Studio (local)" if parsed.port == 1234 else host)
    return ImportedProvider(name, "openai_compatible", base, body_model, _key_or_none(bearer))
