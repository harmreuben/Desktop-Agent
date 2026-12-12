"""Starts and stops the Telegram bot for the desktop app and the CLI."""

from __future__ import annotations

import logging
import threading

from deskagent.core.errors import AgentError
from deskagent.telegram.bot import ENABLED_KEY, TelegramBot, bot_from_context

log = logging.getLogger("deskagent.telegram")


class TelegramService:
    def __init__(self, ctx, engine=None, *, transport=None, sessions=None) -> None:
        self.ctx = ctx
        self.engine = engine
        self.sessions = sessions
        self.transport = transport
        self.bot: TelegramBot | None = None
        self.updater = None  # the app's self-updater, for /update
        self.problem: str | None = None
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return bool(self.ctx.preferences.get(ENABLED_KEY, False))

    def set_enabled(self, value: bool, actor: str) -> None:
        self.ctx.preferences.set(ENABLED_KEY, bool(value), actor)

    @property
    def running(self) -> bool:
        return self.bot is not None and self.bot.running

    def status(self) -> str:
        if self.running:
            return self.bot.status if self.bot.status != "stopped" else "starting"
        if self.problem:
            return f"error: {self.problem}"
        return "stopped"

    def start(self) -> bool:
        with self._lock:
            if self.running:
                return True
            try:
                self.bot = bot_from_context(self.ctx, self.engine, transport=self.transport)
                self.bot.sessions = self.sessions
                self.bot.updater = getattr(self, "updater", None)
            except AgentError as exc:
                self.problem = str(exc)
                self.ctx.bus.publish("telegram.status", status=self.status())
                return False
            self.problem = None
            self.bot.start()
            return True

    def stop(self) -> None:
        with self._lock:
            if self.bot is not None:
                self.bot.stop()
            self.ctx.bus.publish("telegram.status", status="stopped")

    def restart(self) -> bool:
        self.stop()
        return self.start()

    def test(self) -> str:
        """Checks the saved token with Telegram (getMe). Returns the bot's @name or raises."""
        bot = self.bot or bot_from_context(self.ctx, self.engine, transport=self.transport)
        me = bot.check()
        return f"@{me.get('username')}"
