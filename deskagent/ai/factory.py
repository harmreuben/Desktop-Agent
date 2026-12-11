"""Builds an LLM client from the saved provider settings."""

from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass
from datetime import datetime

import httpx

from deskagent.ai.adapters import AnthropicClient, GeminiClient, OpenAICompatibleClient
from deskagent.ai.base import ChatMessage, LLMClient, LLMResponse
from deskagent.bootstrap import AppContext
from deskagent.core.errors import AgentError, EnvironmentProblem, PermissionDenied, TransientError, classify
from deskagent.database.providers_repository import Provider, ProviderRepository, needs_api_key


log = logging.getLogger("deskagent.ai")
_REPLACEMENT = re.compile(r"use (?:models/)?([A-Za-z0-9][\w.\-:/]+)", re.IGNORECASE)


def suggested_replacement(message: str) -> str | None:
    """Model named in a provider's 'no longer available, use X instead' error."""
    if "no longer available" not in message.lower() and "deprecated" not in message.lower():
        return None
    match = _REPLACEMENT.search(message)
    return match.group(1).rstrip(".,") if match else None


def _switch_worthy(exc: AgentError) -> bool:
    """Busy, down, retired, or its key refused/missing: the next service in the chain can still answer."""
    text = str(exc).lower()
    return (isinstance(exc, (TransientError, PermissionDenied)) or "not found" in text
            or "no longer available" in text or "out of credit" in text)


class FallbackClient:
    """Tries the main model; if it is busy or retired, answers with the backup model."""

    def __init__(self, primary: LLMClient, backup: LLMClient) -> None:
        self.primary = primary
        self.backup = backup
        self.provider_name = primary.provider_name
        self.model = primary.model

    def complete(self, messages: list[ChatMessage], **kwargs) -> LLMResponse:
        try:
            return self.primary.complete(messages, **kwargs)
        except AgentError as exc:
            same_service = getattr(self.backup, "provider_name", None) == getattr(self.primary, "provider_name", None)
            if not _switch_worthy(exc) or (isinstance(exc, PermissionDenied) and same_service):
                raise  # a refused key is the same key for this service's other model
            log.warning("%s unavailable (%s); using backup %s · %s", self.primary.model, exc,
                        getattr(self.backup, "provider_name", "?"), self.backup.model)
            return self.backup.complete(messages, **kwargs)


def _single_client(provider: Provider, model: str, api_key: str | None,
                   transport: httpx.BaseTransport | None) -> LLMClient:
    if provider.provider_type in ("openai", "openai_compatible"):
        return OpenAICompatibleClient(provider.name, model, api_key, provider.base_url, transport)
    if provider.provider_type == "anthropic":
        return AnthropicClient(provider.name, model, api_key, transport)
    if provider.provider_type == "gemini":
        return GeminiClient(provider.name, model, api_key, transport)
    raise EnvironmentProblem(f"Unsupported provider type '{provider.provider_type}'.")


def client_for(provider: Provider, api_key: str | None,
               transport: httpx.BaseTransport | None = None) -> LLMClient:
    model = provider.default_model or ""
    if needs_api_key(provider) and not api_key:
        raise EnvironmentProblem(
            f"No API key saved for {provider.name}. Add it in Settings → AI providers.")
    primary = _single_client(provider, model, api_key, transport)
    if provider.fallback_model:
        return FallbackClient(primary, _single_client(provider, provider.fallback_model, api_key, transport))
    return primary


USAGE_KEY = "ai.usage"
_usage_lock = threading.Lock()


def record_usage(ctx: AppContext, provider: str, ok: bool, tokens: int = 0, busy: bool = False) -> None:
    """Count one request per service per day (kept for 7 days): requests, failures, times it was busy, tokens."""
    prefs = getattr(ctx, "preferences", None)
    if prefs is None:
        return
    day = datetime.now().strftime("%Y-%m-%d")
    with _usage_lock:
        data = prefs.get(USAGE_KEY) or {}
        if not isinstance(data, dict):
            data = {}
        today = data.setdefault(day, {})
        row = today.setdefault(provider, {"requests": 0, "failed": 0, "busy": 0, "tokens": 0})
        row["requests"] += 1
        row["failed"] += 0 if ok else 1
        row["busy"] += 1 if busy else 0
        row["tokens"] += int(tokens or 0)
        for old in sorted(data)[:-7]:
            data.pop(old, None)
        prefs.set(USAGE_KEY, data, "ai")


