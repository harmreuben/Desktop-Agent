"""Start page: quick-start tiles on the left, a console-style menu on the right.

Every option starts real work: it opens Chat with a starting instruction for you to finish.
Nothing here generates activity on its own.
"""

from __future__ import annotations

import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget,
)

from deskagent import APP_NAME, __version__
from deskagent.app.widgets import ACTOR, StatusLabel
from deskagent.bootstrap import AppContext
from deskagent.database.providers_repository import ProviderRepository
from deskagent.database.speed_repository import SpeedRepository


@dataclass(frozen=True)
class QuickStart:
    key: str
    label: str
    starter: str        # text put in the Chat box ("" = go somewhere instead)
    mode: str = "auto"
    target: str = "chat"
    note: str = ""      # shown when the option is not available yet


QUICK_STARTS = (
    QuickStart("1", "Coding task", "In my project ", note=""),
    QuickStart("2", "Excel task", "Open Documents\\"),
    QuickStart("3", "Desktop app task", "Open Notepad and "),
    QuickStart("4", "Combined task", "Read Documents\\ and then "),
    QuickStart("5", "Review my code", "Review the project  and list problems with file and line.", mode="review"),
    QuickStart("6", "Plan only", "Make a plan to ", mode="plan"),
    QuickStart("7", "View my tasks", "", target="tasks"),
    QuickStart("8", "Browser task", "In the browser, "),
    QuickStart("9", "Work on screen", "On screen, ", mode="screen"),
)


def new_session_id(now: datetime | None = None) -> str:
    now = now or datetime.now()
    return f"DA-{now:%Y%m%d}-{secrets.token_hex(3).upper()}"


class _Bridge(QObject):
    done = Signal(bool, str)


