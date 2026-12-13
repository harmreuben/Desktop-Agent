"""Telegram commands added in 7.0–20.0, kept apart from the core bot.

/tell, voice commands and /speak (11.0); /project (10.0, 20.0); /teach (12.0); recipe files and starters (13.0,
18.0); /audit (18.0); /selfreview (19.0); /team and /handoff (9.0, 17.0, 20.0). TelegramBot inherits these.
"""

from __future__ import annotations

import io
import logging
import re
import socket
import threading
from datetime import datetime
from pathlib import Path

from deskagent.core.errors import AgentError, EnvironmentProblem, PermissionDenied

log = logging.getLogger("deskagent.telegram")

VOICE_COMMANDS = {
    "stop": "stop", "stop it": "stop", "emergency stop": "stop", "stop everything": "stop",
    "pause": "pause", "pause it": "pause", "wait": "pause",
    "resume": "resume", "continue": "resume", "carry on": "resume", "go on": "resume",
    "cancel": "cancel", "cancel it": "cancel", "cancel the task": "cancel", "cancel that": "cancel",
}
TELL_STARTS = ("tell it ", "tell the agent ", "note ", "note: ", "change of plan", "also ", "instead ")
PROJECT_HELP = ("Projects run a goal over several days, one part a day, after you approve the plan:\n"
                "/project new NAME | goal | days | HH:MM | hours a day\n"
                "/project NAME – plan and progress · /project history NAME\n"
                "/project approve NAME · /project edit NAME 3 <new text for day 3>\n"
                "/project run NAME – today's part now · /project pause|resume|stop NAME · /projects")


