"""Telegram voice notes become tasks (5.0): the note is written out word for word by Google Gemini (the AI service
that accepts sound), then you are shown what was heard before the task starts.

Only Gemini is used for this, from your default or backup AI services; the sound goes to Google like a screenshot
does, and it is not kept on the PC after it is written out.
"""

from __future__ import annotations

from deskagent.ai.base import ChatMessage, complete_with_retry
from deskagent.core.errors import EnvironmentProblem

PROMPT = ("Write out exactly what is said in this voice note, in the language it is spoken in, as plain text. It is an "
          "instruction for a computer assistant. Do not add anything, do not answer it, do not translate it. If "
          "nothing can be understood, reply with exactly: (nothing understood)")
MAX_SECONDS = 300


def gemini_client(ctx, transport=None):
    from deskagent.ai.factory import backup_providers, provider_client
    from deskagent.database.providers_repository import ProviderRepository

    default = ProviderRepository(ctx.db).default()
    for provider in [p for p in [default, *backup_providers(ctx)] if p is not None]:
        if provider.provider_type == "gemini":
            return provider_client(ctx, provider, transport)
    raise EnvironmentProblem("Voice notes need Google Gemini as your default or backup AI service (it is the one "
                             "that understands sound). Type the instruction instead, or add Gemini in Settings.")


def transcribe(ctx, sound: bytes, mime: str = "audio/ogg", token=None, transport=None) -> str:
    client = gemini_client(ctx, transport)
    reply = complete_with_retry(client, [ChatMessage("user", PROMPT, audio=((sound, mime),))], token=token,
                                max_tokens=1200, temperature=0.0)
    text = (reply.text or "").strip()
    if not text or text == "(nothing understood)":
        raise EnvironmentProblem("The voice note could not be understood. Please say it again or type it.")
    return text
