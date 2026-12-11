"""A small Telegram Bot API client (https://core.telegram.org/bots/api) over httpx.

The bot token is part of every URL, so errors are rebuilt without the URL and the token is
registered with the redactor before any request is made.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import httpx

from deskagent.core.errors import EnvironmentProblem, PermissionDenied, TransientError

API_BASE = "https://api.telegram.org"
MAX_TEXT = 4000            # Telegram's limit is 4096 characters per message
MAX_DOWNLOAD = 20 * 1024 * 1024   # bots can download files up to 20 MB
MAX_UPLOAD = 50 * 1024 * 1024     # and send files up to 50 MB
TOKEN_SHAPE = re.compile(r"^\d{5,12}:[A-Za-z0-9_-]{30,}$")


def valid_token(token: str) -> bool:
    return bool(TOKEN_SHAPE.match((token or "").strip()))


def split_text(text: str, limit: int = MAX_TEXT) -> list[str]:
    """Splits long text at line breaks so each piece fits in one Telegram message."""
    text = text or "(empty)"
    parts: list[str] = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        cut = cut if cut > limit // 2 else limit
        parts.append(text[:cut])
        text = text[cut:].lstrip("\n")
    parts.append(text)
    return parts


class TelegramAPI:
    def __init__(self, token: str, *, transport: httpx.BaseTransport | None = None, base: str = API_BASE,
                 redactor=None) -> None:
        token = (token or "").strip()
        if not valid_token(token):
            raise PermissionDenied("That is not a Telegram bot token. It looks like 123456789:AAH… "
                                   "(get it from @BotFather).")
        if redactor is not None:
            redactor.register(token)
        self._token = token
        self._base = base.rstrip("/")
        self._client = httpx.Client(transport=transport, timeout=httpx.Timeout(40.0, connect=15.0))

    def close(self) -> None:
        self._client.close()

    # ── core ──
    def call(self, method: str, params: dict[str, Any] | None = None, *, files: dict | None = None,
             timeout: float | None = None) -> Any:
        url = f"{self._base}/bot{self._token}/{method}"
        try:
            if files:
                response = self._client.post(url, data={k: str(v) for k, v in (params or {}).items()},
                                             files=files, timeout=timeout or 120)
            else:
                response = self._client.post(url, json=params or {}, timeout=timeout or 40)
        except httpx.TimeoutException as exc:
            raise TransientError(f"Telegram did not answer in time ({type(exc).__name__}).") from None
        except httpx.HTTPError as exc:
            raise TransientError(f"Could not reach Telegram ({type(exc).__name__}). Check the internet "
                                 "connection.") from None
        try:
            body = response.json()
        except ValueError:
            body = {}
        if response.status_code == 200 and body.get("ok"):
            return body.get("result")
        description = str(body.get("description") or f"HTTP {response.status_code}")
        if response.status_code == 401:
            raise PermissionDenied("Telegram rejected the bot token (401). Create a new token with @BotFather "
                                   "and save it again.")
        if response.status_code == 409:
            raise EnvironmentProblem("Another program is already reading this bot's messages (409 conflict). "
                                     "Close the other copy of DeskAgent or the other bot program.")
        if response.status_code == 429:
            retry = (body.get("parameters") or {}).get("retry_after", 5)
            raise TransientError(f"Telegram asked to slow down; retry in {retry}s.")
        if response.status_code >= 500:
            raise TransientError(f"Telegram had a problem: {description}")
        raise EnvironmentProblem(f"Telegram refused {method}: {description}")

    # ── methods ──
    def get_me(self) -> dict:
        return self.call("getMe")

    def delete_webhook(self) -> None:
        self.call("deleteWebhook", {"drop_pending_updates": False})

    def get_updates(self, offset: int | None, wait: int = 25) -> list[dict]:
        params: dict[str, Any] = {"timeout": wait, "allowed_updates": ["message", "callback_query"]}
        if offset is not None:
            params["offset"] = offset
        return self.call("getUpdates", params, timeout=wait + 15) or []

    def send_message(self, chat_id: int, text: str) -> list[int]:
        ids = []
        for part in split_text(text):
            sent = self.call("sendMessage", {"chat_id": chat_id, "text": part,
                                             "disable_web_page_preview": True})
            ids.append(sent.get("message_id") if isinstance(sent, dict) else None)
        return ids

    def send_buttons(self, chat_id: int, text: str, buttons: list[tuple[str, str]]) -> int | None:
        """One message with a row of inline buttons: [(label, callback_data), ...]."""
        markup = {"inline_keyboard": [[{"text": label, "callback_data": data[:64]} for label, data in buttons]]}
        sent = self.call("sendMessage", {"chat_id": chat_id, "text": text[:MAX_TEXT], "reply_markup": markup,
                                         "disable_web_page_preview": True})
        return sent.get("message_id") if isinstance(sent, dict) else None

    def answer_button(self, callback_id: str, text: str = "") -> None:
        try:
            self.call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text[:190]}, timeout=10)
        except (TransientError, EnvironmentProblem):
            pass

    def edit_text(self, chat_id: int, message_id: int, text: str) -> None:
        try:
            self.call("editMessageText", {"chat_id": chat_id, "message_id": message_id, "text": text[:MAX_TEXT]},
                      timeout=10)
        except (TransientError, EnvironmentProblem):
            pass

    def send_document(self, chat_id: int, path: Path, caption: str = "") -> None:
        size = path.stat().st_size
        if size > MAX_UPLOAD:
            raise EnvironmentProblem(f"{path.name} is {size // (1024 * 1024)} MB; Telegram bots can send up "
                                     "to 50 MB.")
        with open(path, "rb") as handle:
            self.call("sendDocument", {"chat_id": chat_id, "caption": caption[:1000]},
                      files={"document": (path.name, handle)})

    def send_typing(self, chat_id: int) -> None:
        try:
            self.call("sendChatAction", {"chat_id": chat_id, "action": "typing"}, timeout=10)
        except (TransientError, EnvironmentProblem):
            pass  # cosmetic only

    def delete_message(self, chat_id: int, message_id: int) -> bool:
        try:
            self.call("deleteMessage", {"chat_id": chat_id, "message_id": message_id}, timeout=10)
            return True
        except (TransientError, EnvironmentProblem, PermissionDenied):
            return False

    def download(self, file_id: str, dest: Path, max_bytes: int = MAX_DOWNLOAD) -> Path:
        info = self.call("getFile", {"file_id": file_id})
        size = int(info.get("file_size") or 0)
        if size > max_bytes:
            raise EnvironmentProblem(f"The file is {size // (1024 * 1024)} MB; bots can receive up to "
                                     f"{max_bytes // (1024 * 1024)} MB.")
        url = f"{self._base}/file/bot{self._token}/{info['file_path']}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        total = 0
        try:
            with self._client.stream("GET", url, timeout=120) as response:
                if response.status_code != 200:
                    raise EnvironmentProblem(f"Telegram refused the download (HTTP {response.status_code}).")
                with open(tmp, "wb") as handle:
                    for chunk in response.iter_bytes():
                        total += len(chunk)
                        if total > max_bytes:
                            raise EnvironmentProblem("The file is larger than the download limit.")
                        handle.write(chunk)
        except httpx.HTTPError as exc:
            tmp.unlink(missing_ok=True)
            raise TransientError(f"The download failed ({type(exc).__name__}).") from None
        except EnvironmentProblem:
            tmp.unlink(missing_ok=True)
            raise
        tmp.replace(dest)
        return dest


def describe(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False)[:500]
