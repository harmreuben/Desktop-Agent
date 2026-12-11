"""Runs only on Windows: proves secrets really go to Windows Credential Manager."""

import uuid

import pytest

from deskagent.security.redaction import Redactor
from deskagent.security.secrets import KeyringBackend, SecretStore


@pytest.mark.windows
def test_credential_manager_round_trip():
    backend = KeyringBackend()
    assert "Windows" in backend.backend_name or "WinVault" in backend.backend_name
    service = f"DeskAgentTest-{uuid.uuid4().hex[:8]}"
    store = SecretStore(backend, service, Redactor())
    try:
        store.set("openai_api_key", "test-value-123456")
        assert store.get("openai_api_key") == "test-value-123456"
    finally:
        store.delete("openai_api_key")
    assert store.get("openai_api_key") is None
