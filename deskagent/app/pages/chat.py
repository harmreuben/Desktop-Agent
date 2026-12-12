"""Chat: give DeskAgent an instruction and watch the plan, steps and result."""

from __future__ import annotations

import html
import sys
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QPlainTextEdit, QPushButton, QTextBrowser, QVBoxLayout, QWidget,
)

from deskagent.app.widgets import ACTOR, StatusLabel, page_header
from deskagent.bootstrap import AppContext
from deskagent.core.events import Event
from deskagent.database.providers_repository import ProviderRepository

if TYPE_CHECKING:
    from deskagent.orchestration.engine import AgentEngine

MUTED = "#8a93a3"


def _text(value: str) -> str:
    return html.escape(value).replace("\n", "<br>")


class _Bridge(QObject):
    """Carries engine events (from the engine thread) safely onto the UI thread."""

    received = Signal(object)


class ChatPage(QWidget):
    def __init__(self, ctx: AppContext, engine: AgentEngine | None) -> None:
        super().__init__()
        self.ctx = ctx
        self.engine = engine
        self.my_tasks: set[int] = set()
        self.active: set[int] = set()

        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(12)
        root.addWidget(page_header(
            "Chat", "Tell DeskAgent what to do. It plans the steps, carries them out on screen, checks each one "
                    "and reports back. If a step fails it carries on with the rest and comes back to it at the "
                    "end. Risky actions (replacing or deleting files, sending, paying) ask you first."))
        self.notice = StatusLabel()
        root.addWidget(self.notice)

        self.view = QTextBrowser()
        self.view.setOpenExternalLinks(False)
        self.view.setAccessibleName("Conversation")
        root.addWidget(self.view, 1)

        row = QHBoxLayout()
        self.input = QPlainTextEdit()
        self.input.setPlaceholderText("e.g. List the CSV files in my Documents folder and summarise the newest one "
                                      "(Ctrl+Enter to send)")
        self.input.setFixedHeight(84)
        self.input.setAccessibleName("Instruction")
        row.addWidget(self.input, 1)
        buttons = QVBoxLayout()
        self.mode = QComboBox()
        self.mode.setAccessibleName("Task mode")
        for label, value, tip in (
                ("Do it", "auto", "Plan and carry out the work (directly on files: fast and reliable)."),
                ("Do it on screen", "screen", "Work through the apps on screen with the mouse and keyboard, "
                                              "like a person. Slower; you can watch it."),
                ("Plan only", "plan", "Look around and propose a plan. Nothing is changed."),
                ("Review only", "review", "Inspect and report findings (e.g. code review). Nothing is changed.")):
            self.mode.addItem(label, value)
            self.mode.setItemData(self.mode.count() - 1, tip, 3)  # 3 = ToolTipRole
        if ctx.preferences.get("agent.screen_default", sys.platform == "win32"):
            self.mode.setCurrentIndex(self.mode.findData("screen"))
        buttons.addWidget(self.mode)
        self.send_btn = QPushButton("Send")
        self.send_btn.setObjectName("primary")
        self.send_btn.clicked.connect(self.send)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setObjectName("danger")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop)
        buttons.addWidget(self.send_btn)
        buttons.addWidget(self.stop_btn)
        row.addLayout(buttons)
        root.addLayout(row)
        QShortcut(QKeySequence("Ctrl+Return"), self.input, activated=self.send)

        self.bridge = _Bridge(self)
        self.bridge.received.connect(self._on_event)
        unsubscribe = ctx.bus.subscribe("*", self.bridge.received.emit)
        self.destroyed.connect(lambda *_: unsubscribe())
        self.refresh()

    def start_with(self, text: str, mode: str = "auto") -> None:
        """Puts a starting instruction in the box (from the Start page) for the user to finish."""
        index = self.mode.findData(mode)
        self.mode.setCurrentIndex(max(0, index))
        self.input.setPlainText(text)
        cursor = self.input.textCursor()
        gap = text.find("  ")  # a double space marks where to type, e.g. "Review the project  and…"
        cursor.setPosition(gap + 1 if gap >= 0 else len(text))
        self.input.setTextCursor(cursor)
        self.input.setFocus()

    def refresh(self) -> None:
        if self.engine is None:
            self.notice.set_status("The task engine is not running.", "danger")
        elif ProviderRepository(self.ctx.db).default() is None:
            self.notice.set_status("Set up an AI provider in Settings → AI providers first.", "warning")
        else:
            provider = ProviderRepository(self.ctx.db).default()
            self.notice.set_status(f"Using {provider.name} · {provider.default_model or 'no model set'}",
                                   "success" if provider.default_model else "warning")

    def _append(self, block: str) -> None:
        self.view.append(block)
        bar = self.view.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _progress(self, text: str) -> None:
        self._append(f'<div style="color:{MUTED}">{_text(text)}</div>')

    def send(self) -> None:
        text = self.input.toPlainText().strip()
        if not text:
            return
        choice = self.mode.currentData()
        task = self.ctx.tasks.create_task(text, "desktop", requested_by=ACTOR,
                                          mode="auto" if choice == "screen" else choice,
                                          on_screen=choice == "screen")
        self.my_tasks.add(task.id)
        self.active.add(task.id)
        self.input.clear()
        self._append(f"<p><b>You</b><br>{_text(text)}</p>")
        self._progress(f"Task {task.id} queued.")
        self.stop_btn.setEnabled(True)
        if self.engine is not None:
            self.engine.wake()

    def stop(self) -> None:
        if self.engine is None:
            return
        for task_id in list(self.active):
            self.engine.cancel(task_id, actor=ACTOR)
        self._progress("Stop requested: finishing the current safe point…")

    def _on_event(self, event: Event) -> None:
        task_id = event.payload.get("task_id")
        if task_id not in self.my_tasks:
            return
        p = event.payload
        if event.topic == "task.status" and p.get("status") == "planning":
            self._progress("Planning…")
        elif event.topic == "task.plan":
            steps = "\n".join(f"{i}. {s}" for i, s in enumerate(p.get("steps", []), start=1))
            self._progress(f"Plan: {p.get('goal', '')}\n{steps}")
        elif event.topic == "task.step" and p.get("status") in ("succeeded", "failed"):
            mark = "✓" if p["status"] == "succeeded" else "✗"
            extra = "" if p["status"] == "succeeded" else f": {p.get('observation', '')[:200]}"
            self._progress(f"{mark} {p.get('description', '')}{extra}")
        elif event.topic == "task.result":
            colour = (' style="color:#e5534b"' if not p.get("ok")
                      else ' style="color:#d29922"' if p.get("problems") else "")  # amber: finished with problems
            self._append(f"<p{colour}><b>DeskAgent</b><br>{_text(p.get('summary', ''))}</p>")
            self.active.discard(task_id)
            self.stop_btn.setEnabled(bool(self.active))
