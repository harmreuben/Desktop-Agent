"""Builds the shared application context used by the CLI, desktop app and engine."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from deskagent.config.settings import Settings
from deskagent.core.desktop_lock import DesktopControlLock
from deskagent.core.errors import SecretStoreUnavailable
from deskagent.core.events import EventBus
from deskagent.database.connection import Database
from deskagent.database.migrator import migrate
from deskagent.database.settings_repository import SettingsRepository
from deskagent.observability.log import configure_logging
from deskagent.orchestration.task_service import TaskService
from deskagent.security.audit import AuditLog
from deskagent.security.redaction import Redactor, default_redactor
from deskagent.security.secrets import KeyringBackend, SecretBackend, SecretStore

log = logging.getLogger("deskagent.bootstrap")


@dataclass
class AppContext:
    settings: Settings
    redactor: Redactor
    db: Database
    audit: AuditLog
    bus: EventBus
    desktop_lock: DesktopControlLock
    tasks: TaskService
    preferences: SettingsRepository
    secrets: SecretStore | None  # None when no secure store exists (reported by `doctor`)


def build_context(
    settings: Settings,
    *,
    secret_backend: SecretBackend | None = None,
    configure_logs: bool = True,
    recover_tasks: bool = True,
) -> AppContext:
    settings.ensure_directories()
    redactor = default_redactor
    if configure_logs:
        configure_logging(settings.log_dir, settings.log_level, redactor)

    db = Database(settings.db_path)
    applied = migrate(db)
    if applied:
        log.info("Database migrated: %s", ", ".join(f"{m.version:04d}" for m in applied))

    secrets: SecretStore | None
    try:
        backend = secret_backend or KeyringBackend()
        secrets = SecretStore(backend, settings.keyring_service, redactor)
    except SecretStoreUnavailable as exc:
        log.warning("%s", exc)
        secrets = None

    audit = AuditLog(db, redactor)
    bus = EventBus()
    tasks = TaskService(db, audit, bus, redactor)
    context = AppContext(
        settings=settings, redactor=redactor, db=db, audit=audit, bus=bus,
        desktop_lock=DesktopControlLock(), tasks=tasks,
        preferences=SettingsRepository(db), secrets=secrets,
    )
    if recover_tasks:
        recovered = tasks.recover_interrupted_tasks()
        if recovered:
            log.warning("Paused %d interrupted task(s): %s", len(recovered), recovered)
    return context
