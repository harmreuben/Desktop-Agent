from __future__ import annotations

import platform

import pytest

from deskagent.bootstrap import AppContext, build_context
from deskagent.config.settings import Settings, load_settings
from deskagent.database.connection import Database
from deskagent.database.migrator import migrate
from deskagent.security.audit import AuditLog
from deskagent.security.redaction import Redactor
from deskagent.security.secrets import MemorySecretBackend


def pytest_collection_modifyitems(config, items):
    desktop_requested = "desktop" in (config.getoption("-m") or "")
    skip_desktop = pytest.mark.skip(reason="moves the real mouse and keyboard: run scripts\\run_tests.ps1 -Desktop")
    skip_windows = pytest.mark.skip(reason="needs a real Windows desktop session")
    for item in items:
        if "desktop" in item.keywords and not desktop_requested:
            item.add_marker(skip_desktop)
        elif "windows" in item.keywords and platform.system() != "Windows":
            item.add_marker(skip_windows)


@pytest.fixture(autouse=True)
def _isolate_environment(monkeypatch):
    """Tests must never pick up the developer's real DESKAGENT_* variables."""
    import os

    for key in list(os.environ):
        if key.startswith("DESKAGENT_"):
            monkeypatch.delenv(key, raising=False)


@pytest.fixture(autouse=True)
def _quick_pace_in_tests(request, monkeypatch):
    """Real tasks type 1 to 3 keys a second; tests run the same steps without waiting, so the suite stays
    quick. Tests marked ``real_pace`` keep the real timing."""
    if "real_pace" in request.keywords:
        return
    from deskagent.orchestration.engine import AgentEngine
    from deskagent.tools.desktop import INSTANT

    monkeypatch.setattr(AgentEngine, "_speed", lambda self, process=None: INSTANT)
    import deskagent.orchestration.engine as engine_module

    monkeypatch.setattr(engine_module, "AI_WAIT_MINUTES", 0)  # tests do not wait out busy AI services


@pytest.fixture(autouse=True)
def _reset_logging():
    """Drop log handlers a test configured, so later tests never write to closed streams."""
    import logging

    yield
    logger = logging.getLogger("deskagent")
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()


@pytest.fixture
def settings(tmp_path) -> Settings:
    # Never touch the real Documents folder or %LOCALAPPDATA% during tests.
    return load_settings(env_file=None, data_dir=tmp_path / "data",
                         workspace_dir=tmp_path / "workspace", environment="test")


@pytest.fixture
def db(tmp_path) -> Database:
    database = Database(tmp_path / "test.db")
    migrate(database)
    return database


@pytest.fixture
def redactor() -> Redactor:
    return Redactor()


@pytest.fixture
def audit(db, redactor) -> AuditLog:
    return AuditLog(db, redactor)


@pytest.fixture
def ctx(settings) -> AppContext:
    context = build_context(settings, secret_backend=MemorySecretBackend(), configure_logs=False)
    # Screen mode is on by default on Windows; tests start from background mode so they behave the same everywhere.
    context.preferences.set("agent.screen_default", False, "test")
    return context
