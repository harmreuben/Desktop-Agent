"""The Telegram bot: commands, instructions, files in and out, and notifications.

Security rules
* Only private chats with authorised accounts (Settings → Telegram) are served. Everyone else gets one
  short "not authorised" reply per hour, with their ID so you can add them, and is logged.
* At most RATE_LIMIT messages per minute per account.
* Resuming control after an emergency stop needs the approval PIN; the PIN message is deleted.
* Every message in and out is logged (redacted) and kept for the retention period.
"""

from __future__ import annotations

import sys

import hmac
import logging
import queue
import re
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from deskagent.core.errors import AgentError, EnvironmentProblem, PermissionDenied, TransientError
from deskagent.core.task_state import TERMINAL, TaskStatus
from deskagent.database.telegram_repository import TelegramUserRepository
from deskagent.security.secrets import KnownSecret
from deskagent.telegram.more import MoreCommands

log = logging.getLogger("deskagent.telegram")

RATE_LIMIT = 20                 # messages per minute per account
UNKNOWN_REPLY_EVERY = 3600      # seconds between replies to the same unknown sender
STALE_SECONDS = 600             # ignore messages older than this when the bot starts
SPLIT_AT = 3500                 # Telegram cuts a message over 4096 characters into parts and sends them a moment apart
SPLIT_WAIT = 3.0                # seconds to wait for the next part of a long message before starting the task
SENDABLE = {".xlsx", ".xlsm", ".csv", ".docx", ".pptx", ".pdf", ".png", ".jpg", ".txt", ".md", ".zip"}
MAX_RESULT_FILES = 5
ENABLED_KEY = "telegram.enabled"
ACTOR_PREFIX = "telegram"

WATCH_EVERY = 30.0    # seconds between /watch pictures
WATCH_DEFAULT = 2     # minutes
WATCH_LONGEST = 30
MAX_RECIPES = 40
RECIPE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")

HELP = """DeskAgent commands
Send any message to give the agent a task, e.g. “Analyse sales.xlsx in my Documents and make a report”.

/status – what the agent is doing (version, AI model, screen mode, last task)
/screenmode on|off – do every task on screen with the visible cursor (on by default)
/screenshot – a picture of the screen right now
/screenshots on|off – also send a picture of the screen when an on-screen task ends
/tasks – recent tasks
/task 12 – details of task 12
/files 12 – send the files task 12 created
/cancel 12 – cancel task 12 (/cancel alone: the current task)
/screen <text> – do it on screen with the mouse and keyboard, like a person
/plan <text> – only make a plan, change nothing
/review <text> – only inspect and report, change nothing
/pause and /resume – pause or continue the agent
/takeover and /giveback – take the mouse and keyboard yourself, then hand them back
/continue N or /discard N – after a restart, go on with an interrupted task or drop it
/progress N – a progress message every N minutes while a task runs (0 = off)
/demo – a 2-minute visible test of the mouse and keyboard that needs no AI
/selftest – check Notepad, VS Code, the terminal and Excel one by one (no AI)
/check – a 30-minute test project: run it after each update
/paste on|off – paste code files in VS Code · /autodiag on|off – diagnostics after problems
/watch [minutes] – a picture of the screen every half minute (default 2, up to 30); /watch off
/recipe save NAME <job> – save a job; /recipe NAME runs it; /recipes; /recipe remove NAME
/save NAME [task#] – save your latest task (or task #) as a project; /saved lists them
/lineup add NAME… · /lineup start · /lineup stop – saved projects run one after another
/schedule add daily 21:00 lineup – start the line-up at a time (or: … project NAME)
/recipe starters – ready-made recipes; /recipe export NAME – as a file
/tell <text> – tell the running task something; voice notes saying stop, pause, resume or cancel work too
/speak pc|phone|both|off – results read aloud on this PC and/or sent as sound
/project new NAME | goal | days | HH:MM | hours – a goal over several days, one part a day; /projects
/teach start NAME – do a job while it watches; /teach stop writes it as a recipe
/team on <folder> – share status, lessons and jobs with your other PC; /team – all PCs
/handoff pc2 <job> – give a job to another PC (needs /team); its result comes here
/selfreview – it reviews its recent failures and proposes lessons; /audit – latest actions
/ai – your AI services; /ai default NAME, /ai backup NAME, /ai nobackup NAME, /ai test [NAME], /ai tokens N
/failshots on|off – a picture of the screen when a task fails (on by default)
/diagnostics – a report to send for help (no keys or passwords inside)
/schedule – jobs on a timetable (off until /schedule on); /schedule add every monday 08:00 <task>
/pcname pc2 – name this PC; /pcs – which PCs are there and what they are doing
/usehere – (in a group with both PCs' bots) let this PC work there; then /pc1 … or /pc2 …
/update – check GitHub for a newer version; /update now installs it; /update delay 24 – wait 24 h after a release
/stop – EMERGENCY STOP: the agent lets go of mouse and keyboard and cancels its tasks
/resume_control <PIN> – take back control after an emergency stop (needs your approval PIN)
/speed [slow|normal|human_like|fast] – show or change the pace
/session – the work session and its breaks
/break [minutes] – take a safe break now (default 15)
/endbreak – end the break and continue
/approvals – actions waiting for your yes or no
/approve 12 [PIN] and /reject 12 – answer approval 12 (payments and security changes need your PIN)
/remember <text> – something the agent should remember
/memories – what it remembers
/forget 12 – delete memory 12
/help – this list

Send a file (up to 20 MB) to save it in DeskAgent's Telegram inbox; add a caption to say what to do with it."""


@dataclass(frozen=True)
class Incoming:
    chat_id: int
    user_id: int
    username: str | None
    name: str
    text: str
    kind: str              # text | command | document | photo | voice | other
    message_id: int | None
    date: int
    document: dict | None = None
    chat_type: str = "private"      # private | group | supergroup (4.1: both PCs in one group)
    reply_to_bot: int | None = None  # the bot whose message this replies to, if any


def parse_message(update: dict) -> Incoming | None:
    msg = update.get("message")
    if not isinstance(msg, dict) or "from" not in msg or "chat" not in msg:
        return None
    sender, chat = msg["from"], msg["chat"]
    if chat.get("type") not in ("private", "group", "supergroup") or sender.get("is_bot"):
        return Incoming(chat.get("id", 0), sender.get("id", 0), sender.get("username"), "", "", "other",
                        msg.get("message_id"), msg.get("date", 0))
    name = " ".join(x for x in (sender.get("first_name"), sender.get("last_name")) if x) or "there"
    text = (msg.get("text") or msg.get("caption") or "").strip()
    document = None
    if "document" in msg:
        kind, document = "document", msg["document"]
    elif "photo" in msg and msg["photo"]:
        kind = "photo"
        biggest = msg["photo"][-1]
        document = {"file_id": biggest["file_id"], "file_name": f"photo-{msg.get('message_id', 0)}.jpg",
                    "file_size": biggest.get("file_size", 0)}
    elif "voice" in msg or "audio" in msg or "video_note" in msg:
        kind = "voice"
        sound = msg.get("voice") or msg.get("audio") or msg.get("video_note") or {}
        document = {"file_id": sound.get("file_id"), "file_name": f"voice-{msg.get('message_id', 0)}.ogg",
                    "file_size": sound.get("file_size", 0), "duration": sound.get("duration", 0),
                    "mime_type": sound.get("mime_type") or ("video/mp4" if "video_note" in msg else "audio/ogg")}
    elif text.startswith("/"):
        kind = "command"
    elif text:
        kind = "text"
    else:
        kind = "other"
    replied = msg.get("reply_to_message") or {}
    replied_from = replied.get("from") or {}
    return Incoming(chat["id"], sender["id"], sender.get("username"), name, text, kind,
                    msg.get("message_id"), msg.get("date", 0), document, chat.get("type", "private"),
                    replied_from.get("id") if replied_from.get("is_bot") else None)


def safe_name(name: str) -> str:
    stem = re.sub(r"[^\w.\- ]+", "_", Path(name or "file").name).strip(" .")[:80]
    return stem or "file"


@dataclass
class _HeldMessage:
    """The first part(s) of a long message, kept for a moment in case Telegram sends the rest (task #63 and #64:
    one 5,000-character prompt became two tasks, the second starting in the middle of the prompt)."""
    m: Any
    user: Any
    msg_id: int
    text: str
    mode: str
    parts: int
    timer: Any = None


