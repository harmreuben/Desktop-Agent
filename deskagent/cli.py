"""Command line: ``python -m deskagent <command>``.

    app                      open the desktop application
    test-ai                  send one short message to the default AI provider
    ask "instruction"        run one task now and print the plan, steps and result
    telegram test|run        check the bot token, or serve the Telegram bot from this terminal
    init                     create folders and database
    doctor                   check that everything Phase 1 needs is working
    secret set NAME          store a secret in Windows Credential Manager (hidden prompt)
    secret delete NAME       remove a secret
    secret status            show which secrets are set (never shows values)
    retention                delete logs older than the configured retention
    version                  print the version
"""

from __future__ import annotations

import argparse
import getpass
import os
import platform
import sys
import tempfile
import threading

from deskagent import APP_NAME, __version__
from deskagent.config.settings import Settings, load_settings
from deskagent.database.connection import Database
from deskagent.database.migrator import discover_migrations, pending_migrations

OK, WARN, FAIL = "OK  ", "WARN", "FAIL"
REQUIRED_TABLES = {
    "users", "agent_settings", "ai_providers", "tasks", "task_steps", "task_logs",
    "task_checkpoints", "automation_sessions", "break_schedules", "speed_profiles",
    "application_profiles", "telegram_users", "telegram_messages", "file_records",
    "approval_requests", "audit_logs", "memory_records",
}


def _print(status: str, message: str) -> None:
    print(f"  [{status}] {message}")


def cmd_init(settings: Settings) -> int:
    from deskagent.bootstrap import build_context

    ctx = build_context(settings, recover_tasks=False)
    ctx.audit.record("app.init", actor=getpass.getuser(), source="cli")
    print(f"{APP_NAME} data folder: {settings.resolved_data_dir}")
    print(f"Database:          {settings.db_path}")
    print(f"Logs:              {settings.log_dir}")
    print("Initialisation complete.")
    return 0


