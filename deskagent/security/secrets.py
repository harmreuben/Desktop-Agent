"""Secret storage in the OS credential store.

On Windows, ``keyring`` uses Windows Credential Manager, which encrypts
values with DPAPI for the current Windows user. There is deliberately no
plain-text fallback: if no secure store exists, saving a secret fails.
"""

from __future__ import annotations

import re
import threading
from enum import StrEnum
from typing import Protocol

from deskagent.core.errors import SecretStoreUnavailable
from deskagent.security.redaction import Redactor, default_redactor

_NAME = re.compile(r"^[a-z0-9][a-z0-9_.\-]{0,63}$")


class KnownSecret(StrEnum):
    OPENAI_API_KEY = "openai_api_key"
    ANTHROPIC_API_KEY = "anthropic_api_key"
    GEMINI_API_KEY = "gemini_api_key"
    LOCAL_MODEL_API_KEY = "local_model_api_key"
    TELEGRAM_BOT_TOKEN = "telegram_bot_token"
    LOCAL_API_TOKEN = "local_api_token"
    APPROVAL_PIN = "approval_pin"


class SecretBackend(Protocol):
    def get(self, service: str, name: str) -> str | None: ...
    def set(self, service: str, name: str, value: str) -> None: ...
    def delete(self, service: str, name: str) -> None: ...


class KeyringBackend:
    """Windows Credential Manager (or the OS equivalent) via ``keyring``."""

    def __init__(self) -> None:
        import keyring
        from keyring.backends import fail

        backend = keyring.get_keyring()
        if isinstance(backend, fail.Keyring) or "fail" in type(backend).__module__:
            raise SecretStoreUnavailable(
                "No secure credential store is available. On Windows this is Credential Manager."
            )
        self._keyring = keyring
        self.backend_name = f"{type(backend).__module__}.{type(backend).__name__}"

    def get(self, service: str, name: str) -> str | None:
        return self._keyring.get_password(service, name)

    def set(self, service: str, name: str, value: str) -> None:
        self._keyring.set_password(service, name, value)

    def delete(self, service: str, name: str) -> None:
        from keyring.errors import PasswordDeleteError

        try:
            self._keyring.delete_password(service, name)
        except PasswordDeleteError:
            pass  # already absent


class MemorySecretBackend:
    """For tests only. Never used by the application."""

    def __init__(self) -> None:
        self._data: dict[tuple[str, str], str] = {}
        self._lock = threading.Lock()

    def get(self, service: str, name: str) -> str | None:
        with self._lock:
            return self._data.get((service, name))

    def set(self, service: str, name: str, value: str) -> None:
        with self._lock:
            self._data[(service, name)] = value

    def delete(self, service: str, name: str) -> None:
        with self._lock:
            self._data.pop((service, name), None)


class SecretStore:
    def __init__(
        self, backend: SecretBackend, service: str, redactor: Redactor = default_redactor
    ) -> None:
        self._backend = backend
        self._service = service
        self._redactor = redactor

    @staticmethod
    def _check_name(name: str) -> str:
        name = str(name)
        if not _NAME.match(name):
            raise ValueError(
                "Secret names use lowercase letters, digits, '_', '.', '-' (max 64 characters)."
            )
        return name

    def get(self, name: str) -> str | None:
        value = self._backend.get(self._service, self._check_name(name))
        self._redactor.register(value)  # make sure it can never be logged
        return value

    def set(self, name: str, value: str) -> None:
        value = (value or "").strip()
        if not value:
            raise ValueError("Secret value cannot be empty.")
        self._redactor.register(value)
        self._backend.set(self._service, self._check_name(name), value)

    def delete(self, name: str) -> None:
        self._backend.delete(self._service, self._check_name(name))

    def has(self, name: str) -> bool:
        return self.get(name) is not None

    def status(self) -> dict[str, bool]:
        """Which known secrets are set. Never returns values."""
        return {secret.value: self.has(secret.value) for secret in KnownSecret}
