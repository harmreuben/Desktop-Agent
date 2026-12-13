"""Dashboard: an honest overview built from the database and OS checks.

20.0.2: numbers that matter on top, the current job as the hero (an inviting empty state when nothing runs), the
set-up in four compact cards, and the latest tasks with coloured status.
"""

from __future__ import annotations

import platform
import time
from collections.abc import Callable
from datetime import datetime, timezone

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QListWidget, QProgressBar, QPushButton, QScrollArea, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from deskagent.app.icons import pixmap
from deskagent.app.theme import current_colors
from deskagent.app.widgets import Card, StatusLabel, Tile, fill_table, make_table, page_header
from deskagent.bootstrap import AppContext
from deskagent.database.providers_repository import ProviderRepository, needs_api_key
from deskagent.database.speed_repository import SpeedRepository
from deskagent.database.telegram_repository import TelegramUserRepository
from deskagent.security.secrets import KnownSecret

STATUS_TONE = {"completed": "success", "failed": "danger", "cancelled": "subtle", "running": "accent",
               "planning": "accent", "recovering": "warning", "queued": "muted", "paused": "warning",
               "waiting for approval": "warning"}


def _when(iso: str | None) -> str:
    """"14 Dec 15:41" in this PC's time, from the database's UTC time."""
    if not iso:
        return ""
    try:
        moment = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return moment.astimezone().strftime("%d %b %H:%M")
    except ValueError:
        return iso[:16]


