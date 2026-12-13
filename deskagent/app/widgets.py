"""Small shared widgets and helpers."""

from __future__ import annotations

import getpass
from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QHBoxLayout, QHeaderView, QLabel, QMessageBox, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

ACTOR = f"desktop:{getpass.getuser()}"

# Symbol + colour, so status never relies on colour alone.
_TONE_SYMBOL = {"success": "●", "warning": "▲", "danger": "■", "neutral": "○"}


def repolish(widget: QWidget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)


class StatusLabel(QLabel):
    def __init__(self, text: str = "", tone: str = "neutral", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWordWrap(True)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.set_status(text, tone)

    def set_status(self, text: str, tone: str = "neutral") -> None:
        tone = tone if tone in _TONE_SYMBOL else "neutral"
        self.setProperty("tone", tone)
        self.setText(f"{_TONE_SYMBOL[tone]}  {text}" if text else "")
        self.setAccessibleName(f"{tone}: {text}")
        repolish(self)

    @property
    def tone(self) -> str:
        return str(self.property("tone"))


class Card(QFrame):
    """A rounded panel with a small capital heading; ``icon`` (a name from app.icons) goes before the heading."""

    link = None

    def __init__(self, title: str, parent: QWidget | None = None, icon: str | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(20, 16, 20, 18)
        self.body.setSpacing(8)
        self.header = QHBoxLayout()
        self.header.setSpacing(8)
        if icon:
            from deskagent.app.icons import pixmap
            from deskagent.app.theme import current_colors

            mark = QLabel()
            mark.setPixmap(pixmap(icon, current_colors()["muted"], 15))
            self.header.addWidget(mark)
        heading = QLabel(title.upper())
        heading.setObjectName("cardTitle")
        self.header.addWidget(heading)
        self.header.addStretch()
        self.body.addLayout(self.header)

    def add_action(self, widget: QWidget) -> None:
        """A small control at the right of the heading (e.g. a ghost button)."""
        self.header.addWidget(widget)


class Tile(QFrame):
    """A number that matters, large, with what it counts under it."""

    def __init__(self, label: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("tile")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(2)
        self.value = QLabel("–")
        self.value.setObjectName("kpiValue")
        self.label = QLabel(label)
        self.label.setObjectName("kpiLabel")
        self.note = QLabel()
        self.note.setObjectName("subtle")
        layout.addWidget(self.value)
        layout.addWidget(self.label)
        layout.addWidget(self.note)

    def set(self, value: object, note: str = "", tone: str | None = None) -> None:
        self.value.setText(str(value))
        self.note.setText(note)
        self.value.setProperty("tone", tone or "")
        repolish(self.value)


def pill(text: str = "") -> QLabel:
    label = QLabel(text)
    label.setObjectName("pill")
    return label


def page_header(title: str, subtitle: str) -> QWidget:
    box = QWidget()
    layout = QVBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 8)
    layout.setSpacing(2)
    t = QLabel(title)
    t.setObjectName("pageTitle")
    s = QLabel(subtitle)
    s.setObjectName("pageSubtitle")
    s.setWordWrap(True)
    layout.addWidget(t)
    layout.addWidget(s)
    return box


def hint(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("hint")
    label.setWordWrap(True)
    return label


def make_table(headers: list[str], stretch: int | None = None) -> QTableWidget:
    """Read-only table. ``stretch`` is the column that takes the spare width."""
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.verticalHeader().setVisible(False)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setAlternatingRowColors(False)
    table.setShowGrid(False)
    table.setWordWrap(False)
    table.verticalHeader().setDefaultSectionSize(38)
    table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    table.horizontalHeader().setHighlightSections(False)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    if stretch is None:
        table.horizontalHeader().setStretchLastSection(True)
    else:
        table.horizontalHeader().setSectionResizeMode(stretch, QHeaderView.ResizeMode.Stretch)
    return table


def fill_table(table: QTableWidget, rows: list[list[object]], keys: list[object] | None = None) -> None:
    """Replace rows. ``keys[i]`` is stored on column 0 (UserRole) to identify the row."""
    table.setRowCount(len(rows))
    for r, values in enumerate(rows):
        for c, value in enumerate(values):
            item = QTableWidgetItem("" if value is None else str(value))
            if c == 0 and keys is not None:
                item.setData(Qt.ItemDataRole.UserRole, keys[r])
            table.setItem(r, c, item)


def selected_key(table: QTableWidget) -> object | None:
    rows = table.selectionModel().selectedRows()
    if not rows:
        return None
    item = table.item(rows[0].row(), 0)
    return None if item is None else item.data(Qt.ItemDataRole.UserRole)


ConfirmFn = Callable[[QWidget, str, str], bool]


def ask_confirm(parent: QWidget, title: str, text: str) -> bool:
    answer = QMessageBox.question(
        parent, title, text,
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return answer == QMessageBox.StandardButton.Yes
