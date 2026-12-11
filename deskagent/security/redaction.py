"""Removes secrets from any text before it reaches logs, the DB or Telegram."""

from __future__ import annotations

import re
import threading

MASK = "[REDACTED]"

# Common credential shapes, caught even if never registered.
_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bsk-(?:proj-|ant-[a-z0-9]+-)?[A-Za-z0-9_\-]{16,}"), MASK),   # OpenAI / Anthropic
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}"), MASK),                          # Google API keys
    (re.compile(r"\bAQ\.[0-9A-Za-z_\-]{20,}"), MASK),                          # newer Google AI Studio keys
    (re.compile(r"\b\d{6,12}:[A-Za-z0-9_\-]{30,}\b"), MASK),                    # Telegram bot tokens
    (re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._\-~+/]{10,}=*"), r"\1" + MASK),  # Authorization headers
    (re.compile(r"(?i)\b(api[_-]?key|token|password|secret)(\s*[=:]\s*)(\"?)[^\s\"',;]{6,}"),
     r"\1\2\3" + MASK),
]


class Redactor:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._secrets: set[str] = set()

    def register(self, value: str | None) -> None:
        """Remember an exact secret value so it is masked wherever it appears."""
        if value and len(value) >= 4:
            with self._lock:
                self._secrets.add(value)

    def forget(self, value: str | None) -> None:
        if value:
            with self._lock:
                self._secrets.discard(value)

    def redact(self, text: str) -> str:
        if not text:
            return text
        with self._lock:
            secrets = sorted(self._secrets, key=len, reverse=True)
        for secret in secrets:
            if secret in text:
                text = text.replace(secret, MASK)
        for pattern, replacement in _PATTERNS:
            text = pattern.sub(replacement, text)
        return text


# Shared instance used by logging and the secret store.
default_redactor = Redactor()