class TelegramBot(MoreCommands):
    def __init__(self, ctx, api, engine=None, *, background: bool = True) -> None:
        self.ctx = ctx
        self.api = api
        self.engine = engine
        self.sessions = None  # SessionManager, set by TelegramService
        self.background = background
        self.users = TelegramUserRepository(ctx.db)
        self.status = "stopped"
        self.bot_name: str | None = None
        self.bot_id: int | None = None
        self.inbox = ctx.settings.resolved_workspace_dir / "Telegram inbox"
        self._offset: int | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._sender: threading.Thread | None = None
        self._outbox: queue.Queue = queue.Queue()
        self._recent: dict[int, deque] = defaultdict(deque)
        self._unknown_replied: dict[int, float] = {}
        self._started_at = time.time()
        self._subscribed = False
        self.split_wait = SPLIT_WAIT
        self._held: dict[tuple[int, int], _HeldMessage] = {}
        self._held_lock = threading.Lock()
        self._watch_stop: threading.Event | None = None  # /watch: pictures of the screen for a while (16.0)
        self.watch_every = WATCH_EVERY

    # ───────────── life cycle ─────────────
    def check(self) -> dict:
        me = self.api.get_me()
        self.bot_name = me.get("username")
        self.bot_id = me.get("id")
        return me

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._subscribe()
        self._started_at = time.time()
        self._thread = threading.Thread(target=self._poll_loop, name="deskagent-telegram", daemon=True)
        self._sender = threading.Thread(target=self._send_loop, name="deskagent-telegram-send", daemon=True)
        self._thread.start()
        self._sender.start()
        self._clock = threading.Thread(target=self._schedule_loop, name="deskagent-schedules", daemon=True)
        self._clock.start()  # does nothing while schedules are off (the default)
        self.ctx.audit.record("telegram.started", actor="system", source="telegram")
        self.notify_interrupted()

    def notify_approvers(self, text: str) -> None:
        """A message for every account that can approve and has used the bot (updates, restarts)."""
        for user in self.users.list():
            if user.is_authorised and user.can_approve and user.last_seen_at:
                try:
                    self.api.send_message(user.telegram_user_id, self.ctx.redactor.redact(text))
                except AgentError as exc:
                    log.warning("Could not send a notice: %s", exc)

    def notify_interrupted(self) -> None:
        """After DeskAgent restarts, tell approvers about tasks it was in the middle of, and let them choose."""
        for task in self.ctx.tasks.interrupted():
            text = (f"⏸ {self.ctx.tasks.recovery_summary(task.id)}\n\nNothing more happens until you choose: "
                    f"/continue {task.id} or /discard {task.id}")
            for user in self.users.list():
                if user.is_authorised and user.can_approve and user.last_seen_at:
                    try:
                        self.api.send_message(user.telegram_user_id, self.ctx.redactor.redact(text))
                    except AgentError as exc:
                        log.warning("Could not send the recovery notice: %s", exc)

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._watch_stop is not None:
            self._watch_stop.set()
        self._outbox.put(None)
        for thread in (self._thread, self._sender):
            if thread is not None:
                thread.join(timeout)
        self.status = "stopped"
        self.ctx.bus.publish("telegram.status", status=self.status)

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def _set_status(self, status: str) -> None:
        if status != self.status:
            self.status = status
            self.ctx.bus.publish("telegram.status", status=status)

    def _poll_loop(self) -> None:
        delay = 2.0
        try:
            self.check()
            self.api.delete_webhook()
        except AgentError as exc:
            self._set_status(f"error: {exc}")
            log.warning("Telegram bot could not start: %s", exc)
            if isinstance(exc, PermissionDenied):
                return
        while not self._stop.is_set():
            try:
                updates = self.api.get_updates(self._offset, wait=25)
                self._set_status(f"running as @{self.bot_name}" if self.bot_name else "running")
                delay = 2.0
                for update in updates:
                    self._offset = update["update_id"] + 1
                    self.handle_update(update)
            except PermissionDenied as exc:
                self._set_status(f"error: {exc}")
                return
            except AgentError as exc:
                self._set_status(f"reconnecting: {exc}")
                self._stop.wait(delay)
                delay = min(delay * 2, 60)
            except Exception:  # noqa: BLE001  - one bad update must not stop the bot
                log.exception("Telegram update failed")
                self._stop.wait(delay)

    # ───────────── sending ─────────────
    def send(self, chat_id: int, text: str, user_id: int | None = None, task_id: int | None = None) -> None:
        self._queue(("text", chat_id, text, user_id, task_id))

    def send_file(self, chat_id: int, path: Path, caption: str = "", user_id: int | None = None,
                  task_id: int | None = None) -> None:
        self._queue(("file", chat_id, (path, caption), user_id, task_id))

    def _queue(self, item) -> None:
        if self.background and self._sender is not None and self._sender.is_alive():
            self._outbox.put(item)
        else:
            self._deliver(item)

    def _send_loop(self) -> None:
        while True:
            item = self._outbox.get()
            if item is None:
                return
            self._deliver(item)

    def _deliver(self, item) -> None:
        kind, chat_id, payload, user_id, task_id = item
        redact = self.ctx.redactor.redact
        for attempt in range(3):
            try:
                if kind == "text":
                    if chat_id < 0:  # a group: say which PC is talking
                        payload = f"[{self.pc_name}] {payload}"
                    self.api.send_message(chat_id, redact(payload))
                    logged, mtype = payload, "text"
                else:
                    path, caption = payload
                    self.api.send_document(chat_id, path, redact(caption))
                    logged, mtype = f"[file] {path.name}", "document"
                self.users.log_message(telegram_user_id=user_id or chat_id, chat_id=chat_id, direction="outbound",
                                       message_type=mtype, content=redact(logged), authorised=True,
                                       task_id=task_id)
                return
            except TransientError:
                time.sleep(2 * (attempt + 1) if self.background else 0)
            except AgentError as exc:
                log.warning("Telegram send failed: %s", exc)
                return

    # ───────────── receiving ─────────────
    def handle_update(self, update: dict) -> None:
        if "callback_query" in update:
            self._handle_button(update["callback_query"])
            return
        incoming = parse_message(update)
        if incoming is None:
            return
        if not incoming.name:
            return  # channels and other bots are ignored silently
        if incoming.chat_type != "private":
            incoming = self._for_this_pc(incoming)
            if incoming is None:
                return  # a group message for another PC, or a group this PC was not asked to use
        if incoming.date and incoming.date < self._started_at - STALE_SECONDS:
            return  # old messages waiting from while DeskAgent was closed
        user = self.users.by_telegram_id(incoming.user_id)
        allowed = user is not None and user.is_authorised and bool(incoming.name)
        shown = "[PIN hidden]" if incoming.text.lower().startswith("/resume_control") else incoming.text
        msg_id = self.users.log_message(telegram_user_id=incoming.user_id, chat_id=incoming.chat_id,
                                        direction="inbound", message_type=incoming.kind,
                                        content=self.ctx.redactor.redact(shown), authorised=allowed,
                                        user_ref=user.id if user else None)
        if not allowed:
            self._refuse(incoming)
            return
        self.users.touch(user.id, incoming.username)
        if not self._within_rate(incoming.user_id):
            self.send(incoming.chat_id, "Too many messages. Wait a minute and try again.", incoming.user_id)
            return
        try:
            self._dispatch(incoming, user, msg_id)
        except AgentError as exc:
            self.send(incoming.chat_id, f"Not done: {exc}", incoming.user_id)
        except Exception:  # noqa: BLE001
            log.exception("Telegram command failed")
            self.send(incoming.chat_id, "Something went wrong handling that. It is in DeskAgent's log.",
                      incoming.user_id)

    # ───────────── 4.1: both PCs in one group chat ─────────────
    PC_KEY, GROUPS_KEY = "telegram.pc_name", "telegram.groups"

    @property
    def pc_name(self) -> str:
        import platform

        default = re.sub(r"[^a-z0-9]", "", platform.node().lower())[:12] or "pc"
        return str(self.ctx.preferences.get(self.PC_KEY, default) or default)

    def _for_this_pc(self, m: Incoming) -> Incoming | None:
        """In a group, a PC acts only on what is meant for it: "/pc2 …" (its name), "pc2: …", a reply to one of its
        own messages, /cmd@its_bot, or "/all …"; /pcs is answered by every PC. Everything else is left to the other
        PC. A group is used only after an approver sends /usehere in it."""
        text = m.text.strip()
        name = self.pc_name.lower()
        first, _, rest = text.partition(" ")
        head = first.lower().split("@")[0]
        mentioned = "@" in first and self.bot_name and first.lower().endswith("@" + self.bot_name.lower())
        if head in (f"/{name}", f"{name}:", "/all", "all:"):
            text = rest.strip()
        elif mentioned:
            text = first.split("@")[0] + (" " + rest if rest else "")
        elif head in ("/pcs", "/usehere"):  # for every PC in the group
            text = head
        elif not (m.reply_to_bot and self.bot_id and m.reply_to_bot == self.bot_id):
            return None
        allowed = [int(g) for g in (self.ctx.preferences.get(self.GROUPS_KEY, []) or [])]
        if m.chat_id not in allowed and text.split(" ")[0].lower() not in ("/usehere", "/pcs"):
            return None
        kind = m.kind if m.kind in ("document", "photo", "voice") else ("command" if text.startswith("/") else
                                                                         "text" if text else "other")
        return Incoming(m.chat_id, m.user_id, m.username, m.name, text, kind, m.message_id, m.date, m.document,
                        m.chat_type, m.reply_to_bot)

    def _use_here(self, m: Incoming, user, actor: str) -> None:
        if m.chat_type == "private":
            self.send(m.chat_id, "Send /usehere inside the Telegram group where both PCs' bots are members.",
                      m.user_id)
            return
        if not user.can_approve:
            raise PermissionDenied("Only accounts that can approve actions may let DeskAgent use a group.")
        groups = [int(g) for g in (self.ctx.preferences.get(self.GROUPS_KEY, []) or [])]
        if m.chat_id not in groups:
            self.ctx.preferences.set(self.GROUPS_KEY, groups + [m.chat_id], actor)
        self.ctx.audit.record("telegram.group_added", actor=actor, source="telegram", details={"chat": m.chat_id})
        self.send(m.chat_id, f"This PC ({self.pc_name}) now works in this group. Start a task with /{self.pc_name} "
                             "… (or reply to my messages). Only authorised accounts can give tasks, but everyone in "
                             "this group sees the replies, screenshots and files. Approvals still come to your "
                             "private chat with each bot.", m.user_id)

    def _set_pc_name(self, m: Incoming, rest: str, actor: str) -> None:
        name = re.sub(r"[^a-z0-9]", "", rest.strip().lower())[:12]
        if not name:
            self.send(m.chat_id, f"This PC is called {self.pc_name}. Change it with /pcname pc2 (letters and digits).",
                      m.user_id)
            return
        self.ctx.preferences.set(self.PC_KEY, name, actor)
        self.send(m.chat_id, f"This PC is now called {name}: in the group, start its tasks with /{name} …", m.user_id)

    def _pcs(self, m: Incoming) -> None:
        engine = self.engine
        busy = getattr(engine, "current_task", None) if engine is not None else None
        state = f"working on task #{busy}" if busy else "free"
        if engine is not None and getattr(engine, "paused", False):
            state = "paused"
        from deskagent import __version__

        self.send(m.chat_id, f"{self.pc_name}: {state} · DeskAgent {__version__}", m.user_id)

    # ───────────── 5.0: voice notes ─────────────
    def _voice(self, m: Incoming, user, msg_id: int) -> None:
        from deskagent.ai import voice

        sound = m.document or {}
        if not sound.get("file_id"):
            self.send(m.chat_id, "That voice note could not be read. Please send it again.", m.user_id)
            return
        if int(sound.get("duration") or 0) > voice.MAX_SECONDS:
            self.send(m.chat_id, f"Voice notes up to {voice.MAX_SECONDS // 60} minutes, please.", m.user_id)
            return
        folder = Path(self.ctx.settings.resolved_data_dir) / "voice"
        path = self.api.download(sound["file_id"], folder / safe_name(sound.get("file_name") or "voice.ogg"),
                                 max_bytes=20 * 1024 * 1024)
        try:
            text = voice.transcribe(self.ctx, path.read_bytes(), str(sound.get("mime_type") or "audio/ogg"))
        finally:
            path.unlink(missing_ok=True)  # the sound is not kept
        self.ctx.audit.record("telegram.voice", actor=f"{ACTOR_PREFIX}:{m.user_id}", source="telegram",
                              details={"seconds": sound.get("duration"), "characters": len(text)})
        self.send(m.chat_id, f"🎙 I heard: “{text[:1500]}”", m.user_id)
        if self.voice_command(m, user, text, f"{ACTOR_PREFIX}:{m.user_id}"):
            return  # stop, pause, resume, cancel, or "tell it …" for the running task (11.0)
        self._create_task(m, user, msg_id, text, "auto")

    # ───────────── 4.1: scheduled jobs (off unless you switch them on) ─────────────
    def _schedule(self, m: Incoming, user, rest: str, actor: str) -> None:
        from deskagent.sessions import schedules as sch

        prefs = self.ctx.preferences
        items = list(prefs.get(sch.ITEMS_KEY, []) or [])
        word, _, more = rest.strip().partition(" ")
        word = word.lower()
        if word in ("on", "off", "add", "remove", "delete") and not user.can_approve:
            raise PermissionDenied("Only accounts that can approve actions may change scheduled jobs.")
        if word in ("on", "off"):
            prefs.set(sch.ON_KEY, word == "on", actor)
            self.ctx.audit.record("schedules." + word, actor=actor, source="telegram")
            self.send(m.chat_id, "Scheduled jobs are ON: they start by themselves at their times while DeskAgent is "
                                 "open." if word == "on" else "Scheduled jobs are OFF: nothing starts by itself.",
                      m.user_id)
            return
        if word == "add":
            when, task_text = sch.parse(more)
            if len(items) >= sch.MAX_ITEMS:
                raise PermissionDenied(f"There are already {sch.MAX_ITEMS} scheduled jobs; remove one first.")
            number = max([int(i.get("id", 0)) for i in items] + [0]) + 1
            items.append({"id": number, "when": sch.when_text(when), "text": task_text[:3000], "chat_id": m.chat_id,
                          "user_id": m.user_id, "last_run": None})
            prefs.set(sch.ITEMS_KEY, items, actor)
            off = "" if prefs.get(sch.ON_KEY, False) else " Scheduled jobs are OFF: send /schedule on to let them start."
            self.send(m.chat_id, f"Scheduled job {number}: {when.describe()}: {task_text[:200]}.{off}", m.user_id)
            return
        if word in ("remove", "delete"):
            keep = [i for i in items if str(i.get("id")) != more.strip().lstrip("#")]
            if len(keep) == len(items):
                self.send(m.chat_id, "No scheduled job with that number. /schedule lists them.", m.user_id)
                return
            prefs.set(sch.ITEMS_KEY, keep, actor)
            self.send(m.chat_id, f"Scheduled job {more.strip()} removed.", m.user_id)
            return
        state = "ON" if prefs.get(sch.ON_KEY, False) else "OFF (nothing starts by itself; /schedule on)"
        lines = []
        for item in items:
            try:
                described = sch.parse(f"{item['when']} x")[0].describe()
            except ValueError:
                described = item.get("when", "?")
            lines.append(f"{item.get('id')}. {described}: {str(item.get('text'))[:120]}")
        self.send(m.chat_id, f"Scheduled jobs: {state}\n" + ("\n".join(lines) if lines else "None yet. Add one: "
                             "/schedule add every monday 08:00 Build the weekly report"), m.user_id)

    def _schedule_loop(self) -> None:
        while not self._stop.wait(30):
            try:
                self.run_due_schedules()
            except Exception:  # noqa: BLE001 - the clock must keep going
                log.exception("Scheduled jobs check failed")
            self.clock_tick()  # approved projects and the team folder (each does nothing while off)

    def run_due_schedules(self, now=None) -> list[int]:
        """Start the jobs that are due now (only when scheduled jobs are on). Returns the new task ids."""
        from datetime import datetime

        from deskagent.sessions import schedules as sch

        prefs = self.ctx.preferences
        if not prefs.get(sch.ON_KEY, False):
            return []
        now = now or datetime.now()
        items = list(prefs.get(sch.ITEMS_KEY, []) or [])
        started = []
        for item in items:
            if not sch.due(item, now):
                continue
            item["last_run"] = now.isoformat(timespec="seconds")
            user = self.users.by_telegram_id(int(item.get("user_id", 0)))
            if user is None or not user.is_authorised:
                continue  # whoever set it up is no longer allowed: it does not run
            text = self._scheduled_text(item, user)  # 20.0.5: "lineup" and "project NAME" (saved projects)
            if text is None:
                continue
            on_screen = bool(prefs.get("agent.screen_default", sys.platform == "win32"))
            task = self.ctx.tasks.create_task(text, "telegram", requested_by=f"schedule:{item.get('id')}",
                                              telegram_user_ref=user.id, on_screen=on_screen)
            self.users.log_message(telegram_user_id=user.telegram_user_id, chat_id=int(item["chat_id"]),
                                   direction="inbound", message_type="text",
                                   content=self.ctx.redactor.redact(f"[scheduled job {item.get('id')}] {item['text']}"),
                                   authorised=True, user_ref=user.id, task_id=task.id)
            self.ctx.audit.record("schedules.run", actor=f"schedule:{item.get('id')}", source="telegram",
                                  details={"task": task.id})
            self.send(int(item["chat_id"]), f"⏰ Scheduled job {item.get('id')} started as task #{task.id}: "
                                            f"{str(item['text'])[:200]}", user.telegram_user_id, task.id)
            started.append(task.id)
        if started:
            prefs.set(sch.ITEMS_KEY, items, "schedule")
            if self.engine is not None and hasattr(self.engine, "wake"):
                self.engine.wake()
        return started

    def _scheduled_text(self, item: dict, user) -> str | None:
        """What a scheduled job runs. "lineup" starts the line-up (and makes no task of its own); "project NAME"
        runs that saved project; anything else is the task itself."""
        said = str(item["text"]).strip()
        low = said.lower().lstrip("/")
        chat = int(item["chat_id"])
        if low in ("lineup", "lineup start", "line-up"):
            _items, state = self._lineup_state()
            state["chat_id"], state["user_id"] = chat, user.telegram_user_id
            self._lineup_save(_items, state, f"schedule:{item.get('id')}")
            self.send(chat, f"⏰ Scheduled job {item.get('id')}: " + self.lineup_start(f"schedule:{item.get('id')}"),
                      user.telegram_user_id)
            return None
        match = re.fullmatch(r"(?:project|recipe)\s+([a-z0-9][a-z0-9_-]{0,39})", low)
        if match:
            text = (self.ctx.preferences.get(self.RECIPES_KEY, {}) or {}).get(match.group(1))
            if not text:
                self.send(chat, f"⏰ Scheduled job {item.get('id')}: there is no saved project called "
                                f"“{match.group(1)}”, so nothing started. /saved lists them.", user.telegram_user_id)
                return None
            return text
        return said

    def _refuse(self, incoming: Incoming) -> None:
        if not incoming.name or incoming.chat_type != "private":
            return  # strangers in a group get no answer (and nothing is done)
        last = self._unknown_replied.get(incoming.user_id, 0)
        if time.time() - last < UNKNOWN_REPLY_EVERY:
            return
        self._unknown_replied[incoming.user_id] = time.time()
        self.ctx.audit.record("telegram.refused", actor=f"{ACTOR_PREFIX}:{incoming.user_id}", source="telegram",
                              outcome="denied")
        try:  # sent directly (not logged as an authorised message)
            self.api.send_message(incoming.chat_id, f"This bot is private. Your Telegram ID is {incoming.user_id}. "
                                                    "If this is your bot, add that ID in DeskAgent → Telegram.")
        except AgentError:
            pass

    def _within_rate(self, user_id: int) -> bool:
        now = time.time()
        recent = self._recent[user_id]
        while recent and now - recent[0] > 60:
            recent.popleft()
        if len(recent) >= RATE_LIMIT:
            return False
        recent.append(now)
        return True

    # ───────────── commands ─────────────
    def _dispatch(self, m: Incoming, user, msg_id: int) -> None:
        actor = f"{ACTOR_PREFIX}:{m.user_id}"
        if m.kind == "voice":
            self._voice(m, user, msg_id)
            return
        if m.kind in ("document", "photo"):
            self._receive_file(m, user, msg_id)
            return
        if m.kind == "other":
            return
        if m.kind == "text":
            self._new_task(m, user, msg_id, m.text, "auto")
            return
        command, _, rest = m.text.partition(" ")
        command = command.split("@")[0].lower()
        rest = rest.strip()
        handler = {
            "/start": lambda: self.send(m.chat_id, f"Hello {m.name}! You are connected to DeskAgent.\n\n{HELP}",
                                        m.user_id),
            "/help": lambda: self.send(m.chat_id, HELP, m.user_id),
            "/status": lambda: self.send(m.chat_id, self.status_text(), m.user_id),
            "/tasks": lambda: self.send(m.chat_id, self.tasks_text(), m.user_id),
            "/task": lambda: self.send(m.chat_id, self.task_text(self._task_id(rest)), m.user_id),
            "/files": lambda: self._send_files(m, self._task_id(rest), all_files=True),
            "/cancel": lambda: self._cancel(m, rest, actor),
            "/plan": lambda: self._new_task(m, user, msg_id, rest, "plan"),
            "/screen": lambda: self._new_task(m, user, msg_id, rest, "screen"),
            "/screenmode": lambda: self._screen_mode(m, rest, actor),
            "/screenshot": lambda: self._screenshot(m, user, actor),
            "/screenshots": lambda: self._finish_shots(m, rest, actor),
            "/review": lambda: self._new_task(m, user, msg_id, rest, "review"),
            "/pause": lambda: self._pause(m, actor),
            "/progress": lambda: self._progress(m, rest, actor),
            "/demo": lambda: self._demo(m, user, msg_id),
            "/selftest": lambda: self._selftest(m, user, msg_id),
            "/watch": lambda: self._watch(m, user, rest, actor),
            "/recipe": lambda: self._recipe(m, user, msg_id, rest, actor),
            "/recipes": lambda: self._recipe(m, user, msg_id, "", actor),
            "/ai": lambda: self._ai(m, user, rest, actor),
            "/failshots": lambda: self._failshots(m, rest, actor),
            "/diagnostics": lambda: self._diagnostics(m, user, actor),
            "/update": lambda: self._update(m, user, rest, actor),
            "/usehere": lambda: self._use_here(m, user, actor),
            "/pcname": lambda: self._set_pc_name(m, rest, actor),
            "/pcs": lambda: self._pcs(m),
            "/schedule": lambda: self._schedule(m, user, rest, actor),
            "/continue": lambda: self._recover(m, rest, actor, True),
            "/discard": lambda: self._recover(m, rest, actor, False),
            "/takeover": lambda: (self._need_engine().take_control(actor=actor),
                                  self.send(m.chat_id, "You have control: nothing more is typed or clicked, and the "
                                            "task keeps its place. Send /giveback when you are done.", m.user_id)),
            "/giveback": lambda: (self._need_engine().give_back_control(actor=actor),
                                  self.send(m.chat_id, "Control given back: the agent continues.", m.user_id)),
            "/resume": lambda: self._resume(m, actor),
            "/stop": lambda: self._emergency(m, actor),
            "/emergency": lambda: self._emergency(m, actor),
            "/resume_control": lambda: self._resume_control(m, user, rest, actor),
            "/speed": lambda: self._speed(m, rest, actor),
            "/session": lambda: self.send(m.chat_id, self.session_text(), m.user_id),
            "/break": lambda: self._break(m, rest, actor),
            "/endbreak": lambda: self._end_break(m, actor),
            "/approvals": lambda: self.send(m.chat_id, self.approvals_text(), m.user_id),
            "/approve": lambda: self._answer_approval(m, user, rest, True, actor),
            "/reject": lambda: self._answer_approval(m, user, rest, False, actor),
            "/remember": lambda: self._remember(m, rest, actor),
            "/memories": lambda: self.send(m.chat_id, self.memories_text(), m.user_id),
            "/forget": lambda: self._forget(m, rest, actor),
        }.get(command) or self.more_handlers(m, user, msg_id, rest, actor).get(command)
        if handler is None:
            self.send(m.chat_id, f"Unknown command {command}. Send /help for the list.", m.user_id)
            return
        handler()

    def _need_engine(self):
        if self.engine is None:
            raise EnvironmentProblem("The agent engine is not running in this DeskAgent window.")
        return self.engine

    @staticmethod
    def _task_id(text: str) -> int:
        digits = text.strip().lstrip("#")
        if not digits.isdigit():
            raise PermissionDenied("Give a task number, e.g. /task 12 (see /tasks).")
        return int(digits)

    def _new_task(self, m: Incoming, user, msg_id: int, text: str, mode: str) -> None:
        """A long message arrives as several Telegram messages; join them into one task. A message near Telegram's
        limit is held for a few seconds, and whatever follows from the same person is added to it."""
        key = (m.chat_id, m.user_id)
        part_length = len(text or "")
        parts = 1
        with self._held_lock:
            held = self._held.pop(key, None)
            if held is not None:
                if held.timer is not None:
                    held.timer.cancel()
                m, user, msg_id, mode = held.m, held.user, held.msg_id, held.mode
                text = f"{held.text}\n{text}"
                parts = held.parts + 1
            if part_length >= SPLIT_AT and self.split_wait > 0:
                timer = threading.Timer(self.split_wait, self._release_held, args=(key,))
                timer.daemon = True
                self._held[key] = _HeldMessage(m, user, msg_id, text, mode, parts, timer)
                timer.start()
                return
        self._create_task(m, user, msg_id, text, mode, parts)

    def _release_held(self, key: tuple[int, int]) -> None:
        """No more parts came: start the task with what arrived."""
        with self._held_lock:
            held = self._held.pop(key, None)
        if held is None:
            return
        try:
            self._create_task(held.m, held.user, held.msg_id, held.text, held.mode, held.parts)
        except Exception:  # noqa: BLE001
            log.exception("Could not start the task from a long message")
            self.send(held.m.chat_id, "Something went wrong starting that task. It is in DeskAgent's log.",
                      held.m.user_id)

    def _create_task(self, m: Incoming, user, msg_id: int, text: str, mode: str, parts: int = 1) -> None:
        if not text:
            self.send(m.chat_id, "Say what to do after the command, e.g. /plan tidy my Downloads folder.",
                      m.user_id)
            return
        on_screen = mode == "screen" or (mode == "auto" and bool(self.ctx.preferences.get("agent.screen_default",
                                                                                            sys.platform == "win32")))
        task = self.ctx.tasks.create_task(text, "telegram", requested_by=f"{ACTOR_PREFIX}:{m.user_id}",
                                          mode="auto" if mode == "screen" else mode, telegram_user_ref=user.id,
                                          on_screen=on_screen)
        with self.ctx.db.connection() as conn:
            conn.execute("UPDATE telegram_messages SET task_id = ? WHERE id = ?", (task.id, msg_id))
        ahead = len(self.ctx.tasks.list_tasks(TaskStatus.QUEUED)) - 1
        mode_note = {"plan": " (plan only)", "review": " (review only)"}.get(mode, " (on screen)" if on_screen else "")
        wait = f" {ahead} task(s) ahead of it." if ahead > 0 else ""
        paused = " The agent is paused: send /resume to let it start." if self.engine and self.engine.paused \
            else ""
        joined = f" Your message came in {parts} parts; they are joined as one task." if parts > 1 else ""
        self.send(m.chat_id, f"Task #{task.id}{mode_note} queued.{joined}{wait}{paused} I'll message you when it "
                             "finishes.", m.user_id, task.id)
        if self.engine is not None:
            self.engine.wake()

    def _receive_file(self, m: Incoming, user, msg_id: int) -> None:
        doc = m.document or {}
        folder = self.inbox / datetime.now().strftime("%Y-%m-%d")
        name = safe_name(doc.get("file_name") or "file")
        target = folder / name
        n = 1
        while target.exists():
            target = folder / f"{Path(name).stem} ({n}){Path(name).suffix}"
            n += 1
        saved = self.api.download(doc["file_id"], target)
        if not m.text and self.received_recipe_file(m, saved):
            return  # a recipe from another DeskAgent: shown in full, added only with /recipe install
        record_task = None
        if m.text:
            instruction = f"{m.text}\n(The file I sent is saved at: {saved})"
            task = self.ctx.tasks.create_task(instruction, "telegram", requested_by=f"{ACTOR_PREFIX}:{m.user_id}",
                                              telegram_user_ref=user.id)
            record_task = task.id
            with self.ctx.db.connection() as conn:
                conn.execute("UPDATE telegram_messages SET task_id = ? WHERE id = ?", (task.id, msg_id))
            self.send(m.chat_id, f"Saved {saved.name}. Task #{task.id} queued.", m.user_id, task.id)
            if self.engine is not None:
                self.engine.wake()
        else:
            self.send(m.chat_id, f"Saved to {saved}. Send an instruction that mentions it, e.g. "
                                 f"“Summarise {saved.name}”.", m.user_id)
        if record_task is not None:
            self.ctx.tasks.record_file(record_task, saved, "upload")

    def _cancel(self, m: Incoming, rest: str, actor: str) -> None:
        engine = self._need_engine()
        task_id = self._task_id(rest) if rest else engine.current_task
        if task_id is None:
            self.send(m.chat_id, "No task is running.", m.user_id)
            return
        task = self.ctx.tasks.get(task_id)
        if task.status in TERMINAL:
            self.send(m.chat_id, f"Task #{task_id} has already finished ({task.status.value}).", m.user_id)
            return
        engine.cancel(task_id, actor=actor)
        self.send(m.chat_id, f"Cancelling task #{task_id}.", m.user_id, task_id)

    def _recover(self, m: Incoming, rest: str, actor: str, go_on: bool) -> None:
        waiting = {t.id: t for t in self.ctx.tasks.interrupted()}
        try:
            task_id = int(rest.strip().lstrip("#"))
        except ValueError:
            listed = ", ".join(f"#{i}" for i in waiting) or "none"
            self.send(m.chat_id, f"Which task? Interrupted tasks: {listed}.", m.user_id)
            return
        if task_id not in waiting:
            self.send(m.chat_id, f"Task #{task_id} is not waiting after an interruption.", m.user_id)
            return
        if go_on:
            from deskagent.orchestration import resume

            saved = resume.load(self.ctx.settings.resolved_data_dir, task_id)
            new = self.ctx.tasks.continue_interrupted(task_id, actor=actor, resume=saved)
            left = (f" with the {max(5, float(saved['asked']) - float(saved.get('minutes_used') or 0)):.0f} minutes "
                    "that were left") if saved and saved.get("asked") else ""
            self.send(m.chat_id, f"Continuing as task #{new.id}{left}: it checks what was already done first and "
                                 "keeps the fix-later list.", m.user_id, new.id)
            if self.engine is not None and hasattr(self.engine, "wake"):
                self.engine.wake()
        else:
            self.ctx.tasks.discard_interrupted(task_id, actor=actor)
            self.send(m.chat_id, f"Task #{task_id} will not be continued.", m.user_id)

    def _pause(self, m: Incoming, actor: str) -> None:
        self._need_engine().pause("paused from Telegram", actor=actor)
        self.send(m.chat_id, "Paused. Send /resume to continue.", m.user_id)

    def _resume(self, m: Incoming, actor: str) -> None:
        engine = self._need_engine()
        if engine.emergency_stopped:
            self.send(m.chat_id, "The agent is emergency-stopped. Use /resume_control <PIN>.", m.user_id)
            return
        engine.resume(actor=actor)
        self.send(m.chat_id, "Resumed.", m.user_id)

    def _emergency(self, m: Incoming, actor: str) -> None:
        self._quiet_until = time.time() + 5  # this chat gets its own reply, not the broadcast
        stopped = self._need_engine().emergency_stop(actor=actor, source="telegram")
        tasks = ", ".join(f"#{t}" for t in stopped) or "none were running"
        self.send(m.chat_id, f"EMERGENCY STOP done. The agent let go of the mouse and keyboard. Cancelled: "
                             f"{tasks}.\nTo continue later: /resume_control <PIN>", m.user_id)

    def _resume_control(self, m: Incoming, user, pin: str, actor: str) -> None:
        if m.message_id is not None:
            self.api.delete_message(m.chat_id, m.message_id)  # do not leave the PIN in the chat
        engine = self._need_engine()
        if not engine.emergency_stopped:
            self.send(m.chat_id, "Control is not stopped.", m.user_id)
            return
        if not user.can_approve:
            raise PermissionDenied("This account may not approve actions (change it in DeskAgent → Telegram).")
        saved = self.ctx.secrets.get(KnownSecret.APPROVAL_PIN) if self.ctx.secrets is not None else None
        if not saved:
            raise PermissionDenied("No approval PIN is set. Set one in DeskAgent → Settings → Security, or "
                                   "resume on the computer.")
        if not pin or not hmac.compare_digest(pin.strip().encode(), str(saved).encode()):
            self.ctx.audit.record("telegram.pin_failed", actor=actor, source="telegram", outcome="denied")
            raise PermissionDenied("Wrong PIN.")
        self._quiet_until = time.time() + 5
        engine.resume_control(actor=actor)
        self.send(m.chat_id, "Control resumed. The agent may use the mouse and keyboard again.", m.user_id)

    def _speed(self, m: Incoming, rest: str, actor: str) -> None:
        from deskagent.database.speed_repository import SpeedRepository

        repo = SpeedRepository(self.ctx.db)
        if not rest:
            names = ", ".join(p.name for p in repo.profiles())
            self.send(m.chat_id, f"Pace: {repo.active().display_name}. Choose one of: {names}", m.user_id)
            return
        try:
            profile = repo.set_active(rest.strip().lower().replace("-", "_").replace(" ", "_"), actor)
        except (LookupError, ValueError) as exc:
            raise PermissionDenied(str(exc)) from None
        self.send(m.chat_id, f"Pace set to {profile.display_name}.", m.user_id)

    # ───────────── approvals ─────────────
    def _approvals(self):
        if self.engine is None or not hasattr(self.engine, "approvals"):
            raise EnvironmentProblem("Approvals are answered where the agent runs (the DeskAgent app).")
        return self.engine.approvals

    def approvals_text(self) -> str:
        waiting = self._approvals().pending()
        if not waiting:
            return "Nothing is waiting for approval."
        return "\n".join(a.describe() + ("  (needs PIN: /approve %d PIN)" % a.id if a.needs_pin_on_telegram else "")
                         for a in waiting)

    def _answer_approval(self, m: Incoming, user, rest: str, approve: bool, actor: str) -> None:
        parts = rest.split()
        if approve and len(parts) > 1 and m.message_id is not None:
            self.api.delete_message(m.chat_id, m.message_id)  # do not leave the PIN in the chat
        if not parts or not parts[0].lstrip("#").isdigit():
            raise PermissionDenied("Say which one, e.g. /approve 12 (see /approvals).")
        if not user.can_approve:
            raise PermissionDenied("This account may not approve actions (change it in DeskAgent → Telegram).")
        approval_id = int(parts[0].lstrip("#"))
        pin = parts[1] if len(parts) > 1 else None
        decided = self._approvals().decide(approval_id, approve, actor=actor, channel="telegram", pin=pin)
        self.send(m.chat_id, f"#{decided.id} {'approved' if approve else 'rejected'}.", m.user_id, decided.task_id)

    def _handle_button(self, query: dict) -> None:
        sender = query.get("from") or {}
        data = str(query.get("data") or "")
        message = query.get("message") or {}
        chat_id = (message.get("chat") or {}).get("id")
        user = self.users.by_telegram_id(sender.get("id", 0))
        self.users.log_message(telegram_user_id=sender.get("id", 0), chat_id=chat_id, direction="inbound",
                               message_type="command", content=f"[button] {data}", authorised=bool(user and user.is_authorised),
                               user_ref=user.id if user else None)
        if user is None or not user.is_authorised or not user.can_approve:
            self.api.answer_button(query.get("id", ""), "Not allowed.")
            return
        match = re.fullmatch(r"ap:(\d+):([yn])", data)
        if not match:
            self.api.answer_button(query.get("id", ""))
            return
        approval_id, approve = int(match.group(1)), match.group(2) == "y"
        try:
            approvals = self._approvals()
            if approve and approvals.get(approval_id).needs_pin_on_telegram:
                self.api.answer_button(query.get("id", ""), "This one needs your PIN.")
                self.send(chat_id, f"Approval #{approval_id} needs your PIN: send /approve {approval_id} <PIN>",
                          user.telegram_user_id)
                return
            decided = approvals.decide(approval_id, approve, actor=f"{ACTOR_PREFIX}:{user.telegram_user_id}",
                                       channel="telegram")
        except AgentError as exc:
            self.api.answer_button(query.get("id", ""), str(exc)[:190])
            return
        word = "Approved" if decided.status == "approved" else "Rejected"
        self.api.answer_button(query.get("id", ""), word)
        if chat_id and message.get("message_id"):
            self.api.edit_text(chat_id, message["message_id"], f"{word}: {decided.describe()}")

    def _on_approval_requested(self, event) -> None:
        approvals = self._approvals() if self.engine is not None and hasattr(self.engine, "approvals") else None
        if approvals is None:
            return
        approval = approvals.get(event.payload["approval_id"])
        text = f"⚠️ Approval needed\n{approval.describe()}\n\nNo answer within {approvals.timeout_min} min = no."
        buttons = [("✅ Approve", f"ap:{approval.id}:y"), ("❌ Reject", f"ap:{approval.id}:n")]
        if approval.needs_pin_on_telegram:
            text += f"\nThis needs your PIN: /approve {approval.id} <PIN>"
            buttons = [("❌ Reject", f"ap:{approval.id}:n")]
        for user in self.users.list():
            if user.is_authorised and user.can_approve and user.last_seen_at:
                try:
                    self.api.send_buttons(user.telegram_user_id, self.ctx.redactor.redact(text), buttons)
                    self.users.log_message(telegram_user_id=user.telegram_user_id, chat_id=user.telegram_user_id,
                                           direction="outbound", message_type="text",
                                           content=self.ctx.redactor.redact(text), authorised=True,
                                           task_id=approval.task_id)
                except AgentError as exc:
                    log.warning("Could not send the approval request: %s", exc)

    # ───────────── sessions and memory ─────────────
    def _need_sessions(self):
        if self.sessions is None:
            raise EnvironmentProblem("Work sessions run only in the DeskAgent app window.")
        return self.sessions

    def session_text(self) -> str:
        from deskagent.sessions.manager import local_hm

        sessions = self._need_sessions()
        if sessions.manual_break_until is not None:
            return f"On a safe break until {local_hm(sessions.manual_break_until)}. /endbreak to continue."
        state = sessions.state()
        if state is None:
            return "No work session running. Start one on the Work sessions page."
        if state.status == "on_break":
            return f"{state.name}: on a break. /endbreak to continue now."
        nxt = f"\nNext change at {local_hm(state.next_change)}" if state.next_change else ""
        return f"{state.name}: working until {local_hm(state.ends_at)}.{nxt}"

    def _break(self, m: Incoming, rest: str, actor: str) -> None:
        from deskagent.sessions.manager import local_hm

        minutes = int(rest) if rest.isdigit() else 15
        until = self._need_sessions().break_now(minutes, actor)
        self.send(m.chat_id, f"On a safe break until {local_hm(until)}. The running task (if any) stops at its "
                             "next safe point. /endbreak to continue sooner.", m.user_id)

    def _end_break(self, m: Incoming, actor: str) -> None:
        ended = self._need_sessions().end_break(actor)
        self.send(m.chat_id, "Break ended. Continuing." if ended else "There is no break to end.", m.user_id)

    def _remember(self, m: Incoming, text: str, actor: str) -> None:
        from deskagent.memory.store import MemoryStore

        if not text:
            self.send(m.chat_id, "Say what to remember, e.g. /remember My invoices are in Documents\\Billing",
                      m.user_id)
            return
        memory = MemoryStore(self.ctx.db, self.ctx.redactor).add(text, kind="from_telegram")
        self.ctx.audit.record("memory.add", actor=actor, source="telegram", target=str(memory.id))
        self.send(m.chat_id, f"Remembered (#{memory.id}).", m.user_id)

    def memories_text(self) -> str:
        from deskagent.memory.store import MemoryStore

        found = MemoryStore(self.ctx.db).list(limit=30)
        if not found:
            return "Nothing remembered yet. Use /remember <text>."
        return "\n".join(m.line() for m in found)

    def _forget(self, m: Incoming, rest: str, actor: str) -> None:
        from deskagent.memory.store import MemoryStore

        memory_id = self._task_id(rest)
        if MemoryStore(self.ctx.db).delete(memory_id):
            self.ctx.audit.record("memory.delete", actor=actor, source="telegram", target=str(memory_id))
            self.send(m.chat_id, f"Forgot #{memory_id}.", m.user_id)
        else:
            self.send(m.chat_id, f"There is no memory #{memory_id}.", m.user_id)

    # ───────────── reports ─────────────
    SHOTS_KEY = "telegram.finish_screenshot"

    def _grab_screen(self, label: str) -> Path | None:
        desktop = getattr(self.engine, "desktop", None) if self.engine is not None else None
        if desktop is None:
            return None
        from deskagent.computer.screen import save_screenshot

        image = desktop.screenshot(None)
        if image.width > 1600:  # keep it quick to send
            image = image.resize((1600, round(image.height * 1600 / image.width)))
        return save_screenshot(image.convert("RGB"), self.ctx.settings.resolved_data_dir / "screenshots", label)

    def _screenshot(self, m: Incoming, user, actor: str) -> None:
        if not user.can_approve:
            raise PermissionDenied("Only accounts that can approve actions may see the screen.")
        path = self._grab_screen("telegram")
        if path is None:
            self.send(m.chat_id, "Screen pictures need desktop control, which is not available here.", m.user_id)
            return
        self.ctx.audit.record("telegram.screenshot", actor=actor, source="telegram", details={"file": path.name})
        self.send_file(m.chat_id, path, "The screen right now", m.user_id)

    def _watch(self, m: Incoming, user, rest: str, actor: str) -> None:
        """/watch [minutes]: a picture of the screen every half minute, for that long (default 2, at most 30).
        /watch off stops. It runs only because you asked, and ends by itself."""
        if not user.can_approve:
            raise PermissionDenied("Only accounts that can approve actions may see the screen.")
        word = rest.strip().lower()
        if word in ("off", "stop"):
            stopped = self._watch_stop is not None and not self._watch_stop.is_set()
            if self._watch_stop is not None:
                self._watch_stop.set()
            self.send(m.chat_id, "Stopped watching." if stopped else "Nothing was being watched.", m.user_id)
            return
        try:
            minutes = max(1, min(WATCH_LONGEST, int(word or WATCH_DEFAULT)))
        except ValueError:
            self.send(m.chat_id, "Send /watch, /watch 5 (minutes, up to 30) or /watch off.", m.user_id)
            return
        if self._grab_screen("telegram") is None:
            self.send(m.chat_id, "Screen pictures need desktop control, which is not available here.", m.user_id)
            return
        if self._watch_stop is not None:
            self._watch_stop.set()  # one watch at a time: the new one replaces the old
        stop = self._watch_stop = threading.Event()
        self.ctx.audit.record("telegram.watch", actor=actor, source="telegram", details={"minutes": minutes})
        self.send(m.chat_id, f"👁 Watching the screen for {minutes} minute(s): a picture every "
                             f"{self.watch_every:g} seconds. /watch off stops it.", m.user_id)

        def run():
            ends = time.monotonic() + minutes * 60
            shot = 0
            while time.monotonic() < ends and not stop.is_set() and not self._stop.is_set():
                path = self._grab_screen("telegram")
                if path is not None:
                    shot += 1
                    left = max(0, int((ends - time.monotonic()) / 60))
                    self.send_file(m.chat_id, path, f"Screen {shot} · {left} min left", m.user_id)
                if stop.wait(self.watch_every):
                    break
            if not stop.is_set():
                self.send(m.chat_id, "👁 Finished watching.", m.user_id)
            stop.set()

        threading.Thread(target=run, name="deskagent-watch", daemon=True).start()

    RECIPES_KEY = "telegram.recipes"

    def _recipe(self, m: Incoming, user, msg_id: int, rest: str, actor: str) -> None:
        """Saved jobs you run again by name (13.0). /recipe save NAME <job> · /recipe NAME · /recipe remove NAME ·
        /recipes. A recipe is only your own words saved: running it is the same as sending them again."""
        recipes: dict = dict(self.ctx.preferences.get(self.RECIPES_KEY, {}) or {})
        words = rest.split(maxsplit=2)
        verb = words[0].lower() if words else ""
        if not verb:
            if not recipes:
                self.send(m.chat_id, "No recipes yet. Save one: /recipe save weekly-report <what to do>. Then run "
                                     "it with /recipe weekly-report.", m.user_id)
                return
            lines = [f"• {name}: {text[:90]}" for name, text in sorted(recipes.items())]
            self.send(m.chat_id, "Your recipes (/recipe NAME runs one):\n" + "\n".join(lines), m.user_id)
            return
        if verb in ("export", "starters", "starter", "install") and self.recipe_more(m, user, words, actor):
            return
        if verb in ("save", "add"):
            if len(words) < 3 or not RECIPE_NAME.match(words[1]):
                self.send(m.chat_id, "Send /recipe save NAME <what to do> (NAME: letters, digits and dashes).",
                          m.user_id)
                return
            if len(recipes) >= MAX_RECIPES and words[1].lower() not in recipes:
                self.send(m.chat_id, f"You have {MAX_RECIPES} recipes already; remove one first.", m.user_id)
                return
            recipes[words[1].lower()] = words[2].strip()[:4000]
            self.ctx.preferences.set(self.RECIPES_KEY, recipes, actor)
            self.send(m.chat_id, f"Saved the recipe “{words[1].lower()}”. Run it any time with /recipe "
                                 f"{words[1].lower()}.", m.user_id)
            return
        if verb in ("remove", "delete", "forget"):
            name = words[1].lower() if len(words) > 1 else ""
            if recipes.pop(name, None) is None:
                self.send(m.chat_id, f"There is no recipe called “{name}”. /recipes lists them.", m.user_id)
                return
            self.ctx.preferences.set(self.RECIPES_KEY, recipes, actor)
            self.send(m.chat_id, f"Removed the recipe “{name}”.", m.user_id)
            return
        text = recipes.get(verb)
        if text is None:
            self.send(m.chat_id, f"There is no recipe called “{verb}”. /recipes lists them.", m.user_id)
            return
        extra = " ".join(words[1:]).strip()
        self._new_task(m, user, msg_id, text + (f"\n\nFor this run: {extra}" if extra else ""), "auto")

    def _finish_shots(self, m: Incoming, rest: str, actor: str) -> None:
        choice = rest.strip().lower()
        if choice not in ("on", "off"):
            now = "on" if self.ctx.preferences.get(self.SHOTS_KEY, False) else "off"
            self.send(m.chat_id, f"End-of-task screen pictures are {now}. Send /screenshots on or off.", m.user_id)
            return
        self.ctx.preferences.set(self.SHOTS_KEY, choice == "on", actor)
        self.send(m.chat_id, "I'll send a picture of the screen when each on-screen task ends." if choice == "on"
                  else "No more end-of-task screen pictures. /screenshot still works any time.", m.user_id)

    def _on_status(self, event) -> None:
        if event.payload.get("previous") != "queued":
            return
        task_id = event.payload.get("task_id")
        target = self.users.chat_for_task(task_id) if task_id else None
        if target is None:
            return
        task = self.ctx.tasks.get(task_id)
        with self.ctx.db.connection() as conn:
            row = conn.execute("SELECT parent_task_id FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is not None and row["parent_task_id"] is not None:
            return  # follow-up milestones are announced when they are queued
        where = " on screen; you'll see the cursor move" if task.on_screen else ""
        self.send(target[0], f"▶ Started task #{task_id}{where}.", target[1], task_id)

    PROGRESS_KEY = "telegram.progress_minutes"

    def _on_waiting_for_ai(self, event) -> None:
        task_id = event.payload.get("task_id")
        target = self.users.chat_for_task(task_id) if task_id else None
        if target is not None:
            self.send(target[0], f"⏳ Task #{task_id}: the AI service is busy. Waiting up to "
                                 f"{event.payload.get('minutes', 10)} minutes, then carrying on where it was. "
                                 "A backup service (/ai backup NAME) avoids this.", target[1], task_id)

    def _on_screen_blocked(self, event) -> None:
        task_id = event.payload.get("task_id")
        target = self.users.chat_for_task(task_id) if task_id else None
        if target is not None:
            self.send(target[0], f"🔒 Task #{task_id} is waiting: {event.payload.get('text')}. Unlock the PC (or "
                                 "answer the prompt yourself) and it carries on by itself; its place is kept.",
                      target[1], task_id)

    def _on_screen_back(self, event) -> None:
        task_id = event.payload.get("task_id")
        target = self.users.chat_for_task(task_id) if task_id else None
        if target is not None:
            self.send(target[0], f"🔓 Task #{task_id}: the screen is available again, carrying on.", target[1],
                      task_id)

    def _on_stuck(self, event) -> None:
        task_id = event.payload.get("task_id")
        target = self.users.chat_for_task(task_id) if task_id else None
        if target is not None:
            self.send(target[0], f"⏳ Task #{task_id}: {event.payload.get('in_a_row')} steps in a row failed. Waiting a "
                                 "minute, then carrying on with other parts; the failed ones are retried at the end. "
                                 f"Last problem: {str(event.payload.get('error') or '')[:200]}", target[1], task_id)

    def _on_step(self, event) -> None:
        if event.payload.get("status") != "running":
            return
        task_id = event.payload.get("task_id")
        self._current_step = (task_id, event.payload.get("description") or "")
        every = float(self.ctx.preferences.get(self.PROGRESS_KEY, 15) or 0)
        if not every or task_id is None:
            return
        now = time.monotonic()
        marks = self.__dict__.setdefault("_progress_marks", {})
        first = marks.setdefault(task_id, now)
        last = marks.get(("last", task_id), first)
        if now - last < every * 60:
            return
        marks[("last", task_id)] = now
        target = self.users.chat_for_task(task_id)
        if target is None:
            return
        done = sum(1 for s in self.ctx.tasks.steps(task_id) if s["status"] == "succeeded")
        self.send(target[0], f"⏳ Task #{task_id}, {int((now - first) / 60)} min in: {done} step(s) done. "
                             f"Now: {self._current_step[1][:120]}", target[1], task_id)
        if self.ctx.preferences.get(self.SHOTS_KEY, False):
            try:
                path = self._grab_screen(f"task{task_id}-progress")
            except Exception:  # noqa: BLE001
                path = None
            if path is not None:
                self.send_file(target[0], path, f"Task #{task_id}: the screen now", target[1], task_id)

    FAILSHOTS_KEY = "telegram.failure_screenshot"

    def _failshots(self, m: Incoming, rest: str, actor: str) -> None:
        choice = rest.strip().lower()
        if choice not in ("on", "off"):
            now = "on" if self.ctx.preferences.get(self.FAILSHOTS_KEY, True) else "off"
            self.send(m.chat_id, f"Screen pictures when a task fails are {now}. Send /failshots on or off.",
                      m.user_id)
            return
        self.ctx.preferences.set(self.FAILSHOTS_KEY, choice == "on", actor)
        self.send(m.chat_id, f"Screen pictures when a task fails: {choice}.", m.user_id)

    def _demo(self, m: Incoming, user, msg_id) -> None:
        from deskagent.ai.demo import demo_instruction

        task = self.ctx.tasks.create_task(demo_instruction(), "telegram", title="DeskAgent demo (no AI)",
                                          requested_by=f"{ACTOR_PREFIX}:{m.user_id}", telegram_user_ref=user.id,
                                          on_screen=True)
        with self.ctx.db.connection() as conn:
            conn.execute("UPDATE telegram_messages SET task_id = ? WHERE id = ?", (task.id, msg_id))
        self.send(m.chat_id, f"Task #{task.id}: the demo. Hands off the mouse for about 2 minutes: File Explorer "
                             "opens and closes with the cursor, then a note is typed in Notepad and saved. No AI "
                             "service is used, so this tests only the mouse and keyboard.", m.user_id, task.id)
        if self.engine is not None and hasattr(self.engine, "wake"):
            self.engine.wake()

    def _selftest(self, m: Incoming, user, msg_id) -> None:
        from deskagent.ai.selftest import selftest_instruction

        task = self.ctx.tasks.create_task(selftest_instruction(), "telegram", title="DeskAgent self-test (no AI)",
                                          requested_by=f"{ACTOR_PREFIX}:{m.user_id}", telegram_user_ref=user.id,
                                          on_screen=True)
        with self.ctx.db.connection() as conn:
            conn.execute("UPDATE telegram_messages SET task_id = ? WHERE id = ?", (task.id, msg_id))
        self.send(m.chat_id, f"Task #{task.id}: the self-test. Hands off for about 5 minutes: a note is typed in "
                             "Notepad and then replaced, a Python file is typed in VS Code and run in the terminal, "
                             "and a small table is typed in Excel and saved. Each check is reported separately, so "
                             "you see exactly which app needs attention on this PC. No AI service is used.",
                  m.user_id, task.id)
        if self.engine is not None and hasattr(self.engine, "wake"):
            self.engine.wake()

    def _ai(self, m: Incoming, user, rest: str, actor: str) -> None:
        from deskagent.ai.factory import BACKUP_CHAIN_KEY, backup_chain_ids, test_vision, usage_lines
        from deskagent.database.providers_repository import ProviderRepository

        repo = ProviderRepository(self.ctx.db)
        providers = repo.list()
        words = rest.split(maxsplit=1)
        verb = words[0].lower() if words else ""
        name = words[1].strip() if len(words) > 1 else ""

        def find(text):
            hits = [p for p in providers if text.lower() in p.name.lower()]
            if len(hits) != 1:
                raise PermissionDenied(f"Name one service: {', '.join(p.name for p in providers) or 'none set up'}.")
            return hits[0]

        if verb in ("default", "backup", "nobackup", "tokens") and not user.can_approve:
            raise PermissionDenied("Only accounts that can approve actions may change the AI services.")
        if verb == "default":
            chosen = find(name)
            repo.set_default(chosen.id)
            self.ctx.audit.record("ai.default", actor=actor, source="telegram", details={"provider": chosen.name})
            self.send(m.chat_id, f"Default AI: {chosen.name} · {chosen.default_model}.", m.user_id)
        elif verb in ("backup", "nobackup"):
            chosen = find(name)
            chain = backup_chain_ids(self.ctx)
            if verb == "backup" and chosen.id not in chain:
                chain.append(chosen.id)
            elif verb == "nobackup" and chosen.id in chain:
                chain.remove(chosen.id)
            self.ctx.preferences.set(BACKUP_CHAIN_KEY, chain, actor)
            self.ctx.preferences.set("ai.backup_provider_id", None, actor)
            order = [repo.get(i).name for i in chain if any(p.id == i for p in providers)]
            self.send(m.chat_id, "Backups, in order: " + (" → ".join(order) or "none"), m.user_id)
        elif verb == "tokens":
            try:
                value = max(300, min(int(name), 8000))
            except ValueError:
                self.send(m.chat_id, "Send /ai tokens 1200 (the longest AI reply; lower is cheaper).", m.user_id)
                return
            self.ctx.preferences.set("ai.max_tokens", value, actor)
            self.send(m.chat_id, f"Longest AI reply: {value} tokens.", m.user_id)
        elif verb == "test":
            targets = [find(name)] if name else [p for p in providers if p.is_enabled]
            self.send(m.chat_id, "Testing whether each service can see screenshots…", m.user_id)
            for provider in targets[:5]:
                self.send(m.chat_id, test_vision(self.ctx, provider)[1], m.user_id)
        else:
            chain = backup_chain_ids(self.ctx)
            lines = []
            for p in providers:
                tags = (["default"] if p.is_default else []) + \
                    ([f"backup {chain.index(p.id) + 1}"] if p.id in chain else []) + ([] if p.is_enabled else ["off"])
                lines.append(f"• {p.name} · {p.default_model}" + (f" ({', '.join(tags)})" if tags else ""))
            lines += [f"Usage · {line}" for line in usage_lines(self.ctx)]
            lines.append("Change: /ai default NAME · /ai backup NAME · /ai nobackup NAME · /ai test · /ai tokens N")
            self.send(m.chat_id, "\n".join(lines) or "No AI services set up.", m.user_id)

    def _progress(self, m: Incoming, rest: str, actor: str) -> None:
        try:
            minutes = int(rest.strip())
        except ValueError:
            now = int(self.ctx.preferences.get(self.PROGRESS_KEY, 15) or 0)
            self.send(m.chat_id, f"Progress messages: {'every ' + str(now) + ' min' if now else 'off'}. "
                                 "Send /progress 15 (minutes) or /progress 0 for off.", m.user_id)
            return
        self.ctx.preferences.set(self.PROGRESS_KEY, max(0, min(minutes, 240)), actor)
        self.send(m.chat_id, f"Progress messages {'every ' + str(minutes) + ' min' if minutes else 'off'}.",
                  m.user_id)

    updater = None  # set by the app (deskagent.maintenance.updater.Updater)

    def _update(self, m: Incoming, user, rest: str, actor: str) -> None:
        if not user.can_approve:
            raise PermissionDenied("Only accounts that can approve actions may update DeskAgent.")
        if self.updater is None:
            self.send(m.chat_id, "Updates run from the DeskAgent app (not from `telegram run`).", m.user_id)
            return
        updater = self.updater
        words = rest.strip().lower().split()
        if words[:1] == ["delay"]:
            if len(words) < 2 or not words[1].isdigit() or int(words[1]) > 168:
                self.send(m.chat_id, "Send /update delay 24 (hours, 0-168): this PC then takes a new version that "
                                     "long after it comes out.", m.user_id)
                return
            self.ctx.preferences.set("update.delay_hours", int(words[1]), actor)
            self.send(m.chat_id, f"This PC now takes new versions {int(words[1])} hour(s) after they come out.",
                      m.user_id)
            return
        if rest.strip().lower() in ("now", "install"):
            self.send(m.chat_id, "Checking GitHub and installing if there is a newer version…", m.user_id)
            threading.Thread(target=lambda: self.send(m.chat_id, updater.install(), m.user_id),
                             name="deskagent-update-now", daemon=True).start()
            return
        status = updater.check()
        text = status.describe()
        if status.available:
            text += " Send /update now to install it" + (" (it also installs by itself when no task is running)."
                                                        if self.ctx.preferences.get("update.auto_install", True)
                                                        else ".")
        self.send(m.chat_id, text, m.user_id)

    def _diagnostics(self, m: Incoming, user, actor: str) -> None:
        if not user.can_approve:
            raise PermissionDenied("Only accounts that can approve actions may get the diagnostics report.")
        from deskagent.diagnostics import build_report

        path = build_report(self.ctx, self.engine)
        self.send_file(m.chat_id, path, "DeskAgent diagnostics (no keys or passwords inside)", m.user_id)

    def _screen_mode(self, m: Incoming, rest: str, actor: str) -> None:
        choice = rest.strip().lower()
        if choice not in ("on", "off"):
            now = "on" if self.ctx.preferences.get("agent.screen_default", sys.platform == "win32") else "off"
            self.send(m.chat_id, f"Screen mode is {now}. Send /screenmode on or /screenmode off.", m.user_id)
            return
        self.ctx.preferences.set("agent.screen_default", choice == "on", actor)
        self.send(m.chat_id, "Screen mode on: every task runs visibly on screen, like a person — every click, key and command."
                  if choice == "on" else "Screen mode off: tasks run in the background (fast, no cursor). "
                  "Use /screen <task> for a single on-screen task.", m.user_id)

    def status_text(self) -> str:
        lines = []
        if self.engine is None:
            lines.append("Engine: not running in this window")
        else:
            if self.engine.emergency_stopped:
                lines.append("■ EMERGENCY STOPPED: /resume_control <PIN> to continue")
            elif self.engine.paused:
                lines.append(f"❚❚ Paused ({self.engine.pause_reason or 'paused'}). /resume to continue")
            else:
                lines.append("● Ready")
            if self.engine.current_task is not None:
                task = self.ctx.tasks.get(self.engine.current_task)
                lines.append(f"Working on #{task.id}: {task.title} ({task.status.value})")
                step = getattr(self, "_current_step", None)
                if step and step[0] == task.id and step[1]:
                    lines.append(f"Now: {step[1][:120]}")
        queued = self.ctx.tasks.list_tasks(TaskStatus.QUEUED)
        lines.append(f"Queued tasks: {len(queued)}")
        from deskagent.database.providers_repository import ProviderRepository

        provider = ProviderRepository(self.ctx.db).default()
        lines.append(f"AI: {provider.name} · {provider.default_model}" if provider else "AI: none set up")
        from deskagent.ai.factory import backup_providers, usage_lines

        chain = backup_providers(self.ctx)
        if chain:
            lines.append("Backup AI: " + " → ".join(f"{p.name} · {p.default_model}" for p in chain))
        lines += [f"Usage · {line}" for line in usage_lines(self.ctx)]
        if provider and "lite" in (provider.default_model or "").lower():
            lines.append("Tip: “lite” models often give up on screen tasks; a stronger model works much better.")
        from deskagent import __version__

        screen_on = self.ctx.preferences.get("agent.screen_default", sys.platform == "win32")
        screen = "on (visible cursor)" if screen_on else "off"
        lines.append(f"Version: {__version__} · Screen mode: {screen}")
        last = [t for t in self.ctx.tasks.list_tasks(limit=5)
                if t.status in (TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED)]
        if last:
            t = last[0]
            why = (t.error_message or t.result_summary or "")[:300]
            lines.append(f"Last task #{t.id} {t.status.value}: {why}")
        return "\n".join(lines)

    def tasks_text(self, limit: int = 8) -> str:
        tasks = self.ctx.tasks.list_tasks(limit=limit)
        if not tasks:
            return "No tasks yet."
        return "\n".join(f"#{t.id} [{t.status.value}] {t.title[:60]}" for t in tasks)

    def task_text(self, task_id: int) -> str:
        try:
            task = self.ctx.tasks.get(task_id)
        except LookupError:
            return f"There is no task #{task_id}."
        steps = self.ctx.tasks.steps(task_id)
        done = sum(1 for s in steps if s["status"] == "succeeded")
        text = f"#{task.id} [{task.status.value}] {task.title}\nSteps: {done}/{len(steps)} done"
        if task.result_summary:
            text += f"\n\n{task.result_summary}"
        if task.error_message:
            text += f"\n\nProblem: {task.error_message}"
        files = self._result_files(task_id, all_files=True)
        if files:
            text += f"\n\nFiles: {len(files)} (send /files {task_id})"
        return self.ctx.redactor.redact(text)

    def _result_files(self, task_id: int, *, all_files: bool = False) -> list[Path]:
        workspace = self.ctx.settings.resolved_workspace_dir.resolve()
        projects = workspace / "projects"
        found: list[Path] = []
        for record in self.ctx.tasks.files(task_id, "output"):
            path = Path(record["path"])
            try:
                path = path.resolve()
            except OSError:
                continue
            if not path.is_file() or path in found:
                continue
            if workspace not in path.parents:
                continue  # only files DeskAgent created in its workspace are ever sent
            if not all_files and (projects in path.parents or path.suffix.lower() not in SENDABLE):
                continue  # code files are listed, not sent automatically
            found.append(path)
        return found

    def _send_files(self, m: Incoming, task_id: int, *, all_files: bool) -> None:
        files = self._result_files(task_id, all_files=all_files)
        if not files:
            self.send(m.chat_id, f"Task #{task_id} has no files to send.", m.user_id)
            return
        for path in files[:10]:
            self.send_file(m.chat_id, path, f"Task #{task_id}: {path.name}", m.user_id, task_id)
        if len(files) > 10:
            self.send(m.chat_id, f"…and {len(files) - 10} more in {files[0].parent}.", m.user_id)

    # ───────────── notifications ─────────────
    def _subscribe(self) -> None:
        if self._subscribed:
            return
        self._subscribed = True
        self.ctx.bus.subscribe("task.result", self._on_result)
        self.ctx.bus.subscribe("task.status", self._on_status)
        self.ctx.bus.subscribe("task.step", self._on_step)
        self.ctx.bus.subscribe("task.waiting_for_ai", self._on_waiting_for_ai)
        self.ctx.bus.subscribe("task.stuck", self._on_stuck)
        self.ctx.bus.subscribe("task.screen_blocked", self._on_screen_blocked)
        self.ctx.bus.subscribe("task.screen_back", self._on_screen_back)
        self.ctx.bus.subscribe("agent.emergency_stop", self._on_emergency)
        self.ctx.bus.subscribe("agent.paused", self._on_paused)
        self.ctx.bus.subscribe("session.break", self._on_session_break)
        self.ctx.bus.subscribe("approval.requested", self._on_approval_requested)
        self.ctx.bus.subscribe("session.changed", self._on_session_changed)

    def _on_result(self, event) -> None:
        task_id = event.payload.get("task_id")
        target = self.users.chat_for_task(task_id) if task_id else None
        try:
            self._send_result(event, task_id, target)
        finally:
            if task_id:
                self.after_result(task_id, bool(event.payload.get("ok")), event.payload.get("summary") or "",
                                  target[0] if target else None, target[1] if target else None,
                                  int(event.payload.get("problems") or 0))

    def _send_result(self, event, task_id, target) -> None:
        if target is None:
            return
        chat_id, user_id = target
        ok = event.payload.get("ok")
        summary = event.payload.get("summary") or ""
        problems = int(event.payload.get("problems") or 0)
        if ok and problems:
            head = f"🟡 Task #{task_id} finished, {problems} problem(s) not solved"
        else:
            head = f"✅ Task #{task_id} finished" if ok else f"⚠️ Task #{task_id} did not finish"
        self.send(chat_id, f"{head}\n\n{summary}{self._report(task_id)}", user_id, task_id)
        if ok:
            files = self._result_files(task_id)
            for path in files[:MAX_RESULT_FILES]:
                self.send_file(chat_id, path, f"Task #{task_id}: {path.name}", user_id, task_id)
            others = len(self._result_files(task_id, all_files=True)) - min(len(files), MAX_RESULT_FILES)
            if others > 0:
                self.send(chat_id, f"{others} more file(s): send /files {task_id}", user_id, task_id)
        failed_shot = not ok and self.ctx.preferences.get(self.FAILSHOTS_KEY, True)
        if (self.ctx.preferences.get(self.SHOTS_KEY, False) or failed_shot) and self.ctx.tasks.get(task_id).on_screen:
            try:
                path = self._grab_screen(f"task{task_id}")
            except Exception as exc:  # noqa: BLE001  - a missing picture must not hide the result
                log.warning("End-of-task screenshot failed: %s", exc)
                path = None
            if path is not None:
                self.send_file(chat_id, path, f"Task #{task_id}: the screen at the end", user_id, task_id)

    def _report(self, task_id: int) -> str:
        """A short account at the end: time used, steps, files made."""
        try:
            from datetime import datetime as _dt

            task = self.ctx.tasks.get(task_id)
            steps = self.ctx.tasks.steps(task_id)
            done = sum(1 for s in steps if s["status"] == "succeeded")
            failed = sum(1 for s in steps if s["status"] == "failed")
            minutes = ""
            if task.started_at and task.finished_at:
                span = _dt.fromisoformat(task.finished_at.replace("Z", "+00:00")) - \
                    _dt.fromisoformat(task.started_at.replace("Z", "+00:00"))
                minutes = f"{span.total_seconds() / 60:.0f} min · "
            files = [p.name for p in self._result_files(task_id, all_files=True)][:6]
            text = f"\n\n— {minutes}{done} step(s) done" + (f", {failed} failed" if failed else "")
            if files:
                text += "\nFiles: " + ", ".join(files)
            return text
        except Exception:  # noqa: BLE001 - the report is extra; the result itself must always go out
            return ""

    def _broadcast(self, text: str) -> None:
        for user in self.users.list():
            if user.is_authorised and user.last_seen_at:  # only accounts that have talked to the bot
                self.send(user.telegram_user_id, text, user.telegram_user_id)

    def _on_emergency(self, event) -> None:
        if time.time() < getattr(self, "_quiet_until", 0):
            return
        if event.payload.get("active"):
            self._broadcast("■ DeskAgent was emergency-stopped. Send /resume_control <PIN> to continue.")
        else:
            self._broadcast("Control resumed on DeskAgent.")

    def _on_session_break(self, event) -> None:
        from deskagent.sessions.manager import local_hm, parse

        p = event.payload
        if p.get("active"):
            until = parse(p.get("until"))
            when = f" until {local_hm(until)}" if until else ""
            tail = " Send /endbreak to continue." if "waiting" in (p.get("reason") or "") else ""
            self._broadcast(f"☕ Break{when} ({p.get('reason')}).{tail}")
        else:
            self._broadcast("▶ Break over. The agent is working again.")

    def _on_session_changed(self, event) -> None:
        if event.payload.get("report"):
            self._broadcast(event.payload["report"])

    def _on_paused(self, event) -> None:
        reason = event.payload.get("reason") or ""
        if reason.startswith("Safe break"):
            return  # announced by the session messages
        if event.payload.get("paused") and "Telegram" not in reason:
            self._broadcast(f"❚❚ DeskAgent paused: {event.payload.get('reason')}. Send /resume to continue.")


def bot_from_context(ctx, engine=None, *, transport=None, background: bool = True) -> TelegramBot:
    """Builds the bot from the saved token, or raises a clear error."""
    from deskagent.telegram.api import TelegramAPI

    if ctx.secrets is None:
        raise EnvironmentProblem("Credential Manager is not available, so the bot token cannot be read.")
    token = ctx.secrets.get(KnownSecret.TELEGRAM_BOT_TOKEN)
    if not token:
        raise EnvironmentProblem("No Telegram bot token saved. Add it on the Telegram page.")
    if not TelegramUserRepository(ctx.db).authorised_ids():
        raise EnvironmentProblem("Add at least one authorised Telegram account first (your numeric ID).")
    api = TelegramAPI(token, transport=transport, redactor=ctx.redactor)
    return TelegramBot(ctx, api, engine, background=background)


def describe_any(value: Any) -> str:
    return str(value)[:200]
