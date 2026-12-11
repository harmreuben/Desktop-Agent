"""Main window: sidebar navigation and pages."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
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
from deskagent.app.theme import apply_theme
from deskagent.app.widgets import ACTOR, ConfirmFn, ask_confirm, repolish
from deskagent.app.wizard import SetupWizard
from deskagent.bootstrap import AppContext

PAGES = [("start", "Start"), ("dashboard", "Dashboard"), ("chat", "Chat"), ("live", "Live desktop"), ("tasks", "Tasks"),
         ("approvals", "Approvals"), ("sessions", "Work sessions"), ("memory", "Memory"), ("speed", "Human-Speed"),
         ("telegram", "Telegram"), ("settings", "Settings")]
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
        side.setFixedWidth(210)
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(0, 0, 0, 12)
        brand = QLabel(APP_NAME)
        brand.setObjectName("brand")
        self.session_id = new_session_id()
        sub = QLabel(f"AI desktop agent · v{__version__}")
        sub.setObjectName("brandSub")
        side_layout.addWidget(brand)
        side_layout.addWidget(sub)
        self.nav = QListWidget()
        self.nav.setObjectName("sidebar")
        self.nav.setAccessibleName("Navigation")
        side_layout.addWidget(self.nav, 1)
        self.pause_btn = QPushButton()
        self.pause_btn.setMinimumHeight(36)
        self.pause_btn.clicked.connect(self._pause_clicked)
        self.pause_note = QLabel()
        self.pause_note.setObjectName("brandSub")
        self.pause_note.setWordWrap(True)
        self.pause_note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.stop_btn = QPushButton()
        self.stop_btn.setMinimumHeight(44)
        self.stop_btn.clicked.connect(self._stop_clicked)
        stop_box = QVBoxLayout()
        stop_box.setContentsMargins(12, 0, 12, 0)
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
        for key, label in PAGES:
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, key)
            self.nav.addItem(item)
            self.stack.addWidget(self.pages[key])
        self.nav.currentRowChanged.connect(self._nav_changed)
        self.nav.setCurrentRow(0)

        vault = "Credential Manager: OK" if ctx.secrets is not None else "Credential Manager: unavailable"
        self.statusBar().showMessage(f"{vault}   ·   Data: {ctx.settings.resolved_data_dir}")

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
        row = [k for k, _ in PAGES].index("approvals")
        self.nav.item(row).setText(f"Approvals ({count})" if count else "Approvals")
        return count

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

    def _update_stop_button(self) -> None:
        paused = bool(self.engine is not None and self.engine.paused)
        self.pause_btn.setText("▶  Resume agent" if paused else "❚❚  Pause agent")
        self.pause_btn.setObjectName("primary" if paused else "")
        self.pause_btn.setAccessibleName(self.pause_btn.text())
        self.pause_btn.setEnabled(self.engine is not None)
        repolish(self.pause_btn)
        reason = self.engine.pause_reason if paused else None
        self.pause_note.setText(f"Paused: {reason}" if reason else "")
        self.pause_note.setVisible(bool(reason))
        stopped = self.ctx.desktop_lock.emergency_stopped
        self.stop_btn.setText("Resume control" if stopped else "■  Emergency stop")
        self.stop_btn.setObjectName("primary" if stopped else "stop")
        self.stop_btn.setAccessibleName(self.stop_btn.text())
        self.stop_btn.setEnabled(self.engine is not None)
        repolish(self.stop_btn)
        page = self.stack.currentWidget()
        if hasattr(page, "refresh"):
            page.refresh()

    def current_key(self) -> str:
        return PAGES[self.nav.currentRow()][0]

    def navigate(self, key: str) -> None:
        index = [k for k, _ in PAGES].index(key)
        self.nav.setCurrentRow(index)

    def _nav_changed(self, row: int) -> None:
        if row < 0:
            return
        page = self.pages[PAGES[row][0]]
        self.stack.setCurrentWidget(page)
        page.refresh()  # type: ignore[attr-defined]

    def _tick(self) -> None:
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

    def run_wizard(self) -> None:
        wizard = SetupWizard(self.ctx, self)
        if wizard.exec():
            for page in self.pages.values():
                page.refresh()  # type: ignore[attr-defined]