class DashboardPage(QWidget):
    auto_refresh = True

    def __init__(self, ctx: AppContext, navigate: Callable[[str], None], engine=None) -> None:
        super().__init__()
        self.ctx = ctx
        self.engine = engine
        self.navigate = navigate
        self._providers = ProviderRepository(ctx.db)
        self._speed = SpeedRepository(ctx.db)
        self._telegram = TelegramUserRepository(ctx.db)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        scroll.setWidget(content)
        outer.addWidget(scroll)
        root = QVBoxLayout(content)
        root.setContentsMargins(36, 30, 36, 30)
        root.setSpacing(18)

        head = QHBoxLayout()
        head.addWidget(page_header("Dashboard", datetime.now().strftime("%A %d %B") + " · what DeskAgent is doing "
                                                                                       "and how it is set up"), 1)
        self.agent_status = StatusLabel()
        self.agent_status.setObjectName("pill")
        self.agent_status.setWordWrap(False)
        head.addWidget(self.agent_status, 0, Qt.AlignmentFlag.AlignTop)
        root.addLayout(head)
        self.session_status = StatusLabel("Work sessions and breaks: see the Sessions page", "neutral")
        self.session_status.hide()

        # ── the numbers ──
        tiles = QHBoxLayout()
        tiles.setSpacing(14)
        self.kpi_done = Tile("Completed today")
        self.kpi_queue = Tile("In the queue")
        self.kpi_waiting = Tile("Waiting for your yes")
        self.kpi_failed = Tile("Did not finish · 7 days")
        for tile in (self.kpi_done, self.kpi_queue, self.kpi_waiting, self.kpi_failed):
            tiles.addWidget(tile, 1)
        root.addLayout(tiles)
        self.task_counts = self.kpi_queue.note  # kept for older code: "N queued · N active"
        self.task_detail = self.kpi_failed.note

        # ── the current job ──
        hero = QFrame()
        hero.setObjectName("hero")
        hero_layout = QVBoxLayout(hero)
        hero_layout.setContentsMargins(26, 22, 26, 22)
        hero_layout.setSpacing(10)
        self.job_eyebrow = QLabel("CURRENT JOB")
        self.job_eyebrow.setObjectName("eyebrow")
        title_row = QHBoxLayout()
        title_row.setSpacing(14)
        self.job_icon = QLabel()
        self.job_icon.setObjectName("iconBubble")
        self.job_icon.setFixedSize(46, 46)
        self.job_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_col = QVBoxLayout()
        title_col.setSpacing(3)
        self.job_title = QLabel("Nothing running")
        self.job_title.setObjectName("bigValue")
        self.job_title.setWordWrap(True)
        self.job_time = QLabel()
        self.job_time.setObjectName("muted")
        title_col.addWidget(self.job_eyebrow)
        title_col.addWidget(self.job_title)
        title_col.addWidget(self.job_time)
        title_row.addWidget(self.job_icon, 0, Qt.AlignmentFlag.AlignTop)
        title_row.addLayout(title_col, 1)
        self.idle_actions = QWidget()
        actions = QHBoxLayout(self.idle_actions)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        new_task = QPushButton("New task")
        new_task.setObjectName("primary")
        new_task.clicked.connect(lambda: navigate("chat"))
        self.selftest_btn = QPushButton("Run the self-test")
        self.selftest_btn.setToolTip("About 5 minutes, no AI: Notepad, VS Code, the terminal and Excel are each "
                                     "checked on this PC.")
        self.selftest_btn.clicked.connect(self._run_selftest)
        actions.addWidget(self.selftest_btn)
        actions.addWidget(new_task)
        title_row.addWidget(self.idle_actions, 0, Qt.AlignmentFlag.AlignTop)
        hero_layout.addLayout(title_row)
        self.job_progress = QProgressBar()
        self.job_progress.setRange(0, 100)
        self.job_progress.setTextVisible(False)
        hero_layout.addWidget(self.job_progress)
        self.job_detail = QWidget()
        detail = QHBoxLayout(self.job_detail)
        detail.setContentsMargins(0, 6, 0, 0)
        detail.setSpacing(22)
        steps_col = QVBoxLayout()
        steps_head = QLabel("LATEST STEPS")
        steps_head.setObjectName("cardTitle")
        self.job_steps = QListWidget()
        self.job_steps.setMinimumHeight(150)
        self.job_steps.setMaximumHeight(200)
        self.job_steps.setStyleSheet("QListWidget { background: transparent; border: none; }")
        steps_col.addWidget(steps_head)
        steps_col.addWidget(self.job_steps)
        fix_col = QVBoxLayout()
        fix_head = QLabel("FIX-LATER LIST")
        fix_head.setObjectName("cardTitle")
        self.job_problems = QLabel()
        self.job_problems.setObjectName("muted")
        self.job_problems.setWordWrap(True)
        self.job_problems.setAlignment(Qt.AlignmentFlag.AlignTop)
        fix_col.addWidget(fix_head)
        fix_col.addWidget(self.job_problems, 1)
        detail.addLayout(steps_col, 3)
        detail.addLayout(fix_col, 2)
        hero_layout.addWidget(self.job_detail)
        root.addWidget(hero)

        # ── the set-up ──
        grid = QGridLayout()
        grid.setSpacing(14)
        root.addLayout(grid)

        def card(title: str, icon_name: str, button: str | None, target: str | None):
            box = Card(title, icon=icon_name)
            box.link = None
            if button:
                go = QPushButton(button + "  →")
                go.setObjectName("ghost")
                go.setAccessibleName(button)
                go.clicked.connect(lambda: navigate(target))
                box.link = go
            return box

        def finish(box) -> None:
            box.body.addStretch()
            if box.link is not None:
                box.body.addWidget(box.link, 0, Qt.AlignmentFlag.AlignLeft)

        ai = card("AI provider", "spark", "AI settings", "settings")
        self.ai_name = QLabel()
        self.ai_name.setObjectName("bigValue")
        self.ai_status = StatusLabel()
        ai.body.addWidget(self.ai_name)
        ai.body.addWidget(self.ai_status)
        finish(ai)
        grid.addWidget(ai, 0, 0)

        speed = card("Human-Speed", "gauge", "Change speed", "speed")
        self.speed_name = QLabel()
        self.speed_name.setObjectName("bigValue")
        self.speed_values = QLabel()
        self.speed_values.setObjectName("muted")
        self.speed_values.setWordWrap(True)
        speed.body.addWidget(self.speed_name)
        speed.body.addWidget(self.speed_values)
        finish(speed)
        grid.addWidget(speed, 0, 1)

        tg = card("Telegram", "send", "Telegram settings", "telegram")
        self.tg_users = QLabel()
        self.tg_users.setObjectName("bigValue")
        self.tg_token = StatusLabel()
        self.tg_gateway = StatusLabel("The connection itself is shown on the Telegram page", "neutral")
        self.tg_gateway.hide()
        tg.body.addWidget(self.tg_users)
        tg.body.addWidget(self.tg_token)
        finish(tg)
        grid.addWidget(tg, 0, 2)

        pc = card("Computer", "monitor", None, None)
        self.pc_os = QLabel(f"{platform.system()} {platform.release()}")
        self.pc_os.setObjectName("bigValue")
        self.pc_vault = StatusLabel()
        self.pc_data = QLabel(str(ctx.settings.resolved_data_dir))
        self.pc_data.setObjectName("subtle")
        self.pc_data.setWordWrap(True)
        self.pc_data.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        pc.body.addWidget(self.pc_os)
        pc.body.addWidget(self.pc_vault)
        pc.body.addWidget(self.pc_data)
        finish(pc)
        grid.addWidget(pc, 0, 3)
        for col in range(4):
            grid.setColumnStretch(col, 1)

        recent = Card("Recent tasks", icon="list")
        open_tasks = QPushButton("Open task manager")
        open_tasks.setObjectName("ghost")
        open_tasks.clicked.connect(lambda: navigate("tasks"))
        recent.add_action(open_tasks)
        self.recent = make_table(["#", "Task", "Status", "From", "Created"], stretch=1)
        self.recent.setMinimumHeight(330)
        recent.body.addWidget(self.recent)
        root.addWidget(recent, 1)

        self.refresh()

    # ── actions ──
    def _run_selftest(self) -> None:
        from deskagent.ai.selftest import selftest_instruction

        task = self.ctx.tasks.create_task(selftest_instruction(), "desktop", title="DeskAgent self-test (no AI)",
                                          on_screen=True)
        if self.engine is not None and hasattr(self.engine, "wake"):
            self.engine.wake()
        self.agent_status.set_status(f"Self-test queued as task #{task.id}: hands off for about 5 minutes",
                                     "success")

    # ── refresh ──
    def refresh(self) -> None:
        ctx = self.ctx
        with ctx.db.connection() as conn:
            counts = {r["status"]: r["n"] for r in conn.execute(
                "SELECT status, COUNT(*) AS n FROM tasks GROUP BY status")}
            done_today = conn.execute(
                "SELECT COUNT(*) FROM tasks WHERE status = 'completed' "
                "AND finished_at >= strftime('%Y-%m-%dT00:00:00.000Z', 'now')").fetchone()[0]
            failed_week = conn.execute(
                "SELECT COUNT(*) FROM tasks WHERE status = 'failed' "
                "AND COALESCE(finished_at, created_at) >= strftime('%Y-%m-%dT%H:%M:%fZ', 'now', '-7 days')"
            ).fetchone()[0]
        active = sum(counts.get(s, 0) for s in ("planning", "running", "recovering"))
        waiting = counts.get("waiting_for_approval", 0)
        queued = counts.get("queued", 0)

        if self.engine is not None and getattr(self.engine, "paused", False):
            self.agent_status.set_status(f"Paused: {self.engine.pause_reason}", "warning")
        elif self.engine is not None and self.engine.running:
            current = self.engine.current_task
            self.agent_status.set_status(f"Working on task #{current}" if current else "Ready · idle", "success")
        else:
            self.agent_status.set_status("Engine stopped", "danger" if self.engine else "neutral")

        self.kpi_done.set(done_today, f"{counts.get('completed', 0)} completed in all")
        self.kpi_queue.set(queued, f"{queued} queued · {active} active")
        self.kpi_waiting.set(waiting, "approvals open" if waiting else "nothing to approve",
                             "warning" if waiting else None)
        self.kpi_failed.set(failed_week, f"{counts.get('failed', 0)} in all · {counts.get('paused', 0)} paused",
                            "danger" if failed_week else None)
        self._refresh_job()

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

        tasks = ctx.tasks.list_tasks(limit=10)
        fill_table(self.recent,
                   [[t.id, t.title, t.status.value.replace("_", " "), t.source, _when(t.created_at)] for t in tasks],
                   [t.id for t in tasks])
        colors = current_colors()
        for row, task in enumerate(tasks):
            status = task.status.value.replace("_", " ")
            item = QTableWidgetItem(f"●  {status}")
            item.setForeground(QColor(colors.get(STATUS_TONE.get(status, "muted"), colors["muted"])))
            self.recent.setItem(row, 2, item)
            for col in (0, 3, 4):
                cell = self.recent.item(row, col)
                if cell is not None:
                    cell.setForeground(QColor(colors["muted"]))

    def _refresh_job(self) -> None:
        """The current job: its progress (for a job with a time set), its latest steps and its fix-later list."""
        colors = current_colors()
        engine = self.engine
        task_id = getattr(engine, "current_task", None) if engine is not None else None
        if not task_id:
            self.job_eyebrow.setText("CURRENT JOB")
            self.job_title.setText("Nothing running")
            self.job_time.setText("Start a task from Chat or Telegram, run a recipe, or check this PC with the "
                                  "self-test.")
            self.job_icon.setPixmap(pixmap("spark", colors["accent"], 22))
            self.job_progress.hide()
            self.job_detail.hide()
            self.idle_actions.show()
            self.job_steps.clear()
            self.job_problems.setText("")
            return
        try:
            task = self.ctx.tasks.get(task_id)
            steps = self.ctx.tasks.steps(task_id)[-12:]
        except Exception:  # noqa: BLE001 - the panel must never break the dashboard
            return
        self.idle_actions.hide()
        self.job_detail.show()
        self.job_icon.setPixmap(pixmap("play", colors["accent"], 20))
        self.job_eyebrow.setText(f"CURRENT JOB · TASK #{task.id}")
        self.job_title.setText(task.title)
        started, asked = getattr(engine, "job_started", None), getattr(engine, "job_asked", None)
        used = (time.monotonic() - started) / 60 if started else 0.0
        if asked:
            self.job_progress.show()
            self.job_progress.setValue(int(min(100, used / asked * 100)))
            self.job_time.setText(f"{used:.0f} of {asked:g} minutes · about {max(0.0, asked - used):.0f} left")
        else:
            self.job_progress.hide()
            self.job_time.setText(f"{used:.0f} minutes so far" if started else "")
        marks = {"succeeded": "✓", "failed": "✗", "running": "…", "skipped": "–", "pending": "·",
                 "waiting_for_approval": "?"}
        tones = {"succeeded": "success", "failed": "danger", "running": "accent", "waiting_for_approval": "warning"}
        self.job_steps.clear()
        for step in steps:
            self.job_steps.addItem(f"{marks.get(step['status'], '·')} {step['description']}")
            item = self.job_steps.item(self.job_steps.count() - 1)
            item.setForeground(QColor(colors.get(tones.get(step["status"], "muted"), colors["muted"])))
        if steps:
            self.job_steps.scrollToBottom()
        problems = getattr(engine, "_problems", None)
        open_items = problems.open_items() if problems is not None else []
        self.job_problems.setText("\n".join(f"#{p.number}  {p.step[:70]}" for p in open_items[:6])
                                  if open_items else "Nothing to fix later.")