def usage_today(ctx: AppContext) -> dict[str, dict[str, int]]:
    data = ctx.preferences.get(USAGE_KEY) or {}
    return data.get(datetime.now().strftime("%Y-%m-%d"), {}) if isinstance(data, dict) else {}


def usage_lines(ctx: AppContext) -> list[str]:
    """Short lines for /status and Settings, with a warning when a service keeps hitting its limit."""
    lines = []
    for name, row in sorted(usage_today(ctx).items()):
        text = f"{name}: {row['requests']} request(s) today"
        if row.get("tokens"):
            text += f", {row['tokens']:,} tokens"
        if row.get("busy"):
            text += f" · ⚠ hit its limit {row['busy']} time(s)"
        lines.append(text)
    return lines


class CountingClient:
    """Counts every request a service answers or refuses (see record_usage)."""

    def __init__(self, inner: LLMClient, ctx: AppContext) -> None:
        self.inner, self.ctx = inner, ctx
        self.provider_name = inner.provider_name
        self.model = inner.model

    def complete(self, messages: list[ChatMessage], **kwargs) -> LLMResponse:
        try:
            reply = self.inner.complete(messages, **kwargs)
        except AgentError as exc:
            record_usage(self.ctx, self.provider_name, False, busy=isinstance(exc, TransientError))
            raise
        record_usage(self.ctx, self.provider_name, True,
                     (reply.input_tokens or 0) + (reply.output_tokens or 0))
        return reply


def provider_client(ctx: AppContext, provider: Provider,
                    transport: httpx.BaseTransport | None = None) -> LLMClient:
    key = ctx.secrets.get(provider.secret_name) if ctx.secrets is not None else None
    client = client_for(provider, key, transport)
    return CountingClient(client, ctx) if getattr(ctx, "preferences", None) is not None else client


BACKUP_PROVIDER_KEY = "ai.backup_provider_id"   # older single backup (still honoured)
BACKUP_CHAIN_KEY = "ai.backup_chain"            # ordered list of provider ids
QUICK_MODEL_KEY = "ai.quick_model"              # a cheaper model of the default service, for short jobs


def backup_chain_ids(ctx: AppContext) -> list[int]:
    prefs = getattr(ctx, "preferences", None)
    if prefs is None:
        return []
    raw = prefs.get(BACKUP_CHAIN_KEY)
    ids = [int(x) for x in raw] if isinstance(raw, list) else []
    single = prefs.get(BACKUP_PROVIDER_KEY)
    if single and int(single) not in ids:
        ids.insert(0, int(single))
    return ids


def backup_providers(ctx: AppContext) -> list[Provider]:
    """The services that answer, in order, when the default one is busy (rate limit), down or has retired its
    model. Each is a separate service with its own key; only enabled ones with a saved key are used."""
    repo = ProviderRepository(ctx.db)
    found: list[Provider] = []
    for pid in backup_chain_ids(ctx):
        try:
            provider = repo.get(pid)
        except (LookupError, ValueError, TypeError):
            continue
        if not provider.is_enabled or provider.is_default or any(p.id == provider.id for p in found):
            continue
        if needs_api_key(provider) and (ctx.secrets is None or not ctx.secrets.has(provider.secret_name)):
            continue
        found.append(provider)
    return found


def backup_provider(ctx: AppContext) -> Provider | None:
    chain = backup_providers(ctx)
    return chain[0] if chain else None


def default_client(ctx: AppContext, transport: httpx.BaseTransport | None = None) -> LLMClient:
    provider = ProviderRepository(ctx.db).default()
    if provider is None:
        raise EnvironmentProblem("No AI provider is set up. Add one in Settings → AI providers.")
    chain = [provider_client(ctx, p, transport) for p in backup_providers(ctx)]
    try:
        client = provider_client(ctx, provider, transport)
    except EnvironmentProblem:  # e.g. its key is missing: the backups can still answer
        if not chain:
            raise
        log.warning("%s cannot be used (no key); answering with the backup services", provider.name)
        client, chain = chain[0], chain[1:]
    if not chain:
        return _NoBackupHint(client)
    tail = chain[-1]
    for backup in reversed(chain[:-1]):
        tail = FallbackClient(backup, tail)
    return FallbackClient(client, tail)


