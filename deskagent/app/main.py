"""Starts the desktop application."""

from __future__ import annotations

import platform
import sys

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from deskagent import APP_NAME
from deskagent.api.server import (
    DEFAULT_PORT, ENABLED_KEY, PORT_KEY, LocalApiServer, create_api, ensure_token,
)
from deskagent.app.main_window import MainWindow
from deskagent.app.setup_logic import SETUP_DONE_KEY
from deskagent.app.theme import apply_theme
from deskagent.app.wizard import SetupWizard
from deskagent.bootstrap import build_context
from deskagent.config.settings import Settings
from deskagent.orchestration.engine import create_engine


def run_app(settings: Settings) -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    if platform.system() == "Windows":
        app.setFont(QFont("Segoe UI", 10))
    import os

    from deskagent.core.instance import InstanceLock
    from deskagent.maintenance.updater import wait_for_previous

    wait_for_previous(os.environ.pop("DESKAGENT_RESTART_WAIT", None))  # restarting after an update: old one first
    lock = InstanceLock(settings.resolved_data_dir)
    if not lock.acquire():
        from PySide6.QtWidgets import QMessageBox

        QMessageBox.information(None, APP_NAME, f"{APP_NAME} is already open on this PC. Look for it in the "
                                                "taskbar (or close the `telegram run` window first).")
        return 0
    ctx = build_context(settings)
    apply_theme(app, ctx.preferences.get("ui.theme", "dark"))

    if not ctx.preferences.get(SETUP_DONE_KEY, False):
        SetupWizard(ctx).exec()  # cancelling is fine: the wizard shows again next start

    from deskagent.computer.hotkey import EmergencyHotkey
    from deskagent.computer.windows import create_desktop

    desktop = create_desktop()
    engine = create_engine(ctx, desktop)
    engine.start()
    from deskagent.computer.hotkey import DEFAULT_COMBO, HOTKEY_KEY

    try:
        hotkey = EmergencyHotkey(lambda: engine.emergency_stop(actor="hotkey", source="hotkey"),
                                 str(ctx.preferences.get(HOTKEY_KEY) or DEFAULT_COMBO))
    except ValueError:  # a bad saved shortcut must never leave you without one
        hotkey = EmergencyHotkey(lambda: engine.emergency_stop(actor="hotkey", source="hotkey"))
    hotkey_ok = desktop is not None and hotkey.start()
    monitor = engine.takeover_monitor()
    if monitor is not None:
        monitor.start()
    api = None
    if ctx.preferences.get(ENABLED_KEY, False) and ctx.secrets is not None:
        ensure_token(ctx)
        api = LocalApiServer(create_api(ctx, engine), int(ctx.preferences.get(PORT_KEY, DEFAULT_PORT)))
        api.start()

    from deskagent.sessions.manager import SessionManager
    from deskagent.telegram.service import TelegramService

    sessions = SessionManager(ctx, engine)
    sessions.start_timer()
    telegram = TelegramService(ctx, engine, sessions=sessions)
    from PySide6.QtCore import QObject, Signal

    from deskagent.maintenance import updater as update_module

    class _Quitter(QObject):
        quit_now = Signal()

    quitter = _Quitter()
    quitter.quit_now.connect(app.quit)  # the updater asks from its own thread; Qt quits on this one

    def tell_approvers(text: str) -> None:
        if telegram.bot is not None and telegram.running:
            telegram.bot.notify_approvers(text)

    updater = update_module.Updater(ctx, is_idle=engine.is_idle, quit_app=quitter.quit_now.emit,
                                    notify=tell_approvers)
    update_module.CURRENT = updater
    telegram.updater = updater
    if telegram.enabled:
        telegram.start()  # problems are shown on the Telegram page
    finished, failed = update_module.finish_update(
        settings.resolved_data_dir, lambda: update_module.self_test(ctx, engine, desktop))
    if failed is not None:  # the new version does not work here: go back to the one before (4.0)
        tell_approvers(updater.roll_back(failed) + f"\nWhat failed: {finished}")
    elif finished:
        ctx.audit.record("update.done", actor="updater", source="system", details={"note": finished[:200]})
        tell_approvers(finished)
    updater.start()

    def shutdown() -> None:
        updater.stop()
        telegram.stop()
        sessions.stop_timer()
        if monitor is not None:
            monitor.stop()
        hotkey.stop()
        engine.stop()
        if api is not None:
            api.stop()

    app.aboutToQuit.connect(shutdown)
    window = MainWindow(ctx, engine=engine, desktop=desktop, telegram=telegram, sessions=sessions,
                        hotkey_label=hotkey.label if hotkey_ok else None)
    window.show()
    from deskagent.app.recovery import ask_about_interrupted

    ask_about_interrupted(ctx, window, engine)  # tasks cut off by a crash or shutdown: you decide
    ctx.audit.record("app.start", actor="system", source="desktop",
                     details={"local_api": api is not None, "desktop_control": desktop is not None,
                              "emergency_hotkey": hotkey_ok, "telegram": telegram.running})
    code = app.exec()
    # Close the windows in an orderly way while Qt is still alive (avoids a PySide6 crash at exit).
    import gc

    for widget in app.topLevelWidgets():
        widget.deleteLater()
    app.processEvents()
    gc.collect()
    lock.release()
    return code
