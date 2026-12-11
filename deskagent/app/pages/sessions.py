"""Work sessions: plan a time budget with breaks, start or stop it, and take a safe break at any time."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLineEdit, QPlainTextEdit, QPushButton, QSpinBox,
    QVBoxLayout, QWidget,
)

from deskagent.app.widgets import ACTOR, Card, StatusLabel, fill_table, hint, make_table, page_header
from deskagent.bootstrap import AppContext
from deskagent.core.errors import PermissionDenied
from deskagent.sessions.manager import SessionPlan, local_hm, parse


def _spin(low: int, high: int, value: int, suffix: str = " min") -> QSpinBox:
    box = QSpinBox()
    box.setRange(low, high)
    box.setValue(value)
    box.setSuffix(suffix)
    return box


class SessionsPage(QWidget):
    auto_refresh = True

    def __init__(self, ctx: AppContext, manager=None) -> None:
        super().__init__()
        self.ctx = ctx
        self.manager = manager
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(12)
        root.addWidget(page_header(
            "Work sessions", "Give the agent a time budget to work through your queued tasks, with breaks. "
            "During a break it starts nothing new and leaves the mouse and keyboard to you."))

        now = Card("Now")
        self.status = StatusLabel()
        now.body.addWidget(self.status)
        row = QHBoxLayout()
        self.break_minutes = _spin(1, 240, 15)
        self.break_btn = QPushButton("Take a break now")
        self.break_btn.clicked.connect(self.take_break)
        self.end_break_btn = QPushButton("End break")
        self.end_break_btn.setObjectName("primary")
        self.end_break_btn.clicked.connect(self.end_break)
        self.stop_btn = QPushButton("Stop session")
        self.stop_btn.setObjectName("danger")
        self.stop_btn.clicked.connect(self.stop_session)
        for w in (self.break_minutes, self.break_btn, self.end_break_btn, self.stop_btn):
            row.addWidget(w)
        row.addStretch()
        now.body.addLayout(row)
        self.timeline = make_table(["Block", "From", "To", "Status"], stretch=0)
        self.timeline.setMaximumHeight(170)
        now.body.addWidget(self.timeline)
        root.addWidget(now)

        plan = Card("New session")
        plan.body.addWidget(hint("Example: 4 hours as 50-minute work blocks with 10-minute breaks, no task "
                                 "longer than 30 minutes. Tasks you give during a session are part of its report."))
        form = QFormLayout()
        self.name = QLineEdit("Work session")
        self.total = _spin(5, 24 * 60, 240)
        self.work = _spin(5, 24 * 60, 50)
        self.rest = _spin(0, 240, 10)
        self.max_task = _spin(0, 24 * 60, 30)
        self.max_task.setSpecialValueText("no limit")
        self.break_mode = QComboBox()
        self.break_mode.addItem("Safe: pause the running task at its next safe point", "safe")
        self.break_mode.addItem("Let the running task finish first", "finish_task")
        self.resume_mode = QComboBox()
        self.resume_mode.addItem("Continue by itself after a break", "automatic")
        self.resume_mode.addItem("Wait for me to continue", "manual")
        self.hours = QCheckBox("Only work between")
        self.hours_from = QLineEdit("08:00")
        self.hours_to = QLineEdit("17:00")
        hours_row = QHBoxLayout()
        for w in (self.hours, self.hours_from, self.hours_to):
            hours_row.addWidget(w)
        hours_row.addStretch()
        form.addRow("Name", self.name)
        form.addRow("Total time", self.total)
        form.addRow("Work block", self.work)
        form.addRow("Break", self.rest)
        form.addRow("Task time limit", self.max_task)
        form.addRow("Breaks", self.break_mode)
        form.addRow("After a break", self.resume_mode)
        form.addRow("Working hours", hours_row)
        plan.body.addLayout(form)
        self.start_btn = QPushButton("Start session")
        self.start_btn.setObjectName("primary")
        self.start_btn.clicked.connect(self.start_session)
        plan.body.addWidget(self.start_btn)
        self.msg = StatusLabel()
        plan.body.addWidget(self.msg)
        root.addWidget(plan)

        past = Card("Past sessions")
        self.history = make_table(["#", "Name", "Status", "Started", "Minutes"], stretch=1)
        self.history.setMaximumHeight(150)
        self.history.itemSelectionChanged.connect(self._show_report)
        past.body.addWidget(self.history)
        self.report = QPlainTextEdit()
        self.report.setReadOnly(True)
        self.report.setMaximumHeight(130)
        past.body.addWidget(self.report)
        root.addWidget(past)
        root.addStretch()
        self.refresh()

    # ── actions ──
    def plan_from_form(self) -> SessionPlan:
        return SessionPlan(
            name=self.name.text().strip() or "Work session", total_min=self.total.value(),
            work_block_min=self.work.value(), break_min=self.rest.value(),
            max_task_min=self.max_task.value() or None, resume_mode=self.resume_mode.currentData(),
            break_mode=self.break_mode.currentData(),
            schedule_start=self.hours_from.text().strip() if self.hours.isChecked() else None,
            schedule_end=self.hours_to.text().strip() if self.hours.isChecked() else None)

    def start_session(self) -> None:
        try:
            session_id = self.manager.start(self.plan_from_form(), ACTOR)
        except PermissionDenied as exc:
            self.msg.set_status(str(exc), "danger")
            return
        self.msg.set_status(f"Session #{session_id} started.", "success")
        self.refresh()

    def stop_session(self) -> None:
        report = self.manager.stop(ACTOR)
        if report:
            self.report.setPlainText(report)
        self.refresh()

    def take_break(self) -> None:
        try:
            until = self.manager.break_now(self.break_minutes.value(), ACTOR)
        except PermissionDenied as exc:
            self.msg.set_status(str(exc), "danger")
            return
        self.msg.set_status(f"On a safe break until {local_hm(until)}.", "success")
        self.refresh()

    def end_break(self) -> None:
        self.manager.end_break(ACTOR)
        self.refresh()

    def _show_report(self) -> None:
        row = self.history.currentRow()
        if row < 0 or self.manager is None:
            return
        item = self.history.item(row, 0)
        if item is not None:
            self.report.setPlainText(self.manager.report(int(item.text())))

    # ── display ──
    def refresh(self) -> None:
        if self.manager is None:
            self.status.set_status("Sessions run only in the DeskAgent app window.", "neutral")
            for w in (self.break_btn, self.end_break_btn, self.stop_btn, self.start_btn):
                w.setEnabled(False)
            return
        state = self.manager.state()
        manual = self.manager.manual_break_until
        if manual is not None:
            self.status.set_status(f"On a safe break until {local_hm(manual)}.", "warning")
        elif state is None:
            self.status.set_status("No session running. The agent works on tasks as they arrive.", "neutral")
        elif state.status == "on_break":
            nxt = f" until {local_hm(state.next_change)}" if state.next_change else ""
            self.status.set_status(f"{state.name}: on a break{nxt}.", "warning")
        else:
            ends = f", ends {local_hm(state.ends_at)}" if state.ends_at else ""
            nxt = f" Next break {local_hm(state.next_change)}" if state.block and state.block.kind == "work" \
                and state.next_change and state.next_change != state.ends_at else ""
            self.status.set_status(f"{state.name}: working{ends}.{nxt}", "success")
        on_break = manual is not None or (state is not None and state.status == "on_break")
        self.end_break_btn.setEnabled(on_break)
        self.break_btn.setEnabled(not on_break)
        self.stop_btn.setEnabled(state is not None)
        self.start_btn.setEnabled(state is None)
        if state is not None:
            fill_table(self.timeline, [[b.kind.title(), local_hm(b.start), local_hm(b.end), b.status]
                                       for b in self.manager.blocks(state.id)])
        else:
            fill_table(self.timeline, [])
        rows = []
        for s in self.manager.history():
            started, ended = parse(s["started_at"]), parse(s["ended_at"])
            minutes = int((ended - started).total_seconds() // 60) if started and ended else ""
            rows.append([s["id"], s["name"] or "", s["status"],
                         started.astimezone().strftime("%Y-%m-%d %H:%M") if started else "", minutes])
        fill_table(self.history, rows)
