"""Telegram: bot token, connection, authorised accounts, recent messages."""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import (
    QCheckBox, QFormLayout, QHBoxLayout, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from deskagent.app.setup_logic import validate_bot_token
from deskagent.app.widgets import (
    ACTOR, Card, ConfirmFn, StatusLabel, ask_confirm, fill_table, hint, make_table, page_header,
    selected_key,
)
from deskagent.bootstrap import AppContext
from deskagent.database.telegram_repository import TelegramUserRepository
from deskagent.security.secrets import KnownSecret


class _Bridge(QObject):
    changed = Signal()


def _weak_emit(bridge: _Bridge):
    """A bus callback that does not keep the page alive (no reference cycle through the event bus)."""
    import weakref

    ref = weakref.ref(bridge)

    def emit(_event) -> None:
        target = ref()
        if target is not None:
            try:
                target.changed.emit()
            except RuntimeError:  # the page was closed
                pass

    return emit


class TelegramPage(QWidget):
    def __init__(self, ctx: AppContext, confirm: ConfirmFn = ask_confirm, service=None) -> None:
        super().__init__()
        self.ctx = ctx
        self.confirm = confirm
        self.service = service
        self._bridge = _Bridge(self)
        self._bridge.changed.connect(self._show_connection)
        ctx.bus.subscribe("telegram.status", _weak_emit(self._bridge))
        self.users = TelegramUserRepository(ctx.db)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll)
        content = QWidget()
        scroll.setWidget(content)
        root = QVBoxLayout(content)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(14)
        root.addWidget(page_header(
            "Telegram", "Remote control from your phone. Only the accounts listed here are "
            "allowed to send commands."))

        # Bot token
        bot = Card("Bot")
        bot.body.addWidget(hint("Create a bot by messaging @BotFather on Telegram and sending /newbot. "
                                "It gives you a token like 123456789:AA… Paste it here. It is stored "
                                "in Windows Credential Manager, never in a file or log."))
        self.token_status = StatusLabel()
        bot.body.addWidget(self.token_status)
        row = QHBoxLayout()
        self.token_input = QLineEdit()
        self.token_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.token_input.setPlaceholderText("Paste bot token")
        self.token_input.setAccessibleName("Telegram bot token")
        row.addWidget(self.token_input, 1)
        self.save_token_btn = QPushButton("Save token")
        self.save_token_btn.setObjectName("primary")
        self.save_token_btn.clicked.connect(self.save_token)
        row.addWidget(self.save_token_btn)
        self.remove_token_btn = QPushButton("Remove token")
        self.remove_token_btn.setObjectName("danger")
        self.remove_token_btn.clicked.connect(self.remove_token)
        row.addWidget(self.remove_token_btn)
        bot.body.addLayout(row)
        root.addWidget(bot)

        conn = Card("Connection")
        conn.body.addWidget(hint("While the bot runs, send it /help from your phone. It works as long as "
                                 "DeskAgent is open and the computer is online."))
        self.gateway_status = StatusLabel()
        conn.body.addWidget(self.gateway_status)
        self.autostart = QCheckBox("Run the bot whenever DeskAgent is open")
        self.autostart.toggled.connect(self._autostart_changed)
        conn.body.addWidget(self.autostart)
        crow = QHBoxLayout()
        self.run_btn = QPushButton("Start bot")
        self.run_btn.setObjectName("primary")
        self.run_btn.clicked.connect(self.toggle_bot)
        self.test_btn = QPushButton("Test token")
        self.test_btn.clicked.connect(self.test_bot)
        crow.addWidget(self.run_btn)
        crow.addWidget(self.test_btn)
        crow.addStretch()
        conn.body.addLayout(crow)
        root.addWidget(conn)

        # Authorised users
        users = Card("Authorised accounts")
        users.body.addWidget(hint("Find your numeric Telegram ID by messaging @userinfobot. "
                                  "Messages from any other account are refused and logged."))
        self.user_table = make_table(["Telegram ID", "Name", "Allowed", "Can approve", "Last seen"], stretch=1)
        self.user_table.setMinimumHeight(140)
        users.body.addWidget(self.user_table)
        form = QFormLayout()
        self.tg_id = QLineEdit()
        self.tg_id.setPlaceholderText("123456789")
        self.tg_name = QLineEdit()
        self.tg_name.setPlaceholderText("Optional, e.g. My phone")
        self.tg_approve = QCheckBox("May approve risky actions")
        self.tg_approve.setChecked(True)
        form.addRow("Telegram ID", self.tg_id)
        form.addRow("Name", self.tg_name)
        form.addRow("", self.tg_approve)
        users.body.addLayout(form)
        buttons = QHBoxLayout()
        add_btn = QPushButton("Add account")
        add_btn.setObjectName("primary")
        add_btn.clicked.connect(self.add_user)
        remove_btn = QPushButton("Remove selected")
        remove_btn.setObjectName("danger")
        remove_btn.clicked.connect(self.remove_user)
        buttons.addWidget(add_btn)
        buttons.addWidget(remove_btn)
        buttons.addStretch()
        users.body.addLayout(buttons)
        self.user_msg = StatusLabel()
        users.body.addWidget(self.user_msg)
        root.addWidget(users)

        # Recent messages
        msgs = Card("Recent messages")
        self.msg_table = make_table(["Time (UTC)", "From ID", "Direction", "Type", "Allowed", "Text"])
        self.msg_table.setMinimumHeight(140)
        msgs.body.addWidget(self.msg_table)
        root.addWidget(msgs)
        root.addStretch()
        self.refresh()

    # ── connection ──
    def _show_connection(self) -> None:
        if self.service is None:
            self.gateway_status.set_status("The bot runs only in the DeskAgent app window.", "neutral")
            for w in (self.autostart, self.run_btn, self.test_btn):
                w.setEnabled(False)
            return
        status = self.service.status()
        tone = "success" if status.startswith("running") else "danger" if status.startswith("error") else \
            "warning" if status.startswith(("reconnecting", "starting")) else "neutral"
        self.gateway_status.set_status(f"Bot: {status}", tone)
        self.run_btn.setText("Stop bot" if self.service.running else "Start bot")
        self.run_btn.setObjectName("danger" if self.service.running else "primary")
        from deskagent.app.widgets import repolish

        repolish(self.run_btn)
        self.autostart.blockSignals(True)
        self.autostart.setChecked(self.service.enabled)
        self.autostart.blockSignals(False)

    def toggle_bot(self) -> None:
        if self.service is None:
            return
        if self.service.running:
            self.service.stop()
            self.ctx.audit.record("telegram.stop", actor=ACTOR, source="desktop")
        else:
            self.service.start()
        self._show_connection()

    def test_bot(self) -> None:
        if self.service is None:
            return
        try:
            name = self.service.test()
        except Exception as exc:  # noqa: BLE001  - shown to the user
            self.gateway_status.set_status(f"Test failed: {self.ctx.redactor.redact(str(exc))}", "danger")
            return
        self.gateway_status.set_status(f"Token works: the bot is {name}. Send it /start from your phone.",
                                       "success")

    def _autostart_changed(self, checked: bool) -> None:
        if self.service is not None:
            self.service.set_enabled(checked, ACTOR)
            if checked and not self.service.running:
                self.service.start()
            self._show_connection()

    def refresh(self) -> None:
        self._show_connection()
        if self.ctx.secrets is None:
            self.token_status.set_status("Credential Manager unavailable: tokens cannot be saved", "danger")
            for w in (self.token_input, self.save_token_btn, self.remove_token_btn):
                w.setEnabled(False)
        elif self.ctx.secrets.has(KnownSecret.TELEGRAM_BOT_TOKEN):
            self.token_status.set_status("Bot token saved", "success")
            self.remove_token_btn.setEnabled(True)
            self.save_token_btn.setText("Replace token")
        else:
            self.token_status.set_status("No bot token saved", "warning")
            self.remove_token_btn.setEnabled(False)
            self.save_token_btn.setText("Save token")

        rows = self.users.list()
        fill_table(self.user_table,
                   [[u.telegram_user_id, u.display_name or "", "Yes" if u.is_authorised else "No",
                     "Yes" if u.can_approve else "No", (u.last_seen_at or "never")[:19]] for u in rows],
                   [u.id for u in rows])

        with self.ctx.db.connection() as conn:
            messages = conn.execute(
                "SELECT created_at, telegram_user_id, direction, message_type, was_authorised, content "
                "FROM telegram_messages ORDER BY id DESC LIMIT 50").fetchall()
        fill_table(self.msg_table,
                   [[m["created_at"][:19], m["telegram_user_id"], m["direction"], m["message_type"],
                     "Yes" if m["was_authorised"] else "No", (m["content"] or "")[:120]]
                    for m in messages])

    def save_token(self) -> None:
        try:
            token = validate_bot_token(self.token_input.text())
        except ValueError as exc:
            self.token_status.set_status(str(exc), "danger")
            return
        self.ctx.secrets.set(KnownSecret.TELEGRAM_BOT_TOKEN, token)  # type: ignore[union-attr]
        self.ctx.audit.record("secret.set", actor=ACTOR, source="desktop", target="telegram_bot_token")
        self.token_input.clear()
        if self.service is not None and self.service.running:
            self.service.restart()  # use the new token
        self.refresh()

    def remove_token(self) -> None:
        if not self.confirm(self, "Remove bot token",
                            "Remove the Telegram bot token from Credential Manager?"):
            return
        self.ctx.secrets.delete(KnownSecret.TELEGRAM_BOT_TOKEN)  # type: ignore[union-attr]
        self.ctx.audit.record("secret.delete", actor=ACTOR, source="desktop", target="telegram_bot_token")
        if self.service is not None:
            self.service.stop()
        self.refresh()

    def add_user(self) -> None:
        try:
            self.users.add(self.tg_id.text(), self.tg_name.text(), self.tg_approve.isChecked())
        except ValueError as exc:
            self.user_msg.set_status(str(exc), "danger")
            return
        self.ctx.audit.record("telegram.user_add", actor=ACTOR, source="desktop",
                              target=self.tg_id.text().strip())
        self.user_msg.set_status(f"Telegram ID {self.tg_id.text().strip()} can now send commands.",
                                 "success")
        self.tg_id.clear()
        self.tg_name.clear()
        self.refresh()

    def remove_user(self) -> None:
        key = selected_key(self.user_table)
        if key is None:
            self.user_msg.set_status("Select an account in the table first.", "warning")
            return
        if not self.confirm(self, "Remove account", "Stop this Telegram account from sending commands?"):
            return
        self.users.remove(int(key))
        self.ctx.audit.record("telegram.user_remove", actor=ACTOR, source="desktop", target=str(key))
        self.user_msg.set_status("Account removed.", "success")
        self.refresh()