class _NoBackupHint:
    """With no backup service set up, a busy/failing service's error says how to keep tasks going next time."""

    HINT = (" Tip: add a backup AI service (e.g. Groq or OpenRouter, free keys) in Settings → AI providers and tick "
            "“Use as a backup”, so tasks keep going when this one is busy.")

    def __init__(self, inner: LLMClient) -> None:
        self.inner = inner
        self.provider_name = inner.provider_name
        self.model = inner.model

    def complete(self, messages: list[ChatMessage], **kwargs) -> LLMResponse:
        try:
            return self.inner.complete(messages, **kwargs)
        except TransientError as exc:
            raise TransientError(str(exc) + self.HINT) from exc


def quick_client(ctx: AppContext, transport: httpx.BaseTransport | None = None) -> LLMClient | None:
    """The default service with its quick model (for summaries), or None when no quick model is set."""
    model = (ctx.preferences.get(QUICK_MODEL_KEY) or "").strip() if getattr(ctx, "preferences", None) else ""
    provider = ProviderRepository(ctx.db).default()
    if not model or provider is None:
        return None
    from dataclasses import replace as _replace

    quick = _replace(provider, default_model=model, fallback_model=None)
    return FallbackClient(provider_client(ctx, quick, transport), default_client(ctx, transport))


@dataclass(frozen=True)
class ConnectionResult:
    ok: bool
    message: str
    latency_ms: int | None = None
    suggested_model: str | None = None


def test_connection(llm: LLMClient) -> ConnectionResult:
    """Sends a tiny prompt and reports whether a real answer came back."""
    try:
        reply = llm.complete(
            [ChatMessage("user", "Reply with the single word OK.")], max_tokens=20, timeout=45)
    except AgentError as exc:
        return ConnectionResult(False, f"{exc} [{classify(exc).value}]",
                                suggested_model=suggested_replacement(str(exc)))
    if not reply.text.strip():
        return ConnectionResult(False, f"{llm.provider_name} answered with an empty message.",
                                reply.latency_ms)
    via_backup = reply.model != llm.model and isinstance(llm, FallbackClient)
    note = " (main model busy: answered by the backup model)" if via_backup else ""
    return ConnectionResult(
        True, f"Connected to {llm.provider_name} · {reply.model} · {reply.latency_ms} ms · "
              f"replied “{reply.text.strip()[:40]}”{note}", reply.latency_ms)


test_connection.__test__ = False  # not a pytest test despite the name


# A 16×16 picture, half red and half blue, to check that a model can see images (screen tasks send screenshots).
def _test_image() -> bytes:
    from io import BytesIO

    from PIL import Image

    image = Image.new("RGB", (16, 16), (220, 20, 20))
    for x in range(8, 16):
        for y in range(16):
            image.putpixel((x, y), (20, 40, 220))
    buffer = BytesIO()
    image.save(buffer, "JPEG", quality=90)
    return buffer.getvalue()


def test_vision(ctx: AppContext, provider: Provider,
                transport: httpx.BaseTransport | None = None) -> tuple[bool, str]:
    """Send a tiny picture and ask for its colours. (ok, message) — ok means the model can see screenshots."""
    try:
        client = provider_client(ctx, provider, transport)
        reply = client.complete([ChatMessage("user", "This picture has two colours side by side. Name the two "
                                                     "colours in one short line.", images=(_test_image(),))],
                                max_tokens=40, timeout=60)
    except AgentError as exc:
        return False, f"{provider.name} · {provider.default_model}: could not test pictures ({exc})"
    text = reply.text.lower()
    if "red" in text and "blue" in text:
        return True, f"{provider.name} · {provider.default_model} can see screenshots ✓"
    return False, (f"{provider.name} · {provider.default_model} answered “{reply.text.strip()[:80]}” — it does not "
                   "seem to see pictures. Screen tasks need a model that accepts images.")
