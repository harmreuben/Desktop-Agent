"""Task manager: browse tasks, read steps and logs, cancel tasks that are not finished."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QSplitter, QVBoxLayout, QWidget,
)
from PySide6.QtCore import Qt

from deskagent.app.widgets import (
    ACTOR, ConfirmFn, StatusLabel, ask_confirm, fill_table, make_table, page_header, selected_key,
)
from deskagent.bootstrap import AppContext
from deskagent.core.task_state import TERMINAL, TaskStatus


class TasksPage(QWidget):
    auto_refresh = True

    def __init__(self, ctx: AppContext, confirm: ConfirmFn = ask_confirm, engine=None) -> None:
        super().__init__()
        self.ctx = ctx
        self.engine = engine
        self.confirm = confirm
        self._shown_task: int | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(12)
        root.addWidget(page_header("Task manager", "Every task, its steps and its log. "
                                   "Tasks come from Chat, the local API and (Phase 8) Telegram."))

        bar = QHBoxLayout()
        bar.addWidget(QLabel("Show"))
        self.filter = QComboBox()
        self.filter.addItem("All tasks", None)
        for status in TaskStatus:
            self.filter.addItem(status.value.replace("_", " ").capitalize(), status.value)
        self.filter.currentIndexChanged.connect(self.refresh)
        bar.addWidget(self.filter)
        bar.addStretch()
        self.cancel_btn = QPushButton("Cancel task")
        self.cancel_btn.setObjectName("danger")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self.cancel_selected)
        bar.addWidget(self.cancel_btn)
        root.addLayout(bar)

        splitter = QSplitter(Qt.Orientation.Vertical)
        self.table = make_table(["ID", "Title", "Status", "Priority", "Source", "Created (UTC)"], stretch=1)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        splitter.addWidget(self.table)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setPlaceholderText("Select a task to see its steps and log.")
        splitter.addWidget(self.detail)
        splitter.setSizes([320, 220])
        root.addWidget(splitter, 1)

        self.message = StatusLabel()
        root.addWidget(self.message)
        self.refresh()

    def refresh(self) -> None:
        status = self.filter.currentData()
        keep = selected_key(self.table)
        tasks = self.ctx.tasks.list_tasks(TaskStatus(status) if status else None, limit=500)
        self.table.blockSignals(True)
        fill_table(self.table,
                   [[t.id, t.title, t.status.value.replace("_", " "), t.priority, t.source,
                     t.created_at[:19]] for t in tasks],
                   [t.id for t in tasks])
        if keep is not None:
            for row in range(self.table.rowCount()):
                if self.table.item(row, 0).data(Qt.ItemDataRole.UserRole) == keep:
                    self.table.selectRow(row)
                    break
        self.table.blockSignals(False)
        self._selection_changed()

    def _selection_changed(self) -> None:
        task_id = selected_key(self.table)
        if task_id is None:
            self.cancel_btn.setEnabled(False)
            self.detail.clear()
            self._shown_task = None
            return
        task = self.ctx.tasks.get(int(task_id))
        self.cancel_btn.setEnabled(task.status not in TERMINAL)
        lines = [f"Task {task.id}: {task.title}", f"Status: {task.status.value}",
                 f"Instruction: {task.instruction}"]
        if task.result_summary:
            lines.append(f"Result: {task.result_summary}")
        if task.error_message:
            lines.append(f"Error ({task.error_class}): {task.error_message}")
        steps = self.ctx.tasks.steps(task.id)
        if steps:
            lines.append("\nSteps:")
            lines += [f"  {s['step_index'] + 1}. [{s['status']}] {s['description']}" for s in steps]
        lines.append("\nLog:")
        lines += [f"  {l['created_at'][:19]}  {l['level']:<7} {l['message']}"
                  for l in self.ctx.tasks.logs(task.id)]
        text = "\n".join(lines)
        if text != self.detail.toPlainText():
            self.detail.setPlainText(text)
        self._shown_task = task.id

    def cancel_selected(self) -> None:
        task_id = selected_key(self.table)
        if task_id is None:
            return
        task = self.ctx.tasks.get(int(task_id))
        if task.status in TERMINAL:
            return
        if not self.confirm(self, "Cancel task", f"Cancel task {task.id} “{task.title}”?"):
            return
        if self.engine is not None:
            self.engine.cancel(task.id, actor=ACTOR)  # running tasks stop at the next safe point
        else:
            self.ctx.tasks.transition(task.id, TaskStatus.CANCELLED, actor=ACTOR,
                                      reason="cancelled from the desktop app")
        self.message.set_status(f"Cancel requested for task {task.id}.", "success")
        self.refresh()
