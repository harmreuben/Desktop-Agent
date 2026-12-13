"""Main window: sidebar navigation and pages."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMainWindow, QPushButton,
    QStackedWidget, QVBoxLayout, QWidget,
)

from deskagent import APP_NAME, __version__
from deskagent.app.pages.approvals import ApprovalsPage
from deskagent.app.pages.chat import ChatPage
from deskagent.app.pages.dashboard import DashboardPage
from deskagent.app.pages.live_desktop import LiveDesktopPage
from deskagent.app.pages.memory import MemoryPage
from deskagent.app.pages.sessions import SessionsPage
from deskagent.app.pages.settings import SettingsPage
from deskagent.app.pages.start import StartPage, new_session_id
from deskagent.app.pages.speed import SpeedPage
from deskagent.app.pages.tasks import TasksPage
from deskagent.app.pages.telegram import TelegramPage
from deskagent.app.icons import brand_mark, icon
from deskagent.app.theme import apply_theme, current_colors
from deskagent.app.widgets import ACTOR, ConfirmFn, ask_confirm, repolish
from deskagent.app.wizard import SetupWizard
from deskagent.bootstrap import AppContext

PAGES = [("start", "Start"), ("dashboard", "Dashboard"), ("chat", "Chat"), ("live", "Live desktop"), ("tasks", "Tasks"),
         ("approvals", "Approvals"), ("sessions", "Work sessions"), ("memory", "Memory"), ("speed", "Human-Speed"),
         ("telegram", "Telegram"), ("settings", "Settings")]
# The sidebar's groups and icons (20.0.2)
NAV_GROUPS = (("Workspace", ("start", "dashboard", "chat", "live")),
              ("Work", ("tasks", "approvals", "sessions", "memory")),
              ("Setup", ("speed", "telegram", "settings")))
NAV_ICONS = {"start": "home", "dashboard": "grid", "chat": "chat", "live": "monitor", "tasks": "list",
             "approvals": "shield", "sessions": "clock", "memory": "memory", "speed": "gauge", "telegram": "send",
             "settings": "gear"}
REFRESH_MS = 3000


class _StopBridge(QObject):
    changed = Signal()


class _ApprovalBridge(QObject):
    requested = Signal()


def _weak(bridge: QObject, signal_name: str):
    """A bus callback that emits a Qt signal without keeping the window alive."""
    import weakref

    ref = weakref.ref(bridge)

    def emit(_event) -> None:
        target = ref()
        if target is not None:
            try:
                getattr(target, signal_name).emit()
            except RuntimeError:  # the window was closed
                pass

    return emit


class MainWindow(QMainWindow):
    def __init__(self, ctx: AppContext, confirm: ConfirmFn = ask_confirm,
                 startup_dir: Path | None = None, engine=None, tester=None, desktop=None,
                 hotkey_label: str | None = None, telegram=None, sessions=None) -> None:
        super().__init__()
        self.ctx = ctx
        self.engine = engine
        self.setWindowTitle(APP_NAME)
        self.resize(1240, 800)
        self.setMinimumSize(960, 640)

        central = QWidget()
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.setCentralWidget(central)

        side = QFrame()
        side.setObjectName("sidebarFrame")
        side.setFixedWidth(232)
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(0, 16, 0, 12)
        side_layout.setSpacing(6)
        brand_row = QHBoxLayout()
        brand_row.setContentsMargins(20, 0, 16, 6)
        brand_row.setSpacing(11)
        mark = QLabel()
        mark.setPixmap(brand_mark(34))
        brand_text = QVBoxLayout()
        brand_text.setSpacing(0)
        brand = QLabel(APP_NAME)
        brand.setObjectName("brand")
        self.session_id = new_session_id()
        sub = QLabel(f"AI desktop agent · v{__version__}")
        sub.setObjectName("brandSub")
        brand_text.addWidget(brand)
        brand_text.addWidget(sub)
        brand_row.addWidget(mark)
        brand_row.addLayout(brand_text, 1)
        side_layout.addLayout(brand_row)
        self.nav = QListWidget()
        self.nav.setObjectName("sidebar")
        self.nav.setAccessibleName("Navigation")
        self.nav.setIconSize(QSize(18, 18))
        side_layout.addWidget(self.nav, 1)
        self.agent_pill = QLabel()
        self.agent_pill.setObjectName("agentPill")
        self.agent_pill.setTextFormat(Qt.TextFormat.RichText)
        self.agent_pill.setWordWrap(True)
        self.pause_btn = QPushButton()
        self.pause_btn.setMinimumHeight(38)
        self.pause_btn.clicked.connect(self._pause_clicked)
        self.pause_note = QLabel()
        self.pause_note.setObjectName("brandSub")
        self.pause_note.setWordWrap(True)
        self.pause_note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.stop_btn = QPushButton()
        self.stop_btn.setMinimumHeight(44)
        self.stop_btn.clicked.connect(self._stop_clicked)
        stop_box = QVBoxLayout()
        stop_box.setContentsMargins(14, 0, 14, 0)
        stop_box.setSpacing(8)
        stop_box.addWidget(self.agent_pill)
        stop_box.addWidget(self.pause_note)
        stop_box.addWidget(self.pause_btn)
        stop_box.addWidget(self.stop_btn)
        self.stop_hint = QLabel(f"or press {hotkey_label}" if hotkey_label else "")
        self.stop_hint.setObjectName("brandSub")
        self.stop_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        stop_box.addWidget(self.stop_hint)
        side_layout.addLayout(stop_box)
        layout.addWidget(side)

        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)

        self.pages: dict[str, QWidget] = {
            "start": StartPage(ctx, self.open_chat, self.navigate, self.session_id, tester),
            "dashboard": DashboardPage(ctx, self.navigate, engine),
            "chat": ChatPage(ctx, engine),
            "live": LiveDesktopPage(ctx, engine, desktop),
            "tasks": TasksPage(ctx, confirm, engine),
            "approvals": ApprovalsPage(ctx, confirm, getattr(engine, "approvals", None)),
            "sessions": SessionsPage(ctx, sessions),
            "memory": MemoryPage(ctx, confirm),
            "speed": SpeedPage(ctx, confirm, desktop),
            "telegram": TelegramPage(ctx, confirm, telegram),
            "settings": SettingsPage(ctx, self.set_theme, self.run_wizard, confirm, startup_dir, tester),
        }
        self._rows: dict[str, int] = {}
        self._keys: dict[int, str] = {}
        labels = dict(PAGES)
        colors = current_colors()
        for group, keys in NAV_GROUPS:
            heading = QListWidgetItem(group.upper())
            heading.setFlags(Qt.ItemFlag.NoItemFlags)
            font = QFont(self.nav.font())
            font.setPointSizeF(7.5)
            font.setBold(True)
            font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.4)
            heading.setFont(font)
            heading.setSizeHint(QSize(0, 30 if self.nav.count() else 22))
            heading.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom)
            self.nav.addItem(heading)
            for key in keys:
                item = QListWidgetItem(icon(NAV_ICONS[key], colors["muted"], colors["text"]), labels[key])
                item.setData(Qt.ItemDataRole.UserRole, key)
                item.setSizeHint(QSize(0, 34))
                self._rows[key] = self.nav.count()
                self._keys[self.nav.count()] = key
                self.nav.addItem(item)
        for key, _label in PAGES:
            self.stack.addWidget(self.pages[key])
        self.nav.currentRowChanged.connect(self._nav_changed)
        self.nav.setCurrentRow(self._rows["start"])

        vault = "Credential Manager: OK" if ctx.secrets is not None else "Credential Manager: unavailable"
        self.statusBar().showMessage(f"  {vault}   ·   Data: {ctx.settings.resolved_data_dir}")
        self.statusBar().setSizeGripEnabled(False)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(REFRESH_MS)

        self._bridge = _StopBridge(self)
        self._bridge.changed.connect(self._update_stop_button)
        ctx.bus.subscribe("agent.emergency_stop", lambda _e: self._bridge.changed.emit())
        ctx.bus.subscribe("agent.paused", lambda _e: self._bridge.changed.emit())
        self._update_stop_button()

        self._approval_bridge = _ApprovalBridge(self)
        self._approval_bridge.requested.connect(self._approval_arrived)
        ctx.bus.subscribe("approval.requested", _weak(self._approval_bridge, "requested"))
        ctx.bus.subscribe("approval.decided", _weak(self._approval_bridge, "requested"))
        self._update_approval_count()

    def _update_approval_count(self) -> int:
        service = getattr(self.engine, "approvals", None)
        count = len(service.pending()) if service is not None else 0
        self.nav.item(self.nav_row("approvals")).setText(f"Approvals ({count})" if count else "Approvals")
        return count

    def nav_row(self, key: str) -> int:
        """The sidebar row of a page (the sidebar also has group headings, so rows are not PAGES indexes)."""
        return self._rows[key]

    def _approval_arrived(self) -> None:
        """Bring the window forward and show the request (or tidy up after an answer)."""
        if self._update_approval_count():
            self.navigate("approvals")
            if self.isMinimized():
                self.showNormal()
            self.raise_()
            self.activateWindow()
        self.pages["approvals"].refresh()  # type: ignore[attr-defined]

    def _stop_clicked(self) -> None:
        if self.engine is None:
            return
        if self.ctx.desktop_lock.emergency_stopped:
            self.engine.resume_control(actor=ACTOR)
        else:
            self.engine.emergency_stop(actor=ACTOR, source="desktop")
        self._update_stop_button()

    def _pause_clicked(self) -> None:
        if self.engine is None:
            return
        if self.engine.paused:
            self.engine.resume(actor=ACTOR)
        else:
            self.engine.pause("paused by you", actor=ACTOR)
        self._update_stop_button()

    def _update_agent_pill(self) -> None:
        colors = current_colors()
        engine = self.engine
        if engine is None:
            dot, text = colors["subtle"], "Agent not running"
        elif self.ctx.desktop_lock.emergency_stopped:
            dot, text = colors["danger"], "Stopped · control is yours"
        elif getattr(engine, "paused", False):
            dot, text = colors["warning"], "Paused"
        elif getattr(engine, "current_task", None):
            dot, text = colors["accent"], f"Working · task #{engine.current_task}"
        else:
            dot, text = colors["success"], "Ready · waiting for a task"
        self.agent_pill.setText(f'<span style="color:{dot}; font-size:11pt;">●</span>&nbsp;&nbsp;{text}')
        self.agent_pill.setAccessibleName(f"Agent status: {text}")

    def _update_stop_button(self) -> None:
        paused = bool(self.engine is not None and self.engine.paused)
        colors = current_colors()
        self.pause_btn.setText("Resume agent" if paused else "Pause agent")
        self.pause_btn.setIcon(icon("play" if paused else "pause", "#ffffff" if paused else colors["muted"]))
        self.pause_btn.setObjectName("primary" if paused else "")
        self.pause_btn.setAccessibleName(self.pause_btn.text())
        self.pause_btn.setEnabled(self.engine is not None)
        repolish(self.pause_btn)
        reason = self.engine.pause_reason if paused else None
        self.pause_note.setText(f"Paused: {reason}" if reason else "")
        self.pause_note.setVisible(bool(reason))
        stopped = self.ctx.desktop_lock.emergency_stopped
        self.stop_btn.setText("Resume control" if stopped else "Emergency stop")
        self.stop_btn.setIcon(icon("play" if stopped else "stop", "#ffffff"))
        self.stop_btn.setObjectName("primary" if stopped else "stop")
        self.stop_btn.setAccessibleName(self.stop_btn.text())
        self.stop_btn.setEnabled(self.engine is not None)
        repolish(self.stop_btn)
        self._update_agent_pill()
        page = self.stack.currentWidget()
        if hasattr(page, "refresh"):
            page.refresh()

    def current_key(self) -> str:
        return self._keys[self.nav.currentRow()]

    def navigate(self, key: str) -> None:
        self.nav.setCurrentRow(self._rows[key])

    def _nav_changed(self, row: int) -> None:
        if row not in self._keys:
            return
        page = self.pages[self._keys[row]]
        self.stack.setCurrentWidget(page)
        page.refresh()  # type: ignore[attr-defined]

    def _tick(self) -> None:
        self._update_agent_pill()
        page = self.stack.currentWidget()
        if getattr(page, "auto_refresh", False) and self.isVisible():
            page.refresh()  # type: ignore[attr-defined]

    def open_chat(self, starter: str, mode: str = "auto") -> None:
        self.navigate("chat")
        self.pages["chat"].start_with(starter, mode)  # type: ignore[attr-defined]

    def set_theme(self, name: str) -> None:
        app = QApplication.instance()
        if app is not None:
            apply_theme(app, name)  # type: ignore[arg-type]
            self._paint_icons()
            self._update_stop_button()

    def _paint_icons(self) -> None:
        """The sidebar's icons in the colours of the theme in use."""
        colors = current_colors()
        for row, key in self._keys.items():
            self.nav.item(row).setIcon(icon(NAV_ICONS[key], colors["muted"], colors["text"]))

    def run_wizard(self) -> None:
        wizard = SetupWizard(self.ctx, self)
        if wizard.exec():
            for page in self.pages.values():
                page.refresh()  # type: ignore[attr-defined]
