"""AI provider configuration (``ai_providers``). Keys live in Credential Manager."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from deskagent.core.clock import utc_now_iso
from deskagent.database.connection import Database

PROVIDER_TYPES = ("openai", "anthropic", "gemini", "openai_compatible")
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


@dataclass(frozen=True)
class ProviderPreset:
    label: str
    provider_type: str
    base_url: str | None
    model_hint: str
    needs_key: bool = True


# OpenRouter uses the OpenAI-compatible API, so it is an "openai_compatible" provider.
PRESETS: dict[str, ProviderPreset] = {
    "OpenRouter": ProviderPreset("OpenRouter", "openai_compatible", "https://openrouter.ai/api/v1",
                                 "provider/model, e.g. as listed on openrouter.ai/models"),
    # Ollama's hosted models through its OpenAI-compatible API; key from ollama.com/settings/keys.
    "Ollama Cloud": ProviderPreset("Ollama Cloud", "openai_compatible", "https://ollama.com/v1",
                                   "cloud model name as listed on ollama.com, e.g. gemma4:31b"),
    "OpenAI": ProviderPreset("OpenAI", "openai", None, "model name from your OpenAI account"),
    "Anthropic Claude": ProviderPreset("Anthropic Claude", "anthropic", None,
                                       "model name from the Anthropic console"),
    "Google Gemini": ProviderPreset("Google Gemini", "gemini", None,
                                    "model name from Google AI Studio"),
    "Ollama (local)": ProviderPreset("Ollama (local)", "openai_compatible",
                                     "http://localhost:11434/v1", "a model you pulled, e.g. llama3.1",
                                     needs_key=False),
    "LM Studio (local)": ProviderPreset("LM Studio (local)", "openai_compatible",
                                       "http://localhost:1234/v1", "the model loaded in LM Studio",
                                       needs_key=False),
}


@dataclass(frozen=True)
class Provider:
    id: int
    name: str
    provider_type: str
    base_url: str | None
    default_model: str | None
    secret_name: str
    is_enabled: bool
    is_default: bool
    priority: int
    fallback_model: str | None = None

    @classmethod
    def from_row(cls, row: Any) -> Provider:
        return cls(row["id"], row["name"], row["provider_type"], row["base_url"],
                   row["default_model"], row["secret_name"], bool(row["is_enabled"]),
                   bool(row["is_default"]), row["priority"],
                   row["fallback_model"] if "fallback_model" in row.keys() else None)


def needs_api_key(provider: Provider) -> bool:
    """Local model servers (localhost) usually run without a key."""
    if not provider.base_url:
        return True
    return urlparse(provider.base_url).hostname not in _LOCAL_HOSTS


def validate_api_key(value: str) -> str:
    """Accepts a bare API key only. Catches pasted commands, URLs and line breaks."""
    key = (value or "").strip().strip('"').strip("'")
    if not key:
        raise ValueError("Paste the API key.")
    lowered = key.lower()
    if lowered.startswith(("curl", "http://", "https://")) or "generativelanguage" in lowered:
        raise ValueError("That looks like a whole command or web address. Paste only the key itself "
                         "(Gemini keys start with AIza… or AQ.…), or use Paste example code.")
    if any(ch.isspace() for ch in key) or not key.isascii() or not key.isprintable():
        raise ValueError("An API key has no spaces, line breaks or special characters. Copy just the key.")
    if len(key) < 8 or len(key) > 512:
        raise ValueError("That is not a valid API key length.")
    return key


def secret_name_for(provider_id: int) -> str:
    return f"provider.{provider_id}.api_key"


def validate_base_url(url: str | None) -> str | None:
    """HTTPS required, except plain HTTP to this computer (local model servers)."""
    if url is None or not url.strip():
        return None
    url = url.strip().rstrip("/")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Base URL must start with https:// and include a host name.")
    if parsed.scheme == "http" and parsed.hostname not in _LOCAL_HOSTS:
        raise ValueError("Use https:// for remote providers. Plain http:// is only allowed for localhost.")
    return url


class ProviderRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def list(self) -> list[Provider]:
        with self._db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM ai_providers ORDER BY is_default DESC, priority, name"
            ).fetchall()
        return [Provider.from_row(r) for r in rows]

    def get(self, provider_id: int) -> Provider:
        with self._db.connection() as conn:
            row = conn.execute("SELECT * FROM ai_providers WHERE id = ?", (provider_id,)).fetchone()
        if row is None:
            raise LookupError(f"Provider {provider_id} does not exist.")
        return Provider.from_row(row)

    def default(self) -> Provider | None:
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM ai_providers WHERE is_default = 1 AND is_enabled = 1"
            ).fetchone()
        return None if row is None else Provider.from_row(row)

    def save(
        self,
        *,
        name: str,
        provider_type: str,
        base_url: str | None,
        default_model: str | None,
        is_enabled: bool = True,
        is_default: bool = False,
        priority: int = 100,
        provider_id: int | None = None,
        fallback_model: str | None = None,
    ) -> int:
        """Create (provider_id=None) or update a provider. Returns its id."""
        name = (name or "").strip()
        if not name or len(name) > 60:
            raise ValueError("Give the provider a name (up to 60 characters).")
        if provider_type not in PROVIDER_TYPES:
            raise ValueError(f"Unknown provider type '{provider_type}'.")
        # Only OpenAI-compatible providers use a base URL; the others have fixed addresses.
        base_url = validate_base_url(base_url) if provider_type == "openai_compatible" else None
        if provider_type == "openai_compatible" and not base_url:
            raise ValueError("OpenAI-compatible providers (OpenRouter, Ollama, ...) need a base URL.")
        model = (default_model or "").strip() or None
        fallback = (fallback_model or "").strip() or None
        if fallback and fallback == model:
            fallback = None  # a backup identical to the main model adds nothing
        now = utc_now_iso()
        with self._db.transaction() as conn:
            clash = conn.execute(
                "SELECT id FROM ai_providers WHERE name = ? AND id IS NOT ?", (name, provider_id)
            ).fetchone()
            if clash:
                raise ValueError(f"A provider named '{name}' already exists.")
            if is_default:
                conn.execute("UPDATE ai_providers SET is_default = 0 WHERE is_default = 1")
            if provider_id is None:
                cur = conn.execute(
                    "INSERT INTO ai_providers (name, provider_type, base_url, default_model, "
                    "is_enabled, is_default, priority, fallback_model) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (name, provider_type, base_url, model, int(is_enabled), int(is_default), priority,
                     fallback),
                )
                provider_id = int(cur.lastrowid)
                conn.execute("UPDATE ai_providers SET secret_name = ? WHERE id = ?",
                             (secret_name_for(provider_id), provider_id))
            else:
                cur = conn.execute(
                    "UPDATE ai_providers SET name = ?, provider_type = ?, base_url = ?, "
                    "default_model = ?, is_enabled = ?, is_default = ?, priority = ?, updated_at = ?, "
                    "fallback_model = ? WHERE id = ?",
                    (name, provider_type, base_url, model, int(is_enabled), int(is_default),
                     priority, now, fallback, provider_id),
                )
                if cur.rowcount == 0:
                    raise LookupError(f"Provider {provider_id} does not exist.")
            # The first enabled provider becomes the default automatically.
            has_default = conn.execute(
                "SELECT 1 FROM ai_providers WHERE is_default = 1").fetchone()
            if not has_default and is_enabled:
                conn.execute("UPDATE ai_providers SET is_default = 1 WHERE id = ?", (provider_id,))
        return provider_id

    def set_default(self, provider_id: int) -> Provider:
        """Make one provider the default (and switch it on); the others stay as they are, but not default."""
        self.get(provider_id)
        with self._db.connection() as conn:
            conn.execute("UPDATE ai_providers SET is_default = 0 WHERE id != ?", (provider_id,))
            conn.execute("UPDATE ai_providers SET is_default = 1, is_enabled = 1 WHERE id = ?", (provider_id,))
        return self.get(provider_id)

    def delete(self, provider_id: int) -> Provider:
        provider = self.get(provider_id)
        with self._db.connection() as conn:
            conn.execute("DELETE FROM ai_providers WHERE id = ?", (provider_id,))
        return provider