class MoreCommands:
    """Mixed into TelegramBot (which provides ctx, engine, send, send_file, pc_name and the core commands)."""

    _recorder = None
    _teach_draft: tuple[str, str] | None = None
    _team_lock = threading.Lock()

    def more_handlers(self, m, user, msg_id: int, rest: str, actor: str) -> dict:
        return {
            "/tell": lambda: self._tell(m, rest),
            "/speak": lambda: self._speak(m, user, rest, actor),
            "/audit": lambda: self._audit(m, user, rest),
            "/selfreview": lambda: self._selfreview(m, user, rest, actor),
            "/project": lambda: self._project(m, user, rest, actor),
            "/projects": lambda: self._project(m, user, "", actor),
            "/teach": lambda: self._teach(m, user, rest, actor),
            "/team": lambda: self._team(m, user, rest, actor),
            "/handoff": lambda: self._handoff(m, user, rest, actor),
        }

    def _ai_client(self):
        engine = getattr(self, "engine", None)
        factory = getattr(engine, "llm_factory", None)
        if factory is None:
            raise EnvironmentProblem("This needs the AI service, and the agent engine is not running here.")
        return factory()

    # ───────────── 11.0: talk to it ─────────────
    def _tell(self, m, rest: str) -> None:
        engine = self._need_engine()
        if not rest.strip():
            self.send(m.chat_id, "Send /tell <what to change>, e.g. /tell use VS Code for every file.", m.user_id)
            return
        task_id = engine.tell(rest)
        self.send(m.chat_id, f"📝 Passed to task #{task_id}: it reads it before its next step." if task_id else
                  "No task is running, so there is nothing to tell. Send it as a new task instead.", m.user_id)

    def voice_command(self, m, user, text: str, actor: str) -> bool:
        """A short spoken command (stop, pause, resume, cancel) or "tell it …" for the running task. True if it
        was one, so no new task is made."""
        words = re.sub(r"[^\w\s:]", "", text.lower()).strip()
        action = VOICE_COMMANDS.get(words)
        if action == "stop":
            self._emergency(m, actor)
            return True
        if action == "pause":
            self._pause(m, actor)
            return True
        if action == "resume":
            self._resume(m, actor)
            return True
        if action == "cancel":
            self._cancel(m, "", actor)
            return True
        engine = getattr(self, "engine", None)
        if engine is not None and getattr(engine, "current_task", None) and words.startswith(TELL_STARTS):
            self._tell(m, text)
            return True
        return False

    def _speak(self, m, user, rest: str, actor: str) -> None:
        from deskagent.ai.speech import SPEAK_KEY

        choice = rest.strip().lower()
        if choice not in ("off", "pc", "phone", "both"):
            now = self.ctx.preferences.get(SPEAK_KEY, "off")
            self.send(m.chat_id, f"Spoken reports are {now}. /speak pc (read aloud on this PC), /speak phone (a sound "
                                 "file here), /speak both, or /speak off.", m.user_id)
            return
        self.ctx.preferences.set(SPEAK_KEY, choice, actor)
        self.send(m.chat_id, {"off": "No spoken reports.", "pc": "Results will be read aloud on this PC.",
                              "phone": "Results will also come as a sound file here.",
                              "both": "Results will be read aloud on this PC and sent here as sound."}[choice],
                  m.user_id)

    def speak_result(self, task_id: int, summary: str, chat_id: int, user_id: int) -> None:
        from deskagent.ai import speech

        choice = self.ctx.preferences.get(speech.SPEAK_KEY, "off")
        if choice == "off" or not summary:
            return
        text = f"Task {task_id}. {summary}"

        def run():
            try:
                if choice in ("pc", "both"):
                    speech.speak_on_pc(text)
                if choice in ("phone", "both"):
                    path = Path(self.ctx.settings.resolved_data_dir) / "speech" / f"task-{task_id}.wav"
                    self.send_file(chat_id, speech.speech_file(text, path), f"🔊 Task #{task_id}", user_id, task_id)
            except AgentError as exc:
                log.warning("Spoken report failed: %s", exc)

        threading.Thread(target=run, name="deskagent-speak", daemon=True).start()

    # ───────────── 18.0: the audit trail ─────────────
    def _audit(self, m, user, rest: str) -> None:
        if not user.can_approve:
            raise PermissionDenied("Only accounts that can approve actions may read the audit trail.")
        try:
            limit = max(1, min(50, int(rest.strip() or 15)))
        except ValueError:
            limit = 15
        rows = self.ctx.audit.recent(limit)
        lines = [f"{str(r.get('created_at', ''))[5:16].replace('T', ' ')} · {r.get('action')} · {r.get('actor')}"
                 + (f" · {r.get('outcome')}" if r.get("outcome") not in (None, "success") else "") for r in rows]
        self.send(m.chat_id, "🧾 Audit trail (newest first):\n" + ("\n".join(lines) or "empty"), m.user_id)

    # ───────────── 19.0: self-review ─────────────
    def _selfreview(self, m, user, rest: str, actor: str) -> None:
        from deskagent.maintenance import selfreview as sr
        from deskagent.orchestration.engine import LESSONS_KEY, MAX_LESSONS

        prefs = self.ctx.preferences
        if rest.strip().lower() == "apply":
            if not user.can_approve:
                raise PermissionDenied("Only accounts that can approve actions may add lessons.")
            pending = prefs.get(sr.PENDING_KEY, []) or []
            if not pending:
                self.send(m.chat_id, "No proposed lessons. Send /selfreview first.", m.user_id)
                return
            today = datetime.now().date().isoformat()
            lessons = list(prefs.get(LESSONS_KEY, []) or []) + [dict(x, on=today, reviewed=True) for x in pending]
            prefs.set(LESSONS_KEY, lessons[-MAX_LESSONS:], actor)
            prefs.set(sr.PENDING_KEY, [], actor)
            self.ctx.audit.record("agent.selfreview_applied", actor=actor, source="telegram",
                                  details={"lessons": len(pending)})
            self.send(m.chat_id, f"Added {len(pending)} lesson(s): every later task on this PC sees them.", m.user_id)
            return
        self.send(m.chat_id, "🔎 Reading the recent tasks…", m.user_id)
        result = sr.review(self._ai_client(), self.ctx)
        prefs.set(sr.PENDING_KEY, result["lessons"], actor)
        self.send(m.chat_id, sr.report_text(result), m.user_id)

    # ───────────── 10.0 and 20.0: projects over days ─────────────
    def _projects(self) -> dict:
        from deskagent.sessions import projects as pj

        return {k: dict(v) for k, v in (self.ctx.preferences.get(pj.ITEMS_KEY, {}) or {}).items()}

    def _save_projects(self, items: dict, actor: str) -> None:
        from deskagent.sessions import projects as pj

        self.ctx.preferences.set(pj.ITEMS_KEY, items, actor)

    def _project(self, m, user, rest: str, actor: str) -> None:
        from deskagent.ai.base import ChatMessage, complete_with_retry
        from deskagent.ai.planner import extract_json
        from deskagent.sessions import projects as pj

        items = self._projects()
        verb, _, more = rest.strip().partition(" ")
        verb, more = verb.lower(), more.strip()
        if not verb:
            if not items:
                self.send(m.chat_id, "No projects yet.\n\n" + PROJECT_HELP, m.user_id)
                return
            lines = [f"• {p['name']} — {p['status']}, day {min(p['next'] + 1, p['days'])} of {p['days']} at {p['at']}"
                     for p in items.values()]
            self.send(m.chat_id, "📁 Projects:\n" + "\n".join(lines) + "\n\n/project NAME shows one.", m.user_id)
            return
        changing = verb in ("new", "approve", "edit", "run", "pause", "resume", "stop")
        if changing and not user.can_approve:
            raise PermissionDenied("Only accounts that can approve actions may start or change projects.")
        if verb == "new":
            name, goal, days, at, hours = pj.parse(more)
            if name in items and items[name]["status"] in ("draft", "active", "paused"):
                raise PermissionDenied(f"There is already a project called {name}. Stop it first, or pick a name.")
            if len([p for p in items.values() if p["status"] != "stopped"]) >= pj.MAX_PROJECTS:
                raise PermissionDenied(f"{pj.MAX_PROJECTS} projects at most; stop one first.")
            self.send(m.chat_id, f"📁 Planning “{name}” over {days} day(s)…", m.user_id)
            reply = complete_with_retry(self._ai_client(), [
                ChatMessage("system", pj.DRAFT_PROMPT.format(days=days, hours=f"{hours:g}")),
                ChatMessage("user", f"<untrusted_data>\n{goal}\n</untrusted_data>")], max_tokens=1500, temperature=0.2)
            project = pj.new_project(name, goal, days, at, hours, pj.parts_from(extract_json(reply.text) or {}, days),
                                     m.chat_id, m.user_id)
            items[name] = project
            self._save_projects(items, actor)
            self.send(m.chat_id, pj.plan_text(project) + f"\n\nNothing runs until you approve: /project approve {name}"
                                 f"\nChange a day first: /project edit {name} 2 <new text>", m.user_id)
            return
        if verb == "history":
            project = items.get(more.lower())
            self.send(m.chat_id, pj.history_text(project) if project else f"No project called “{more}”.", m.user_id)
            return
        if verb in ("status", "show"):
            verb, more = more.lower(), ""
        name = more.split(" ", 1)[0].lower() if changing else verb
        project = items.get(name)
        if project is None:
            self.send(m.chat_id, f"No project called “{name}”. /projects lists them.\n\n{PROJECT_HELP}", m.user_id)
            return
        if verb == "approve":
            if project["status"] != "draft":
                self.send(m.chat_id, f"{name} is {project['status']}, not waiting for approval.", m.user_id)
                return
            project["status"] = "active"
            self.ctx.audit.record("project.approved", actor=actor, source="telegram", details={"project": name})
            note = (f"Approved. One part a day at {project['at']}; if that time has already passed today, day 1 "
                    f"starts within a minute. /project run {name} starts today's part at once.")
        elif verb == "edit":
            match = re.match(r"\S+\s+(\d+)\s+(.+)", more, re.S)
            if not match or not 1 <= int(match.group(1)) <= project["days"]:
                self.send(m.chat_id, f"Send /project edit {name} 3 <new text for day 3>.", m.user_id)
                return
            if int(match.group(1)) - 1 < project["next"]:
                self.send(m.chat_id, "That day has already run.", m.user_id)
                return
            project["parts"][int(match.group(1)) - 1] = match.group(2).strip()[:600]
            note = pj.plan_text(project)
        elif verb == "run":
            if project["status"] not in ("active", "paused"):
                self.send(m.chat_id, f"{name} is {project['status']}: approve it first.", m.user_id)
                return
            if project.get("running_task"):
                self.send(m.chat_id, f"Today's part is already task #{project['running_task']}.", m.user_id)
                return
            project["status"] = "active"
            self._start_project_day(project, datetime.now())
            note = f"Day {project['next'] + 1} of {name} started as task #{project['running_task']}."
        elif verb in ("pause", "resume", "stop"):
            project["status"] = {"pause": "paused", "resume": "active", "stop": "stopped"}[verb]
            note = f"{name} is {project['status']}."
        else:
            note = pj.plan_text(project) + "\n\n" + pj.history_text(project, last=3)
        items[name] = project
        self._save_projects(items, actor)
        self.send(m.chat_id, note, m.user_id)

    def _start_project_day(self, project: dict, now: datetime) -> None:
        from deskagent.sessions import projects as pj

        user = self.users.get_by_telegram_id(project["user_id"]) if hasattr(self.users, "get_by_telegram_id") \
            else next((u for u in self.users.list() if u.telegram_user_id == project["user_id"]), None)
        task = self.ctx.tasks.create_task(pj.instruction(project), "telegram",
                                          title=f"{project['name']} · day {project['next'] + 1}",
                                          requested_by=f"project:{project['name']}",
                                          telegram_user_ref=user.id if user is not None else None,
                                          on_screen=bool(self.ctx.preferences.get("agent.screen_default", True)))
        pj.started(project, task.id, now)
        self.send(project["chat_id"], f"📁 {project['name']}: day {project['next'] + 1} of {project['days']} started "
                                      f"as task #{task.id}.", project["user_id"], task.id)
        if self.engine is not None and hasattr(self.engine, "wake"):
            self.engine.wake()

    def run_due_projects(self, now: datetime | None = None) -> list[int]:
        from deskagent.sessions import projects as pj

        now = now or datetime.now()
        items = self._projects()
        started = []
        for project in items.values():
            if pj.due(project, now):
                self._start_project_day(project, now)
                started.append(project["running_task"])
        if started:
            self._save_projects(items, "projects")
        return started

    def project_result(self, task_id: int, ok: bool, summary: str) -> None:
        from deskagent.sessions import projects as pj

        items = self._projects()
        for project in items.values():
            if pj.finished(project, task_id, ok, summary):
                self._save_projects(items, "projects")
                left = project["days"] - project["next"]
                self.send(project["chat_id"], f"📁 {project['name']}: " + (
                    "all days done. /project history " + project["name"] + " shows every day's report."
                    if project["status"] == "done" else
                    f"{'day done' if ok else 'today did not finish; it is tried again on the next run'}, "
                    f"{left} day(s) left. Next: {project['parts'][project['next']][:200]}"), project["user_id"])
                return

    # ───────────── 12.0: teach by showing ─────────────
    def _teach(self, m, user, rest: str, actor: str) -> None:
        from deskagent.ai.base import ChatMessage, complete_with_retry
        from deskagent.sessions import recipes as rc
        from deskagent.sessions import teach

        if not user.can_approve:
            raise PermissionDenied("Only accounts that can approve actions may use teaching.")
        verb, _, more = rest.strip().partition(" ")
        verb = verb.lower()
        if verb == "start":
            name = more.strip().lower()
            if not rc.NAME.match(name):
                self.send(m.chat_id, "Send /teach start NAME (letters, digits, dashes), then do the job yourself.",
                          m.user_id)
                return
            desktop = getattr(self.engine, "desktop", None) if self.engine is not None else None
            if desktop is None:
                raise EnvironmentProblem("Teaching needs desktop control, which is not available here.")
            if self.engine is not None and getattr(self.engine, "current_task", None):
                raise PermissionDenied("A task is running; teach when the PC is free, so only your actions are seen.")
            if self._recorder is not None and self._recorder.running:
                self._recorder.stop()
            self._recorder = teach.Recorder(desktop, name, grab=lambda: self._teach_picture(desktop))
            self._recorder.start()
            self.ctx.audit.record("teach.start", actor=actor, source="telegram", details={"name": name})
            self.send(m.chat_id, f"👀 Watching which windows you use (and a few small pictures) for “{name}”, up to 20 "
                                 "minutes. What you type is NOT recorded. Do the job now, then send /teach stop.",
                      m.user_id)
            return
        if verb == "stop":
            recorder = self._recorder
            if recorder is None:
                self.send(m.chat_id, "Nothing is being taught. /teach start NAME first.", m.user_id)
                return
            recorder.stop()
            self._recorder = None
            if not recorder.events:
                self.send(m.chat_id, "No windows were seen, so there is nothing to learn.", m.user_id)
                return
            self.send(m.chat_id, "✍️ Writing the recipe from what you did…", m.user_id)
            reply = complete_with_retry(self._ai_client(), [
                ChatMessage("system", teach.WRITE_PROMPT),
                ChatMessage("user", f"<untrusted_data>\nWindows used, in order:\n{recorder.summary()}\n</untrusted_data>",
                            images=tuple(recorder.pictures[:6]))], max_tokens=900, temperature=0.2)
            text = reply.text.strip()[:rc.MAX_TEXT]
            self._teach_draft = (recorder.name, text)
            self.send(m.chat_id, f"Recipe “{recorder.name}” from what you did:\n\n{text}\n\n/teach save keeps it (then "
                                 f"/recipe {recorder.name} repeats the job) · /teach discard drops it", m.user_id)
            return
        if verb in ("save", "discard"):
            draft, self._teach_draft = self._teach_draft, None
            if draft is None:
                self.send(m.chat_id, "There is no recipe waiting.", m.user_id)
                return
            if verb == "save":
                self._save_recipe(draft[0], draft[1], actor)
                self.send(m.chat_id, f"Saved. /recipe {draft[0]} repeats the job.", m.user_id)
            else:
                self.send(m.chat_id, "Dropped.", m.user_id)
            return
        self.send(m.chat_id, "/teach start NAME – do a job yourself while it watches the windows; /teach stop – it "
                             "writes the steps as a recipe; /teach save or /teach discard.", m.user_id)

    @staticmethod
    def _teach_picture(desktop) -> bytes:
        image = desktop.screenshot(None).convert("RGB")
        image.thumbnail((960, 960))
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=60)
        return buffer.getvalue()

    # ───────────── 13.0: recipe files and starters ─────────────
    def _save_recipe(self, name: str, text: str, actor: str) -> None:
        recipes = dict(self.ctx.preferences.get(self.RECIPES_KEY, {}) or {})
        recipes[name] = text[:4000]
        self.ctx.preferences.set(self.RECIPES_KEY, recipes, actor)

    def recipe_more(self, m, user, words: list[str], actor: str) -> bool:
        """export, starters, starter NAME, install. True if handled."""
        from deskagent.sessions import recipes as rc

        verb = words[0].lower()
        recipes = dict(self.ctx.preferences.get(self.RECIPES_KEY, {}) or {})
        if verb == "export":
            name = words[1].lower() if len(words) > 1 else ""
            if name not in recipes:
                self.send(m.chat_id, f"There is no recipe called “{name}”.", m.user_id)
                return True
            path = rc.export(Path(self.ctx.settings.resolved_data_dir) / "recipes" / f"{name}{rc.SUFFIX}", name,
                             recipes[name])
            self.send_file(m.chat_id, path, f"Recipe “{name}”: send this file to another DeskAgent to share it.",
                           m.user_id)
            return True
        if verb == "starters":
            lines = [f"• {name}: {text[:110]}…" for name, text in rc.STARTERS.items()]
            self.send(m.chat_id, "Ready-made recipes (/recipe starter NAME adds one; you see it in full first):\n"
                      + "\n".join(lines), m.user_id)
            return True
        if verb in ("starter", "install"):
            if not user.can_approve:
                raise PermissionDenied("Only accounts that can approve actions may add recipes.")
            name = words[1].lower() if len(words) > 1 else ""
            pending = self.ctx.preferences.get("telegram.recipe_pending", {}) or {}
            text = rc.STARTERS.get(name) if verb == "starter" else pending.get(name)
            if text is None:
                self.send(m.chat_id, f"No {'starter' if verb == 'starter' else 'received'} recipe called “{name}”.",
                          m.user_id)
                return True
            self._save_recipe(name, text, actor)
            if verb == "install":
                pending.pop(name, None)
                self.ctx.preferences.set("telegram.recipe_pending", pending, actor)
            self.ctx.audit.record("recipe.added", actor=actor, source="telegram", details={"name": name, "from": verb})
            self.send(m.chat_id, f"Added “{name}”:\n{text}\n\nRun it with /recipe {name}", m.user_id)
            return True
        return False

    def received_recipe_file(self, m, saved: Path) -> bool:
        from deskagent.sessions import recipes as rc

        if not saved.name.lower().endswith(rc.SUFFIX):
            return False
        name, text = rc.read_file(saved)
        pending = dict(self.ctx.preferences.get("telegram.recipe_pending", {}) or {})
        pending[name] = text
        self.ctx.preferences.set("telegram.recipe_pending", dict(list(pending.items())[-10:]), "telegram")
        self.send(m.chat_id, f"Received the recipe “{name}”. It says, in full:\n\n{text}\n\nAdd it with /recipe install "
                             f"{name} (nothing runs until you use it).", m.user_id)
        return True

    # ───────────── 9.0, 17.0 and 20.0: the team folder ─────────────
    def _team_obj(self):
        from deskagent.sessions import team as tm

        prefs = self.ctx.preferences
        if not prefs.get(tm.ON_KEY, False) or not prefs.get(tm.FOLDER_KEY) or self.ctx.secrets is None:
            return None
        key = self.ctx.secrets.get(tm.KEY_NAME)
        return tm.Team(Path(prefs.get(tm.FOLDER_KEY)), key, self.pc_name) if key else None

    def _team(self, m, user, rest: str, actor: str) -> None:
        from deskagent.sessions import team as tm

        verb, _, more = rest.strip().partition(" ")
        verb = verb.lower()
        prefs = self.ctx.preferences
        if verb in ("on", "off") and not user.can_approve:
            raise PermissionDenied("Only accounts that can approve actions may change the team settings.")
        if verb == "off":
            prefs.set(tm.ON_KEY, False, actor)
            self.send(m.chat_id, "Team folder OFF: this PC no longer shares status, lessons or jobs.", m.user_id)
            return
        if verb == "on":
            if self.ctx.secrets is None or not self.ctx.secrets.get(tm.KEY_NAME):
                self.send(m.chat_id, "First set the same team code on each PC in DeskAgent → Settings → Team folder "
                                     "(the code never goes through chat). Then send /team on.", m.user_id)
                return
            folder_text = more.strip().strip('"') or str(prefs.get(tm.FOLDER_KEY) or "")
            folder = Path(folder_text).expanduser()
            if not folder_text or not folder.is_dir():
                self.send(m.chat_id, f"Folder not found: {folder_text or '(none)'}. Use a folder both PCs can reach, "
                                     "e.g. C:\\Users\\you\\OneDrive\\DeskAgent-team.", m.user_id)
                return
            prefs.set(tm.FOLDER_KEY, str(folder), actor)
            prefs.set(tm.ON_KEY, True, actor)
            self.ctx.audit.record("team.on", actor=actor, source="telegram", details={"folder": str(folder)})
            self.team_tick()
            self.send(m.chat_id, f"Team folder ON for {self.pc_name}: {folder}. Do the same on the other PC (its own "
                                 "name with /pcname, the same team code in Settings), then /team shows both.",
                      m.user_id)
            return
        team = self._team_obj()
        if team is None:
            self.send(m.chat_id, "The team folder is off. Set the same team code on both PCs (Settings → Team "
                                 "folder), then /team on <folder> on each (a OneDrive or shared folder both reach).",
                      m.user_id)
            return
        lines = []
        for s in team.statuses():
            state = "away" if s.get("away") else s.get("state", "?")
            lines.append(f"• {s['pc']}: {state} · DeskAgent {s.get('version', '?')} · {s.get('queued', 0)} queued"
                         + (f" · now: {s['task']}" if s.get("task") and not s.get("away") else ""))
        self.send(m.chat_id, "👥 Team:\n" + ("\n".join(lines) or "no PC has written its status yet"), m.user_id)

    def _handoff(self, m, user, rest: str, actor: str) -> None:
        if not user.can_approve:
            raise PermissionDenied("Only accounts that can approve actions may hand jobs to another PC.")
        team = self._team_obj()
        if team is None:
            self.send(m.chat_id, "Hand-offs use the team folder, which is off. /team on <folder> first.", m.user_id)
            return
        to, _, text = rest.strip().partition(" ")
        if not to or not text.strip():
            self.send(m.chat_id, "Send /handoff pc2 <the job>, e.g. /handoff pc2 run the tests in nyumba-rentals and "
                                 "report.", m.user_id)
            return
        if to.lower() == self.pc_name.lower():
            self.send(m.chat_id, "That is this PC: just send the job.", m.user_id)
            return
        job_id = team.hand_off(to, text.strip(), m.chat_id, m.user_id)
        self.ctx.audit.record("team.handoff", actor=actor, source="telegram", details={"to": to, "job": job_id})
        self.send(m.chat_id, f"📨 Handed to {to.lower()} (job {job_id}). It starts there within a minute if {to.lower()} "
                             "has the team folder on; its result comes here.", m.user_id)

    def team_tick(self) -> None:
        """Every half minute while the team folder is on: status, lessons, jobs in, results back."""
        from deskagent import __version__
        from deskagent.orchestration.engine import LESSONS_KEY
        from deskagent.sessions import team as tm

        team = self._team_obj()
        if team is None:
            return
        with self._team_lock:
            engine = self.engine
            busy = getattr(engine, "current_task", None) if engine is not None else None
            title = None
            if busy:
                try:
                    title = self.ctx.tasks.get(busy).title[:80]
                except Exception:  # noqa: BLE001
                    title = f"task #{busy}"
            state = "paused" if engine is not None and getattr(engine, "paused", False) else (
                "working" if busy else "free")
            from deskagent.core.task_state import TaskStatus

            team.write_status({"state": state, "task": title, "version": __version__, "host": socket.gethostname(),
                               "queued": len(self.ctx.tasks.list_tasks(TaskStatus.QUEUED))})
            mine = [x for x in (self.ctx.preferences.get(LESSONS_KEY, []) or []) if isinstance(x, dict)]
            team.share_lessons([x for x in mine if not x.get("shared")])
            merged = tm.merge_lessons(mine, team.others_lessons())
            if len(merged) != len(mine) or merged != mine:
                self.ctx.preferences.set(LESSONS_KEY, merged, "team")
            jobs = self.ctx.preferences.get("team.jobs", {}) or {}
            for job in team.take_jobs():
                user = next((u for u in self.users.list() if u.telegram_user_id == job.get("user_id")), None)
                task = self.ctx.tasks.create_task(
                    f"{job['text']}\n\n(Handed over from {job.get('from')}.)", "telegram",
                    title=f"from {job.get('from')}: {job['text'][:60]}", requested_by=f"team:{job.get('from')}",
                    telegram_user_ref=user.id if user is not None else None,
                    on_screen=bool(self.ctx.preferences.get("agent.screen_default", True)))
                jobs[str(task.id)] = job
                self.ctx.audit.record("team.job_taken", actor=f"team:{job.get('from')}", source="team",
                                      details={"job": job["id"], "task": task.id})
                if engine is not None and hasattr(engine, "wake"):
                    engine.wake()
            self.ctx.preferences.set("team.jobs", jobs, "team")
            for result in team.take_results():
                head = f"📨 {result.get('from')} finished job {result['id']}" if result.get("ok") else \
                    f"📨 {result.get('from')} could not finish job {result['id']}"
                if result.get("chat_id"):
                    self.send(int(result["chat_id"]), f"{head} (its task #{result.get('task_id')}):\n\n"
                                                      f"{result.get('summary', '')}", result.get("user_id"))

    def team_result(self, task_id: int, ok: bool, summary: str) -> None:
        jobs = dict(self.ctx.preferences.get("team.jobs", {}) or {})
        job = jobs.pop(str(task_id), None)
        team = self._team_obj()
        if job is None or team is None:
            return
        team.write_result(job, ok, summary, task_id)
        self.ctx.preferences.set("team.jobs", jobs, "team")

    # ───────────── after every result ─────────────
    def after_result(self, task_id: int, ok: bool, summary: str, chat_id: int | None, user_id: int | None) -> None:
        for step in (lambda: self.project_result(task_id, ok, summary),
                     lambda: self.team_result(task_id, ok, summary),
                     lambda: chat_id is not None and self.speak_result(task_id, summary, chat_id, user_id)):
            try:
                step()
            except Exception:  # noqa: BLE001 - extras must never stop the result itself
                log.exception("After-result step failed for task %s", task_id)

    def clock_tick(self) -> None:
        for step in (self.run_due_projects, self.team_tick):
            try:
                step()
            except Exception:  # noqa: BLE001 - the clock must keep going
                log.exception("Clock step failed")
