"""What the first-run wizard saves. Validates everything before saving anything."""

from __future__ import annotations

import re
from dataclasses import dataclass

from deskagent.bootstrap import AppContext
from deskagent.database.providers_repository import PRESETS, ProviderRepository, validate_api_key
from deskagent.database.telegram_repository import TelegramUserRepository, parse_telegram_id
from deskagent.security.secrets import KnownSecret

SETUP_DONE_KEY = "setup.completed"
_PIN = re.compile(r"^\d{4,8}$")
_BOT_TOKEN = re.compile(r"^\d{6,12}:[A-Za-z0-9_\-]{30,}$")


def validate_pin(pin: str) -> str:
    pin = (pin or "").strip()
    if not _PIN.match(pin):
        raise ValueError("The approval PIN must be 4 to 8 digits.")
    return pin


def validate_bot_token(token: str) -> str:
    token = (token or "").strip()
    if not _BOT_TOKEN.match(token):
        raise ValueError("That does not look like a bot token from @BotFather (e.g. 123456789:AA...).")
    return token


@dataclass
class SetupChoices:
    provider_preset: str | None = None   # key of PRESETS, or None to skip
    provider_model: str = ""
    api_key: str = ""
    telegram_token: str = ""
    telegram_user_id: str = ""
    telegram_name: str = ""
    approval_pin: str = ""


def apply_setup(ctx: AppContext, choices: SetupChoices, actor: str) -> list[str]:
    """Save the wizard's choices. Returns a list of what was saved."""
    # 1. Validate everything first, so a bad field never leaves a half-finished setup.
    preset = None
    if choices.provider_preset:
        if choices.provider_preset not in PRESETS:
            raise ValueError(f"Unknown provider '{choices.provider_preset}'.")
        preset = PRESETS[choices.provider_preset]
    api_key = validate_api_key(choices.api_key) if choices.api_key.strip() else ""
    token = validate_bot_token(choices.telegram_token) if choices.telegram_token.strip() else ""
    tg_id = parse_telegram_id(choices.telegram_user_id) if choices.telegram_user_id.strip() else None
    pin = validate_pin(choices.approval_pin) if choices.approval_pin.strip() else ""
    if (api_key or token or pin) and ctx.secrets is None:
        raise ValueError("Windows Credential Manager is not available, so keys cannot be saved safely.")

    # 2. Save.
    saved: list[str] = []
    if preset is not None:
        providers = ProviderRepository(ctx.db)
        existing = next((p for p in providers.list() if p.name == preset.label), None)
        provider_id = providers.save(
            provider_id=existing.id if existing else None, name=preset.label,
            provider_type=preset.provider_type, base_url=preset.base_url,
            default_model=choices.provider_model, is_default=True,
        )
        ctx.audit.record("provider.save", actor=actor, source="desktop", target=preset.label)
        saved.append(f"AI provider: {preset.label}")
        if api_key:
            ctx.secrets.set(providers.get(provider_id).secret_name, api_key)  # type: ignore[union-attr]
            ctx.audit.record("secret.set", actor=actor, source="desktop", target=f"{preset.label} API key")
            saved.append("API key (in Credential Manager)")
    if token:
        ctx.secrets.set(KnownSecret.TELEGRAM_BOT_TOKEN, token)  # type: ignore[union-attr]
        ctx.audit.record("secret.set", actor=actor, source="desktop", target="telegram_bot_token")
        saved.append("Telegram bot token (in Credential Manager)")
    if tg_id is not None:
        users = TelegramUserRepository(ctx.db)
        if tg_id not in {u.telegram_user_id for u in users.list()}:
            users.add(tg_id, choices.telegram_name or None, can_approve=True)
            ctx.audit.record("telegram.user_add", actor=actor, source="desktop", target=str(tg_id))
        saved.append(f"Authorised Telegram ID {tg_id}")
    if pin:
        ctx.secrets.set(KnownSecret.APPROVAL_PIN, pin)  # type: ignore[union-attr]
        ctx.audit.record("secret.set", actor=actor, source="desktop", target="approval_pin")
        saved.append("Approval PIN (in Credential Manager)")

    ctx.preferences.set(SETUP_DONE_KEY, True, actor)
    ctx.audit.record("setup.complete", actor=actor, source="desktop")
    return saved
