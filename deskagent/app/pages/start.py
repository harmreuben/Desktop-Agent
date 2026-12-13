"""Start page: say what to do in the command bar, or pick a starting point; session controls on the right.

Every option starts real work: it opens Chat with a starting instruction for you to finish (or, for a full
request typed in the command bar, with your words ready to send). Nothing here generates activity on its own.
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

from deskagent import APP_NAME
from deskagent.app.icons import pixmap
from deskagent.app.theme import current_colors
from deskagent.app.widgets import ACTOR, Card, StatusLabel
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
    blurb: str = ""     # one line under the title
    icon: str = "spark"


QUICK_STARTS = (
    QuickStart("1", "Coding task", "In my project ", blurb="Write, fix or test code", icon="code"),
    QuickStart("2", "Excel task", "Open Documents\\", blurb="Build, fill or format a workbook", icon="table"),
    QuickStart("3", "Desktop app task", "Open Notepad and ", blurb="Work in Notepad or any app", icon="window"),
    QuickStart("4", "Combined task", "Read Documents\\ and then ", blurb="Read files, then act on them",
               icon="layers"),
    QuickStart("5", "Review my code", "Review the project  and list problems with file and line.", mode="review",
               blurb="Problems listed with file and line", icon="search"),
    QuickStart("6", "Plan only", "Make a plan to ", mode="plan", blurb="Steps first, nothing done yet",
               icon="map"),
    QuickStart("7", "View my tasks", "", target="tasks", blurb="Queue, history and results", icon="list"),
    QuickStart("8", "Browser task", "In the browser, ", blurb="Look things up, fill in a page", icon="globe"),
    QuickStart("9", "Work on screen", "On screen, ", mode="screen", blurb="Every move visible as it happens",
               icon="cursor"),
)
TIPS = (("send", "From your phone: send the job to your Telegram bot. /tell changes a running job."),
        ("shield", "Deleting, sending, paying and security changes always wait for your yes."),
        ("stop", "Emergency stop: the red button, or Ctrl+Alt+Shift+S, at any moment."))


def new_session_id(now: datetime | None = None) -> str:
    now = now or datetime.now()
    return f"DA-{now:%Y%m%d}-{secrets.token_hex(3).upper()}"


def _greeting(now: datetime | None = None) -> str:
    hour = (now or datetime.now()).hour
    return "Good morning" if 5 <= hour < 12 else "Good afternoon" if 12 <= hour < 17 else "Good evening"


class _Bridge(QObject):
    done = Signal(bool, str)


class QuickCard(QPushButton):
    """A starting point: icon, title, one line, and its number (type it in the command bar to pick it)."""

    def __init__(self, option: QuickStart) -> None:
        super().__init__()
        self.setObjectName("quickCard")
        self.setMinimumHeight(124)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(option.label)
        self.setToolTip(option.blurb)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(4)
        top = QHBoxLayout()
        self.bubble = QLabel()
        self.bubble.setObjectName("iconBubble")
        self.bubble.setFixedSize(36, 36)
        self.bubble.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.bubble.setPixmap(pixmap(option.icon, current_colors()["accent"], 18))
        badge = QLabel(option.key)
        badge.setObjectName("badge")
        top.addWidget(self.bubble)
        top.addStretch()
        top.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
        title = QLabel(option.label)
        title.setStyleSheet("font-weight: 600; font-size: 10.5pt;")
        blurb = QLabel(option.blurb)
        blurb.setObjectName("muted")
        blurb.setWordWrap(True)
        layout.addLayout(top)
        layout.addSpacing(6)
        layout.addWidget(title)
        layout.addWidget(blurb)
        for child in (self.bubble, badge, title, blurb):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)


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

        root = QHBoxLayout(self)
        root.setContentsMargins(40, 34, 36, 30)
        root.setSpacing(28)

        # ── left: say it, or pick a starting point ──
        left = QVBoxLayout()
        left.setSpacing(10)
        self.meta = QLabel()
        self.meta.setObjectName("eyebrow")
        self.hello = QLabel()
        self.hello.setObjectName("heroTitle")
        sub = QLabel("Describe a job in your own words, or pick a starting point. Everything happens on screen, at "
                     "human speed, and anything risky waits for your yes.")
        sub.setObjectName("muted")
        sub.setWordWrap(True)
        left.addWidget(self.meta)
        left.addWidget(self.hello)
        left.addWidget(sub)
        left.addSpacing(10)
        bar = QHBoxLayout()
        bar.setSpacing(10)
        self.input = QLineEdit()
        self.input.setObjectName("commandBar")
        self.input.setPlaceholderText(f"Describe a task, or type 1–{len(QUICK_STARTS)} to pick a starting point…")
        self.input.setAccessibleName("Describe a task or select an option")
        self.input.returnPressed.connect(self._typed)
        go = QPushButton("Start")
        go.setObjectName("primary")
        go.setMinimumHeight(48)
        go.setMinimumWidth(110)
        go.clicked.connect(self._typed)
        bar.addWidget(self.input, 1)
        bar.addWidget(go)
        left.addLayout(bar)
        self.reply = QLabel()
        self.reply.setObjectName("muted")
        self.reply.setWordWrap(True)
        left.addWidget(self.reply)
        left.addSpacing(8)
        caps = QLabel("START FROM")
        caps.setObjectName("cardTitle")
        left.addWidget(caps)
        grid = QGridLayout()
        grid.setSpacing(12)
        self.buttons: dict[str, QPushButton] = {}
        for index, option in enumerate(QUICK_STARTS):
            button = QuickCard(option)
            if option.note:
                button.setEnabled(False)
                button.setToolTip(option.note)
            button.clicked.connect(lambda _=False, o=option: self.choose(o.key))
            grid.addWidget(button, index // 3, index % 3)
            self.buttons[option.key] = button
        for col in range(3):
            grid.setColumnStretch(col, 1)
        left.addLayout(grid)
        left.addStretch()
        root.addLayout(left, 1)

        # ── right: this session ──
        right = QVBoxLayout()
        right.setSpacing(14)
        session = Card("This session", icon="clock")
        self.pace_chip = QLabel()
        self.pace_chip.setObjectName("bigValue")
        self.ai_line = QLabel()
        self.ai_line.setObjectName("muted")
        self.ai_line.setWordWrap(True)
        pace_label = QLabel("Pace")
        pace_label.setObjectName("subtle")
        self.pace = QComboBox()
        self.pace.setObjectName("pace")
        self.pace.setAccessibleName("Pace (Human-Speed profile)")
        for profile in self.speed.profiles():
            self.pace.addItem(profile.display_name, profile.name)
        self.pace.currentIndexChanged.connect(self._pace_changed)
        check = QPushButton("Check AI connection")
        check.clicked.connect(self.check_ai)
        settings = QPushButton("Settings")
        settings.clicked.connect(lambda: navigate("settings"))
        self.status = StatusLabel()
        for widget in (self.pace_chip, self.ai_line, pace_label, self.pace, check, settings, self.status):
            session.body.addWidget(widget)
        right.addWidget(session)
        tips = Card("Good to know", icon="spark")
        colors = current_colors()
        for icon_name, text in TIPS:
            row = QHBoxLayout()
            row.setSpacing(10)
            mark = QLabel()
            mark.setPixmap(pixmap(icon_name, colors["muted"], 16))
            words = QLabel(text)
            words.setObjectName("muted")
            words.setWordWrap(True)
            row.addWidget(mark, 0, Qt.AlignmentFlag.AlignTop)
            row.addWidget(words, 1)
            tips.body.addLayout(row)
        right.addWidget(tips)
        right.addStretch()
        holder = QWidget()
        holder.setLayout(right)
        holder.setFixedWidth(300)
        root.addWidget(holder)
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
            self.reply.setText(f"'{key}' is not an option. Type a number from 1 to {len(QUICK_STARTS)}, or "
                               "describe the task.")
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
        text = self.input.text().strip()
        self.input.clear()
        if not text:
            return
        if len(text) <= 2 and (text.isdigit() or text.upper() in ("P", "S")):
            self.choose(text)  # a starting point by its number
            return
        self.reply.setText("")
        self.open_chat(text, "auto")  # your own words, ready to send in Chat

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
        self.meta.setText(f"SESSION {self.session_id}   ·   {ai}".upper().replace(ai.upper(), ai))
        self.hello.setText(f"{_greeting()}. What should {APP_NAME} do?")
        self.pace_chip.setText(f"Pace: {active.display_name}")
        self.ai_line.setText(f"AI: {ai}")
