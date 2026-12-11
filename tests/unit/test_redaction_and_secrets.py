import logging

import pytest

from deskagent.observability.log import configure_logging
from deskagent.security.redaction import MASK, Redactor
from deskagent.security.secrets import KnownSecret, MemorySecretBackend, SecretStore


@pytest.mark.parametrize(
    "secret",
    [
        "sk-proj-abcdefghijklmnopqrstuvwx1234",
        "sk-ant-api03-abcdefghijklmnopqrstuvwxyz",
        "AIzaSyA1234567890abcdefghijklmnopqrstu",
        "AQ.Ab8FAKE1234567890abcdefghijklmnopq",
        "123456789:AAH-abcdefghijklmnopqrstuvwxyz12345",
    ],
)
def test_known_key_shapes_are_masked_without_registration(secret):
    out = Redactor().redact(f"calling api with {secret} now")
    assert secret not in out and MASK in out


def test_bearer_and_key_value_pairs_are_masked():
    redactor = Redactor()
    assert "abc.def.ghi123" not in redactor.redact("Authorization: Bearer abc.def.ghi123")
    assert "hunter2pass" not in redactor.redact("password=hunter2pass")


def test_registered_secret_is_masked_anywhere():
    redactor = Redactor()
    redactor.register("my-local-model-key-42")
    assert redactor.redact("x my-local-model-key-42 y") == f"x {MASK} y"


def test_ordinary_text_is_untouched():
    text = "Open Excel and total column C for 2026"
    assert Redactor().redact(text) == text


def test_secret_store_round_trip_and_registers_for_redaction():
    redactor = Redactor()
    store = SecretStore(MemorySecretBackend(), "DeskAgentTest", redactor)
    store.set(KnownSecret.OPENAI_API_KEY, "  value-123456  ")
    assert store.get("openai_api_key") == "value-123456"
    assert redactor.redact("value-123456") == MASK
    assert store.status()["openai_api_key"] is True
    assert store.status()["telegram_bot_token"] is False
    store.delete("openai_api_key")
    assert store.get("openai_api_key") is None


@pytest.mark.parametrize("bad", ["", "Has Spaces", "UPPER", "a" * 65, "../x"])
def test_secret_names_are_validated(bad):
    store = SecretStore(MemorySecretBackend(), "svc", Redactor())
    with pytest.raises(ValueError):
        store.set(bad, "value")


def test_empty_secret_rejected():
    store = SecretStore(MemorySecretBackend(), "svc", Redactor())
    with pytest.raises(ValueError):
        store.set("openai_api_key", "   ")


def test_log_file_never_contains_secret(tmp_path):
    redactor = Redactor()
    redactor.register("super-secret-token-value")
    logger = configure_logging(tmp_path, "DEBUG", redactor, console=False)
    child = logging.getLogger("deskagent.test")
    child.info("token is %s", "super-secret-token-value")
    try:
        raise RuntimeError("failed with super-secret-token-value")
    except RuntimeError:
        child.exception("boom")
    for handler in logger.handlers:
        handler.flush()
    text = (tmp_path / "deskagent.log").read_text(encoding="utf-8")
    assert "super-secret-token-value" not in text
    assert text.count(MASK) >= 2
