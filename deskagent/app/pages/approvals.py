"""Approvals: actions waiting for your yes or no, and the history of answers."""

from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from deskagent.app.widgets import (
    ACTOR, Card, ConfirmFn, StatusLabel, ask_confirm, fill_table, hint, make_table, page_header, selected_key,
)
from deskagent.approvals.service import ACTION_WORDS
from deskagent.bootstrap import AppContext
from deskagent.core.errors import AgentError


def _local(text: str | None) -> str:
    if not text:
        return ""
    from deskagent.sessions.manager import parse

    return parse(text).astimezone().strftime("%H:%M:%S")


class ApprovalsPage(QWidget):
    auto_refresh = True

    def __init__(self, ctx: AppContext, confirm: ConfirmFn = ask_confirm, service=None) -> None:
        super().__init__()
        self.ctx = ctx
        self.confirm = confirm
        self.service = service
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(12)
        root.addWidget(page_header(
            "Approvals", "Before the agent deletes, overwrites an original, sends, pays, submits a form or runs a "
            "risky command, it waits here for your answer. No answer in time means no."))

        waiting = Card("Waiting for you")
        waiting.body.addWidget(hint("A yes covers that one action only. The agent can never click this window "
                                    "itself. You can also answer from Telegram."))
        self.pending = make_table(["#", "Task", "Wants to", "What exactly", "Answer by"], stretch=3)
        self.pending.setMinimumHeight(160)
        self.pending.itemSelectionChanged.connect(self._show_details)
        waiting.body.addWidget(self.pending)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setMaximumHeight(110)
        waiting.body.addWidget(self.details)
        row = QHBoxLayout()
        self.approve_btn = QPushButton("Approve")
        self.approve_btn.setObjectName("primary")
        self.approve_btn.clicked.connect(lambda: self.answer(True))
        self.reject_btn = QPushButton("Reject")
        self.reject_btn.setObjectName("danger")
        self.reject_btn.clicked.connect(lambda: self.answer(False))
        row.addWidget(self.approve_btn)
        row.addWidget(self.reject_btn)
        row.addStretch()
        waiting.body.addLayout(row)
        self.msg = StatusLabel()
        waiting.body.addWidget(self.msg)
        root.addWidget(waiting)

        past = Card("History")
        self.history = make_table(["#", "Task", "Wants to", "What", "Answer", "By", "When"], stretch=3)
        self.history.setMinimumHeight(180)
        past.body.addWidget(self.history)
        root.addWidget(past)
        self.refresh()

    def answer(self, approve: bool) -> None:
        approval_id = selected_key(self.pending)
        if approval_id is None:
            rows = self.service.pending() if self.service else []
            if len(rows) != 1:
                self.msg.set_status("Select the request to answer.", "warning")
                return
            approval_id = rows[0].id
        approval = self.service.get(int(approval_id))
        if approve and approval.action_type in ("financial", "security", "destructive") and not self.confirm(
                self, "Approve", f"Allow the agent to {ACTION_WORDS[approval.action_type]}?\n\n{approval.summary}"):
            return
        try:
            self.service.decide(approval.id, approve, actor=ACTOR, channel="desktop")
        except AgentError as exc:
            self.msg.set_status(str(exc), "danger")
            self.refresh()
            return
        self.msg.set_status(f"#{approval.id} {'approved' if approve else 'rejected'}.",
                            "success" if approve else "neutral")
        self.refresh()

    def _show_details(self) -> None:
        approval_id = selected_key(self.pending)
        if approval_id is None or self.service is None:
            self.details.clear()
            return
        approval = self.service.get(int(approval_id))
        import json

        self.details.setPlainText(f"{approval.describe()}\n\n{json.dumps(approval.details, indent=1)[:3000]}")

    def refresh(self) -> None:
        if self.service is None:
            self.msg.set_status("Approvals are answered where the agent runs (the DeskAgent app).", "neutral")
            self.approve_btn.setEnabled(False)
            self.reject_btn.setEnabled(False)
            return
        waiting = self.service.pending()
        selected = selected_key(self.pending)
        fill_table(self.pending, [[a.id, f"#{a.task_id}", ACTION_WORDS.get(a.action_type, a.action_type),
                                   a.summary, _local(a.expires_at)] for a in waiting], [a.id for a in waiting])
        if selected is not None:
            for row in range(self.pending.rowCount()):
                if self.pending.item(row, 0) and self.pending.item(row, 0).text() == str(selected):
                    self.pending.selectRow(row)
        self.approve_btn.setEnabled(bool(waiting))
        self.reject_btn.setEnabled(bool(waiting))
        done = [a for a in self.service.history() if a.status != "pending"]
        fill_table(self.history, [[a.id, f"#{a.task_id}", ACTION_WORDS.get(a.action_type, a.action_type), a.summary,
                                   a.status, a.decided_by or "", _local(a.decided_at)] for a in done])
