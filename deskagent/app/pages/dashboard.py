"""Dashboard: an honest overview built from the database and OS checks."""

from __future__ import annotations

import platform
from collections.abc import Callable

from PySide6.QtWidgets import QGridLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from deskagent.app.widgets import Card, StatusLabel, fill_table, make_table, page_header
from deskagent.bootstrap import AppContext
from deskagent.database.providers_repository import ProviderRepository, needs_api_key
from deskagent.database.speed_repository import SpeedRepository
from deskagent.database.telegram_repository import TelegramUserRepository
from deskagent.security.secrets import KnownSecret


class DashboardPage(QWidget):
    auto_refresh = True

    def __init__(self, ctx: AppContext, navigate: Callable[[str], None], engine=None) -> None:
        super().__init__()
        self.ctx = ctx
        self.engine = engine
        self._providers = ProviderRepository(ctx.db)
        self._speed = SpeedRepository(ctx.db)
        self._telegram = TelegramUserRepository(ctx.db)

        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(14)
        root.addWidget(page_header("Dashboard", "What DeskAgent is doing and how it is configured."))

        grid = QGridLayout()
        grid.setSpacing(14)
        root.addLayout(grid)

        # Agent
        agent = Card("Agent")
        self.agent_status = StatusLabel()
        self.session_status = StatusLabel()
        agent.body.addWidget(self.agent_status)
        agent.body.addWidget(self.session_status)
        agent.body.addStretch()
        grid.addWidget(agent, 0, 0)

        # Tasks
        tasks = Card("Tasks")
        self.task_counts = QLabel()
        self.task_counts.setObjectName("bigValue")
        self.task_detail = QLabel()
        self.task_detail.setObjectName("muted")
        self.task_detail.setWordWrap(True)
        open_tasks = QPushButton("Open task manager")
        open_tasks.clicked.connect(lambda: navigate("tasks"))
        tasks.body.addWidget(self.task_counts)
        tasks.body.addWidget(self.task_detail)
        tasks.body.addStretch()
        tasks.body.addWidget(open_tasks)
        grid.addWidget(tasks, 0, 1)

        # AI provider
        ai = Card("AI provider")
        self.ai_name = QLabel()
        self.ai_name.setObjectName("bigValue")
        self.ai_status = StatusLabel()
        open_ai = QPushButton("AI settings")
        open_ai.clicked.connect(lambda: navigate("settings"))
        ai.body.addWidget(self.ai_name)
        ai.body.addWidget(self.ai_status)
        ai.body.addStretch()
        ai.body.addWidget(open_ai)
        grid.addWidget(ai, 0, 2)

        # Speed
        speed = Card("Human-Speed")
        self.speed_name = QLabel()
        self.speed_name.setObjectName("bigValue")
        self.speed_values = QLabel()
        self.speed_values.setObjectName("muted")
        open_speed = QPushButton("Change speed")
        open_speed.clicked.connect(lambda: navigate("speed"))
        speed.body.addWidget(self.speed_name)
        speed.body.addWidget(self.speed_values)
        speed.body.addStretch()
        speed.body.addWidget(open_speed)
        grid.addWidget(speed, 1, 0)

        # Telegram
        tg = Card("Telegram")
        self.tg_users = QLabel()
        self.tg_users.setObjectName("bigValue")
        self.tg_token = StatusLabel()
        self.tg_gateway = StatusLabel("Bot connection is added in Phase 8", "neutral")
        open_tg = QPushButton("Telegram settings")
        open_tg.clicked.connect(lambda: navigate("telegram"))
        tg.body.addWidget(self.tg_users)
        tg.body.addWidget(self.tg_token)
        tg.body.addWidget(self.tg_gateway)
        tg.body.addStretch()
        tg.body.addWidget(open_tg)
        grid.addWidget(tg, 1, 1)

        # Computer
        pc = Card("Computer")
        self.pc_os = QLabel(f"{platform.system()} {platform.release()}")
        self.pc_os.setObjectName("bigValue")
        self.pc_vault = StatusLabel()
        self.pc_data = QLabel(str(ctx.settings.resolved_data_dir))
        self.pc_data.setObjectName("muted")
        self.pc_data.setWordWrap(True)
        pc.body.addWidget(self.pc_os)
        pc.body.addWidget(self.pc_vault)
        pc.body.addWidget(self.pc_data)
        pc.body.addStretch()
        grid.addWidget(pc, 1, 2)

        for col in range(3):
            grid.setColumnStretch(col, 1)

        recent = Card("Recent tasks")
        self.recent = make_table(["ID", "Title", "Status", "Source", "Created (UTC)"], stretch=1)
        self.recent.setMinimumHeight(180)
        recent.body.addWidget(self.recent)
        root.addWidget(recent, 1)

        self.refresh()

    def refresh(self) -> None:
        ctx = self.ctx
        with ctx.db.connection() as conn:
            counts = {r["status"]: r["n"] for r in conn.execute(
                "SELECT status, COUNT(*) AS n FROM tasks GROUP BY status")}
            done_today = conn.execute(
                "SELECT COUNT(*) FROM tasks WHERE status = 'completed' "
                "AND finished_at >= strftime('%Y-%m-%dT00:00:00.000Z', 'now')").fetchone()[0]
        active = sum(counts.get(s, 0) for s in ("planning", "running", "recovering"))
        waiting = counts.get("waiting_for_approval", 0)

        if self.engine is not None and getattr(self.engine, "paused", False):
            self.agent_status.set_status(f"Paused: {self.engine.pause_reason}. Resume in the sidebar.", "warning")
        elif self.engine is not None and self.engine.running:
            current = self.engine.current_task
            self.agent_status.set_status(
                f"Engine running · working on task {current}" if current else "Engine running · idle",
                "success")
        else:
            self.agent_status.set_status("Engine stopped", "danger" if self.engine else "neutral")
        self.session_status.set_status("No work session (scheduling is added in Phase 9)", "neutral")

        self.task_counts.setText(f"{counts.get('queued', 0)} queued · {active} active")
        self.task_detail.setText(
            f"{waiting} waiting for approval · {counts.get('paused', 0)} paused · "
            f"{counts.get('failed', 0)} failed · {done_today} completed today")

        provider = self._providers.default()
        if provider is None:
            self.ai_name.setText("None configured")
            self.ai_status.set_status("Add a provider in Settings → AI providers", "warning")
        else:
            model = provider.default_model or "no model chosen"
            self.ai_name.setText(provider.name)
            if not needs_api_key(provider):
                self.ai_status.set_status(f"Local model · {model}", "success")
            elif ctx.secrets is not None and ctx.secrets.has(provider.secret_name):
                tone = "success" if provider.default_model else "warning"
                self.ai_status.set_status(f"Key saved · {model}", tone)
            else:
                self.ai_status.set_status(f"API key missing · {model}", "danger")

        profile = self._speed.active()
        self.speed_name.setText(profile.display_name)
        m, t, p = profile.values
        self.speed_values.setText(f"Mouse {m}% · Typing variation {t}% · Pauses {p}%")

        n_users = len(self._telegram.authorised_ids())
        self.tg_users.setText(f"{n_users} authorised account{'s' if n_users != 1 else ''}")
        if ctx.secrets is not None and ctx.secrets.has(KnownSecret.TELEGRAM_BOT_TOKEN):
            self.tg_token.set_status("Bot token saved", "success")
        else:
            self.tg_token.set_status("No bot token yet", "warning")

        if ctx.secrets is not None:
            self.pc_vault.set_status("Credential Manager available", "success")
        else:
            self.pc_vault.set_status("No secure credential store", "danger")

        tasks = ctx.tasks.list_tasks(limit=8)
        fill_table(self.recent,
                   [[t.id, t.title, t.status.value.replace("_", " "), t.source, t.created_at[:19]]
                    for t in tasks],
                   [t.id for t in tasks])