class StartPage(QFrame):
    def __init__(self, ctx: AppContext, open_chat: Callable[[str, str], None],
                 navigate: Callable[[str], None], session_id: str, tester=None, background: bool = True) -> None:
        super().__init__()
        self.tester = tester
        self.background = background
        self._bridge = _Bridge(self)
        self._bridge.done.connect(self._checked)
        self.setObjectName("startPage")
        self.ctx = ctx
        self.open_chat = open_chat
        self.navigate = navigate
        self.session_id = session_id
        self.speed = SpeedRepository(ctx.db)

        root = QVBoxLayout(self)
        root.setContentsMargins(28, 22, 28, 22)
        root.setSpacing(14)
        head = QHBoxLayout()
        title = QLabel(f"{APP_NAME.upper()}  v{__version__}")
        title.setObjectName("startTitle")
        self.meta = QLabel()
        self.meta.setObjectName("startMeta")
        head.addWidget(title)
        head.addSpacing(16)
        head.addWidget(self.meta, 1, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(22)
        root.addLayout(body, 1)

        # ── left column ──
        left = QVBoxLayout()
        left.setSpacing(6)
        caps = QLabel("QUICK START")
        caps.setObjectName("sectionCaps")
        left.addWidget(caps)
        self.buttons: dict[str, QPushButton] = {}
        for option in QUICK_STARTS:
            button = QPushButton(f"{option.key}.  {option.label}")
            button.setObjectName("quick")
            button.setMinimumHeight(40)
            button.setAccessibleName(option.label)
            if option.note:
                button.setEnabled(False)
                button.setToolTip(option.note)
            button.clicked.connect(lambda _=False, o=option: self.choose(o.key))
            left.addWidget(button)
            self.buttons[option.key] = button

        caps2 = QLabel("SESSION CONTROLS")
        caps2.setObjectName("sectionCaps")
        left.addWidget(caps2)
        self.pace = QComboBox()
        self.pace.setObjectName("pace")
        self.pace.setAccessibleName("Pace (Human-Speed profile)")
        for profile in self.speed.profiles():
            self.pace.addItem(f"Set pace: {profile.display_name}", profile.name)
        self.pace.currentIndexChanged.connect(self._pace_changed)
        left.addWidget(self.pace)
        for text, handler in (("Check AI connection", self.check_ai), ("Settings", lambda: navigate("settings"))):
            button = QPushButton(text)
            button.setObjectName("control")
            button.clicked.connect(handler)
            left.addWidget(button)
        self.status = StatusLabel()
        left.addWidget(self.status)
        left.addStretch()
        holder = QWidget()
        holder.setLayout(left)
        holder.setFixedWidth(280)
        body.addWidget(holder)

        # ── console ──
        right = QVBoxLayout()
        right.setSpacing(10)
        console = QFrame()
        console.setObjectName("console")
        grid = QGridLayout(console)
        grid.setContentsMargins(22, 18, 22, 18)
        self.console_head = QLabel()
        self.console_head.setObjectName("consoleText")
        self.console_head.setTextFormat(Qt.TextFormat.PlainText)
        grid.addWidget(self.console_head, 0, 0)
        menu = "\n".join(f"  [{o.key}] {o.label}" + ("  (coming)" if o.note else "") for o in QUICK_STARTS)
        self.menu = QLabel(f"Welcome to {APP_NAME}.\nWhat would you like to do today?\n\n{menu}\n"
                           "  [P] Change pace\n  [S] Settings")
        self.menu.setObjectName("consoleText")
        self.menu.setTextFormat(Qt.TextFormat.PlainText)
        grid.addWidget(self.menu, 1, 0)
        right.addWidget(console)
        prompt_row = QHBoxLayout()
        prompt = QLabel(f"> Select an option [1-{len(QUICK_STARTS)}, P, S]:")
        prompt.setObjectName("consoleText")
        self.input = QLineEdit()
        self.input.setObjectName("consoleInput")
        self.input.setAccessibleName("Select an option")
        self.input.setMaxLength(2)
        self.input.returnPressed.connect(self._typed)
        prompt_row.addWidget(prompt)
        prompt_row.addWidget(self.input, 1)
        right.addLayout(prompt_row)
        self.reply = QLabel()
        self.reply.setObjectName("consoleText")
        self.reply.setWordWrap(True)
        right.addWidget(self.reply)
        right.addStretch()
        body.addLayout(right, 1)
        self.refresh()

    # ── actions ──
    def choose(self, key: str) -> bool:
        key = key.strip().upper()
        if key == "P":
            self.pace.setFocus()
            self.pace.showPopup()
            return True
        if key == "S":
            self.navigate("settings")
            return True
        option = next((o for o in QUICK_STARTS if o.key == key), None)
        if option is None:
            self.reply.setText(f"'{key}' is not an option. Type a number from the menu.")
            return False
        if option.note:
            self.reply.setText(f"{option.label}: {option.note}")
            return False
        self.reply.setText("")
        if option.target == "chat":
            self.open_chat(option.starter, option.mode)
        else:
            self.navigate(option.target)
        return True

    def _typed(self) -> None:
        text = self.input.text()
        self.input.clear()
        if text.strip():
            self.choose(text)

    def _pace_changed(self) -> None:
        name = self.pace.currentData()
        if name and name != self.speed.active().name:
            profile = self.speed.set_active(name, ACTOR)
            self.status.set_status(f"Pace set to {profile.display_name}.", "success")
            self.refresh()

    def check_ai(self) -> None:
        """Sends a tiny test prompt to the default provider in the background."""
        provider = ProviderRepository(self.ctx.db).default()
        if provider is None:
            self.status.set_status("No AI provider yet. Add one in Settings.", "warning")
            return
        self.status.set_status(f"Checking {provider.name}…", "neutral")

        def work() -> None:
            from deskagent.app.pages.settings import _default_tester

            try:
                result = (self.tester or (lambda pid: _default_tester(self.ctx, pid)))(provider.id)
                self._bridge.done.emit(result.ok, result.message)
            except Exception as exc:  # noqa: BLE001  - any failure is shown to the user
                self._bridge.done.emit(False, str(exc))

        if self.background:
            threading.Thread(target=work, name="deskagent-check-ai", daemon=True).start()
        else:
            work()

    def _checked(self, ok: bool, message: str) -> None:
        self.status.set_status(message, "success" if ok else "danger")

    def refresh(self) -> None:
        active = self.speed.active()
        index = self.pace.findData(active.name)
        if index >= 0 and index != self.pace.currentIndex():
            self.pace.blockSignals(True)
            self.pace.setCurrentIndex(index)
            self.pace.blockSignals(False)
        provider = ProviderRepository(self.ctx.db).default()
        ai = f"{provider.name} · {provider.default_model or 'no model'}" if provider else "no AI provider"
        self.meta.setText(f"•  Session: {self.session_id}   •  {ai}")
        self.console_head.setText(f"{APP_NAME.upper()}\nYour desktop agent  •  Session active  •  "
                                  f"Pace: {active.display_name}\n")
