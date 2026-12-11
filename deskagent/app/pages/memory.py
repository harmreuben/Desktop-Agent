"""Memory: everything the agent was asked to remember. See it, edit it, delete it."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QHBoxLayout, QLineEdit, QPlainTextEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from deskagent.app.widgets import (
    ACTOR, Card, ConfirmFn, StatusLabel, ask_confirm, fill_table, hint, make_table, page_header, selected_key,
)
from deskagent.bootstrap import AppContext
from deskagent.core.errors import PermissionDenied
from deskagent.memory.store import SCOPES, MemoryStore

SCOPE_LABELS = {"global": "General", "user_preference": "Preference", "project": "Project", "task": "Task"}


class MemoryPage(QWidget):
    def __init__(self, ctx: AppContext, confirm: ConfirmFn = ask_confirm) -> None:
        super().__init__()
        self.ctx = ctx
        self.confirm = confirm
        self.store = MemoryStore(ctx.db, ctx.redactor)
        self.editing: int | None = None
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(12)
        root.addWidget(page_header(
            "Memory", "Facts and preferences you asked the agent to remember. The agent sees the ones related "
            "to a task when it plans. Secrets are never stored."))

        listing = Card("Remembered")
        search_row = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search memories")
        self.search.textChanged.connect(self.refresh)
        search_row.addWidget(self.search, 1)
        listing.body.addLayout(search_row)
        self.table = make_table(["#", "Kind", "Project", "Memory", "Importance", "Last used"], stretch=3)
        self.table.setMinimumHeight(220)
        self.table.itemSelectionChanged.connect(self._load_selected)
        listing.body.addWidget(self.table)
        buttons = QHBoxLayout()
        self.delete_btn = QPushButton("Delete selected")
        self.delete_btn.setObjectName("danger")
        self.delete_btn.clicked.connect(self.delete_selected)
        buttons.addWidget(self.delete_btn)
        buttons.addStretch()
        listing.body.addLayout(buttons)
        root.addWidget(listing)

        edit = Card("Add or edit")
        edit.body.addWidget(hint("Write it the way you would tell an assistant, e.g. “My invoices are in "
                                 "Documents\\Billing” or “Always send reports as PDF”."))
        form = QFormLayout()
        self.content = QPlainTextEdit()
        self.content.setMaximumHeight(80)
        self.scope = QComboBox()
        for scope in SCOPES:
            if scope != "task":
                self.scope.addItem(SCOPE_LABELS[scope], scope)
        self.project = QLineEdit()
        self.project.setPlaceholderText("Only for project memories, e.g. calc")
        self.importance = QSpinBox()
        self.importance.setRange(1, 5)
        self.importance.setValue(3)
        form.addRow("Memory", self.content)
        form.addRow("Kind", self.scope)
        form.addRow("Project", self.project)
        form.addRow("Importance (1–5)", self.importance)
        edit.body.addLayout(form)
        row = QHBoxLayout()
        self.save_btn = QPushButton("Save")
        self.save_btn.setObjectName("primary")
        self.save_btn.clicked.connect(self.save)
        new_btn = QPushButton("New")
        new_btn.clicked.connect(self.clear_form)
        row.addWidget(self.save_btn)
        row.addWidget(new_btn)
        row.addStretch()
        edit.body.addLayout(row)
        self.msg = StatusLabel()
        edit.body.addWidget(self.msg)
        root.addWidget(edit)
        root.addStretch()
        self.refresh()

    def refresh(self) -> None:
        memories = self.store.list(query=self.search.text().strip())
        fill_table(self.table, [[m.id, SCOPE_LABELS.get(m.scope, m.scope), m.project_key or "", m.content,
                                 m.importance, (m.last_used_at or "")[:16].replace("T", " ")] for m in memories],
                   [m.id for m in memories])

    def clear_form(self) -> None:
        self.editing = None
        self.content.clear()
        self.project.clear()
        self.importance.setValue(3)
        self.scope.setCurrentIndex(0)
        self.save_btn.setText("Save")

    def _load_selected(self) -> None:
        memory_id = selected_key(self.table)
        if memory_id is None:
            return
        memory = self.store.get(int(memory_id))
        self.editing = memory.id
        self.content.setPlainText(memory.content)
        self.project.setText(memory.project_key or "")
        self.importance.setValue(memory.importance)
        index = self.scope.findData(memory.scope)
        self.scope.setCurrentIndex(max(0, index))
        self.save_btn.setText(f"Save changes to #{memory.id}")

    def save(self) -> None:
        scope = self.scope.currentData()
        project = self.project.text().strip() or None
        if scope == "project" and not project:
            self.msg.set_status("Name the project for a project memory.", "warning")
            return
        try:
            if self.editing is None:
                memory = self.store.add(self.content.toPlainText(), scope=scope, project_key=project,
                                        importance=self.importance.value(), kind="from_user")
                self.ctx.audit.record("memory.add", actor=ACTOR, source="desktop", target=str(memory.id))
            else:
                memory = self.store.update(self.editing, content=self.content.toPlainText(), scope=scope,
                                           project_key=project or "", importance=self.importance.value())
                self.ctx.audit.record("memory.update", actor=ACTOR, source="desktop", target=str(memory.id))
        except PermissionDenied as exc:
            self.msg.set_status(str(exc), "danger")
            return
        self.msg.set_status(f"Saved memory #{memory.id}.", "success")
        self.clear_form()
        self.refresh()

    def delete_selected(self) -> None:
        memory_id = selected_key(self.table)
        if memory_id is None:
            self.msg.set_status("Select a memory to delete.", "warning")
            return
        if not self.confirm(self, "Delete memory", f"Delete memory #{memory_id}? The agent will forget it."):
            return
        self.store.delete(int(memory_id))
        self.ctx.audit.record("memory.delete", actor=ACTOR, source="desktop", target=str(memory_id))
        self.msg.set_status(f"Deleted memory #{memory_id}.", "success")
        self.clear_form()
        self.refresh()