def cmd_doctor(settings: Settings, browser: bool = False) -> int:
    failures = 0
    print(f"{APP_NAME} {__version__} health check")

    version_ok = sys.version_info >= (3, 11)
    _print(OK if version_ok else FAIL, f"Python {platform.python_version()} (3.11+ required, 3.12 recommended)")
    failures += 0 if version_ok else 1

    if platform.system() == "Windows":
        _print(OK, f"Windows {platform.release()} ({platform.version()})")
    else:
        _print(WARN, f"Running on {platform.system()}: desktop control needs Windows 10/11")

    try:
        settings.ensure_directories()
        with tempfile.NamedTemporaryFile(dir=settings.resolved_data_dir, delete=True):
            pass
        _print(OK, f"Data folder writable: {settings.resolved_data_dir}")
    except OSError as exc:
        _print(FAIL, f"Data folder not writable: {exc}")
        return 1

    db = Database(settings.db_path)
    try:
        pending = pending_migrations(db, discover_migrations())
        if pending:
            _print(FAIL, f"{len(pending)} database migration(s) pending; run: python -m deskagent init")
            failures += 1
        else:
            missing = REQUIRED_TABLES - set(db.table_names())
            if missing:
                _print(FAIL, f"Missing tables: {sorted(missing)}")
                failures += 1
            else:
                _print(OK, f"Database ready with all {len(REQUIRED_TABLES)} tables: {settings.db_path}")
        with db.connection() as conn:
            fk = conn.execute("PRAGMA foreign_keys").fetchone()[0]
            journal = conn.execute("PRAGMA journal_mode").fetchone()[0]
            integrity = conn.execute("PRAGMA quick_check").fetchone()[0]
        _print(OK if fk == 1 else FAIL, f"Foreign keys {'on' if fk == 1 else 'OFF'}")
        _print(OK if journal.lower() == "wal" else WARN, f"Journal mode {journal}")
        _print(OK if integrity == "ok" else FAIL, f"Integrity check: {integrity}")
        failures += (0 if fk == 1 else 1) + (0 if integrity == "ok" else 1)
    except Exception as exc:  # report, don't crash
        _print(FAIL, f"Database error: {exc}")
        failures += 1

    try:
        import PySide6

        _print(OK, f"PySide6 {PySide6.__version__} (desktop interface)")
    except ImportError:
        _print(FAIL, "PySide6 missing: run scripts\\setup.ps1 again")
        failures += 1

    if platform.system() == "Windows":
        try:
            from deskagent.computer.windows import create_desktop

            desktop = create_desktop()
            if desktop is None:
                raise RuntimeError("see the log for details")
            shot = desktop.screenshot()
            windows = desktop.list_windows()
            _print(OK, f"Desktop control ready: screen {shot.width}×{shot.height}, {len(windows)} open windows")
        except Exception as exc:
            _print(FAIL, f"Desktop control unavailable: {exc}")
            failures += 1
        import importlib.util

        from deskagent.office.excel_live import excel_installed

        if excel_installed():
            _print(OK, "Microsoft Excel found: live recalculation and PDF export available")
        else:
            _print(WARN, "Microsoft Excel not found: workbooks still work; formulas are checked by DeskAgent itself")
        import shutil

        if shutil.which("git"):
            _print(OK, "Git found: coding checkpoints available")
        else:
            _print(WARN, "Git not found: install it from https://git-scm.com for coding checkpoints")
        if importlib.util.find_spec("playwright") is None:
            _print(WARN, "Browser automation not installed (run setup again)")
        else:
            edge = any(os.path.exists(p) for p in (
                r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"))
            if edge or shutil.which("google-chrome") or shutil.which("chrome"):
                _print(OK, "Browser automation ready (uses " + ("Microsoft Edge" if edge else "Chrome") + ")")
            else:
                _print(WARN, "Browser automation: Microsoft Edge or Google Chrome was not found")
        if shutil.which("node") and shutil.which("npm"):
            _print(OK, "Node.js found: JavaScript projects can be built and tested")
        else:
            _print(WARN, "Node.js not found: Python and static-site projects still work (nodejs.org to add it)")
        if importlib.util.find_spec("rapidocr_onnxruntime") is not None:
            _print(OK, "Screen reading (OCR) installed")
        else:
            _print(FAIL, "Screen reading (OCR) missing: run scripts\\setup.ps1 again")
            failures += 1

    try:
        from deskagent.security.secrets import KeyringBackend

        backend = KeyringBackend()
        _print(OK, f"Secure credential store: {backend.backend_name}")
    except Exception as exc:
        level = FAIL if platform.system() == "Windows" else WARN
        _print(level, f"Secure credential store unavailable: {exc}")
        failures += 1 if level == FAIL else 0

    if browser:
        from pathlib import Path

        from deskagent.browser.session import BrowserOptions, BrowserSession

        with tempfile.TemporaryDirectory() as tmp:
            session = BrowserSession(BrowserOptions(profile_dir=Path(tmp) / "p", downloads_dir=Path(tmp),
                                                    headless=True))
            try:
                session.start()
                session.page.set_content("<title>DeskAgent check</title><p>ok</p>")
                ok = session.page.title() == "DeskAgent check"
                _print(OK if ok else FAIL, f"Browser started and works ({session.description})")
                failures += 0 if ok else 1
            except Exception as exc:  # noqa: BLE001
                _print(FAIL, f"Browser could not start: {str(exc)[:200]}")
                failures += 1
            finally:
                session.close()
    print("All checks passed." if failures == 0 else f"{failures} problem(s) found.")
    return 0 if failures == 0 else 1


def cmd_secret(settings: Settings, action: str, name: str | None) -> int:
    from deskagent.bootstrap import build_context
    from deskagent.security.secrets import KnownSecret

    ctx = build_context(settings, recover_tasks=False)
    if ctx.secrets is None:
        print("No secure credential store is available on this machine. Nothing was saved.")
        return 1
    user = getpass.getuser()
    if action == "status":
        for secret_name, present in ctx.secrets.status().items():
            print(f"  {secret_name:<22} {'set' if present else '-'}")
        return 0
    if not name:
        print("A secret name is required. Known names: " + ", ".join(s.value for s in KnownSecret))
        return 2
    if action == "set":
        value = getpass.getpass(f"Value for '{name}' (input hidden): ")
        try:
            ctx.secrets.set(name, value)
        except ValueError as exc:
            print(f"Not saved: {exc}")
            return 2
        ctx.audit.record("secret.set", actor=user, source="cli", target=name)
        print(f"Saved '{name}' to the secure credential store.")
        return 0
    if action == "delete":
        ctx.secrets.delete(name)
        ctx.audit.record("secret.delete", actor=user, source="cli", target=name)
        print(f"Deleted '{name}'.")
        return 0
    return 2


def cmd_retention(settings: Settings) -> int:
    from deskagent.bootstrap import build_context
    from deskagent.database.retention import apply_retention

    ctx = build_context(settings, recover_tasks=False)
    result = apply_retention(
        ctx.db,
        task_log_days=settings.task_log_retention_days,
        telegram_message_days=settings.telegram_message_retention_days,
        audit_days=settings.audit_retention_days,
    )
    ctx.audit.record("retention.apply", actor=getpass.getuser(), source="cli", details=result)
    for table, count in result.items():
        print(f"  {table:<18} {count} row(s) removed")
    return 0


def cmd_test_ai(settings: Settings) -> int:
    from deskagent.ai.factory import default_client, test_connection
    from deskagent.bootstrap import build_context
    from deskagent.core.errors import AgentError

    ctx = build_context(settings, recover_tasks=False)
    try:
        llm = default_client(ctx)
    except AgentError as exc:
        print(f"  [{FAIL}] {exc}")
        return 1
    print(f"Testing {llm.provider_name} with model {llm.model}...")
    result = test_connection(llm)
    _print(OK if result.ok else FAIL, result.message)
    return 0 if result.ok else 1


def cmd_backup(settings: Settings, action: str, path: str | None, no_files: bool) -> int:
    """`backup create [--to file.zip] [--no-files]` and `backup restore file.zip`."""
    from pathlib import Path

    from deskagent.core.errors import AgentError
    from deskagent.maintenance.backup import create_backup, read_manifest, restore_backup

    try:
        if action == "create":
            result = create_backup(settings, Path(path) if path else None, include_files=not no_files)
            print(f"Backup saved: {result.path}  ({result.size / 1_048_576:.1f} MB, {result.files} files)")
            for item in result.skipped[:20]:
                print(f"  left out: {item}")
            print("API keys, the Telegram bot token and the PIN are NOT in the backup (enter them again on "
                  "the new PC).")
            return 0
        if not path:
            print("Say which backup to restore: backup restore C:\\path\\DeskAgent-backup.zip")
            return 2
        manifest = read_manifest(Path(path))
        print(f"Restoring backup from {manifest.get('computer') or 'another PC'}, made {manifest.get('created')}")
        result = restore_backup(settings, Path(path), include_files=not no_files)
    except AgentError as exc:
        print(f"Not done: {exc}")
        return 1
    print(f"Restored the database and {result.files_restored} files "
          f"({result.files_kept} already here were left unchanged).")
    if result.previous_db:
        print(f"The database that was here before is saved as {result.previous_db}")
    for note in result.notes:
        print(f"Note: {note}")
    if result.providers_needing_keys:
        print("Enter the API key again (Settings → AI providers) for: " + ", ".join(result.providers_needing_keys))
    if result.telegram_accounts:
        print("Telegram: save the bot token again on the Telegram page (your authorised accounts came across).")
    return 0


def cmd_telegram(settings: Settings, action: str) -> int:
    """`telegram test` checks the token; `telegram run` serves the bot from this terminal (Ctrl+C stops)."""
    import time

    from deskagent.bootstrap import build_context
    from deskagent.core.errors import AgentError
    from deskagent.telegram.service import TelegramService

    ctx = build_context(settings)
    if action == "test":
        try:
            name = TelegramService(ctx).test()
        except AgentError as exc:
            print(f"Telegram test failed: {exc}")
            return 1
        print(f"Token works. Your bot is {name}. Open Telegram, find {name} and send /start.")
        return 0

    from deskagent.computer.hotkey import HOTKEY_LABEL, EmergencyHotkey
    from deskagent.computer.windows import create_desktop
    from deskagent.core.instance import InstanceLock
    from deskagent.orchestration.engine import create_engine

    lock = InstanceLock(settings.resolved_data_dir)
    if not lock.acquire():
        print("DeskAgent is already open on this PC. Use the bot from the app (Telegram page), or close the "
              "app first.")
        return 1
    desktop = create_desktop()
    engine = create_engine(ctx, desktop)
    service = TelegramService(ctx, engine)
    ctx.bus.subscribe("telegram.status", lambda e: print(f"Bot: {e.payload['status']}"))
    ctx.bus.subscribe("task.result", lambda e: print(
        f"Task #{e.payload['task_id']} {'finished' if e.payload.get('ok') else 'did not finish'}"))
    hotkey = EmergencyHotkey(lambda: engine.emergency_stop(actor="hotkey", source="hotkey"))
    if desktop is not None and hotkey.start():
        print(f"(Desktop control on. Press {HOTKEY_LABEL} to stop instantly.)")
    if not service.start():
        print(f"Could not start the bot: {service.problem}")
        hotkey.stop()
        return 1
    engine.start()
    print("DeskAgent is listening on Telegram. Press Ctrl+C here to stop.")
    try:
        while service.running:
            time.sleep(0.5)
        print(f"Bot stopped: {service.status()}")
        return 1
    except KeyboardInterrupt:
        print("Stopping…")
        return 0
    finally:
        service.stop()
        engine.stop()
        hotkey.stop()
        lock.release()


def cmd_ask(settings: Settings, instruction: str, mode: str = "auto", on_screen: bool = False) -> int:
    from deskagent.bootstrap import build_context
    from deskagent.core.task_state import TaskStatus
    from deskagent.orchestration.engine import create_engine

    from deskagent.computer.hotkey import HOTKEY_LABEL, EmergencyHotkey
    from deskagent.computer.windows import create_desktop

    ctx = build_context(settings)
    desktop = create_desktop()
    engine = create_engine(ctx, desktop)
    hotkey = EmergencyHotkey(lambda: engine.emergency_stop(actor="hotkey", source="hotkey"))
    if desktop is not None and hotkey.start():
        print(f"(Desktop control on. Press {HOTKEY_LABEL} to stop instantly.)")
    monitor = engine.takeover_monitor()
    if monitor is not None:
        monitor.start()

    def on_pause(event) -> None:
        if event.payload.get("paused"):
            print(f"\nPaused: {event.payload.get('reason')}. Press Enter here to let the agent continue.")
            threading.Thread(target=lambda: (input(), engine.resume(actor="cli")), daemon=True).start()

    ctx.bus.subscribe("agent.paused", on_pause)

    def show(event) -> None:
        p = event.payload
        if event.topic == "task.status" and p["status"] == "planning":
            print("Planning...")
        elif event.topic == "task.plan":
            print(f"Plan: {p['goal']}" + (f"  (round {p['round']})" if p.get("round", 1) > 1 else ""))
            for i, step in enumerate(p["steps"], start=1):
                print(f"  {i}. {step}")
        elif event.topic == "task.step" and p["status"] in ("succeeded", "failed"):
            print(f"  [{'OK  ' if p['status'] == 'succeeded' else 'FAIL'}] {p['description']}")

    ctx.bus.subscribe("*", show)
    task = ctx.tasks.create_task(instruction, "cli", requested_by=getpass.getuser(), mode=mode,
                                 on_screen=on_screen)
    try:
        done = engine.run_task(task.id)
    finally:
        hotkey.stop()
        if monitor is not None:
            monitor.stop()
    print()
    if done.status == TaskStatus.COMPLETED:
        print(done.result_summary)
        return 0
    print(f"Task {done.status.value}: {done.error_message or ''}")
    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="deskagent", description=f"{APP_NAME} command line")
    parser.add_argument("--env-file", default=".env", help="settings file (default: .env)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("app", help="open the desktop application")
    sub.add_parser("test-ai", help="test the default AI provider")
    ask = sub.add_parser("ask", help="run one task now")
    ask.add_argument("instruction")
    ask.add_argument("--mode", choices=["auto", "plan", "review"], default="auto",
                     help="auto = do it; plan / review = only look, change nothing")
    ask.add_argument("--screen", action="store_true",
                     help="do it on screen with the mouse and keyboard, like a person")
    bk = sub.add_parser("backup", help="back up DeskAgent to a .zip, or restore one (e.g. on a new PC)")
    bk.add_argument("action", choices=["create", "restore"])
    bk.add_argument("path", nargs="?", help="restore: the backup .zip")
    bk.add_argument("--to", dest="to", help="create: where to save the .zip")
    bk.add_argument("--no-files", action="store_true", help="only settings and history, not the workspace files")
    tg = sub.add_parser("telegram", help="test the Telegram bot token, or run the bot in this terminal")
    tg.add_argument("action", choices=["test", "run"])
    sub.add_parser("init", help="create folders and database")
    doc = sub.add_parser("doctor", help="run health checks")
    doc.add_argument("--browser", action="store_true", help="also start the web browser once (slower)")
    sub.add_parser("retention", help="apply log retention")
    sub.add_parser("version", help="print version")
    secret = sub.add_parser("secret", help="manage secrets")
    secret.add_argument("action", choices=["set", "delete", "status"])
    secret.add_argument("name", nargs="?")
    return parser


def main(argv: list[str] | None = None) -> int:
    raw = sys.argv[1:] if argv is None else argv
    if raw[:1] == ["show-run"]:  # internal: a visible window for one command (Screen mode)
        from deskagent.coding.show_run import main as show_run

        return show_run(raw[1:])
    args = build_parser().parse_args(argv)
    if args.command == "version":
        print(f"{APP_NAME} {__version__}")
        return 0
    env_file = args.env_file if os.path.exists(args.env_file) else None
    settings = load_settings(env_file=env_file)
    if args.command == "app":
        from deskagent.app.main import run_app

        return run_app(settings)
    if args.command == "init":
        return cmd_init(settings)
    if args.command == "test-ai":
        return cmd_test_ai(settings)
    if args.command == "ask":
        return cmd_ask(settings, args.instruction, args.mode, args.screen)
    if args.command == "backup":
        return cmd_backup(settings, args.action, args.to if args.action == "create" else args.path, args.no_files)
    if args.command == "telegram":
        return cmd_telegram(settings, args.action)
    if args.command == "doctor":
        return cmd_doctor(settings, args.browser)
    if args.command == "secret":
        return cmd_secret(settings, args.action, args.name)
    if args.command == "retention":
        return cmd_retention(settings)
    return 2
