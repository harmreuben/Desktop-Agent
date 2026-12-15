"""Telegram bot against a fake Telegram server: security, commands, files, notifications and Demo 1."""

import json
import time

import httpx
import pytest

from deskagent.core.errors import PermissionDenied
from deskagent.core.task_state import TaskStatus
from deskagent.database.telegram_repository import TelegramUserRepository
from deskagent.orchestration.engine import AgentEngine
from deskagent.security.file_access import default_policy
from deskagent.security.secrets import KnownSecret
from deskagent.telegram.api import TelegramAPI, split_text, valid_token
from deskagent.telegram.bot import HELP, RATE_LIMIT, TelegramBot, bot_from_context, parse_message, safe_name
from tests.integration.test_office import home  # noqa: F401  (fixture with Documents/sales.xlsx)
from tests.integration.test_tools_and_planner import ScriptedLLM

TOKEN = "123456789:AAH-abcdefghijklmnopqrstuvwxyz12345"
ME, STRANGER = 111222333, 999888777


class FakeTelegram:
    """Answers Bot API calls like Telegram does and records them."""

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.files: dict[str, bytes] = {}
        self.status_for: dict[str, int] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith("/file/bot"):
            name = path.rsplit("/", 1)[-1]
            return httpx.Response(200, content=self.files[name])
        method = path.rsplit("/", 1)[-1]
        if TOKEN not in path:
            return httpx.Response(401, json={"ok": False, "description": "Unauthorized"})
        if method in self.status_for:
            return httpx.Response(self.status_for[method], json={"ok": False, "description": "nope"})
        if request.headers.get("content-type", "").startswith("multipart"):
            body = {"multipart": request.content}
        else:
            body = json.loads(request.content or b"{}")
        self.calls.append((method, body))
        result = {"getMe": {"id": 1, "is_bot": True, "username": "desk_test_bot"},
                  "getUpdates": [], "getFile": {"file_path": f"documents/{body.get('file_id')}",
                                                 "file_size": len(self.files.get(body.get("file_id"), b""))},
                  "sendMessage": {"message_id": len(self.calls)}}.get(method, True)
        return httpx.Response(200, json={"ok": True, "result": result})

    def texts(self, chat_id=ME):
        return [b["text"] for m, b in self.calls if m == "sendMessage" and b.get("chat_id") == chat_id]

    def documents(self):
        return [b["multipart"] for m, b in self.calls if m == "sendDocument"]


def message(text="", user=ME, chat_type="private", **extra):
    msg = {"message_id": 5, "date": int(time.time()), "from": {"id": user, "first_name": "Johnson",
                                                               "is_bot": False},
           "chat": {"id": user, "type": chat_type}, **extra}
    if text:
        msg["text"] = text
    return {"update_id": 1, "message": msg}


class StubEngine:
    def __init__(self):
        self.calls, self.paused, self.emergency_stopped = [], False, False
        self.pause_reason, self.current_task, self.hold_reason = None, None, None

    def wake(self): self.calls.append("wake")
    def pause(self, reason, actor): self.paused, self.pause_reason = True, reason; self.calls.append(("pause", actor))
    def resume(self, actor): self.paused, self.pause_reason = False, None; self.calls.append(("resume", actor))
    def emergency_stop(self, actor, source): self.emergency_stopped = True; return [3]
    def resume_control(self, actor): self.emergency_stopped = False; self.calls.append("resume_control")
    def cancel(self, task_id, actor): self.calls.append(("cancel", task_id))


@pytest.fixture
def fake():
    return FakeTelegram()


@pytest.fixture
def bot(ctx, fake):
    TelegramUserRepository(ctx.db).add(ME, "Johnson")
    api = TelegramAPI(TOKEN, transport=httpx.MockTransport(fake), redactor=ctx.redactor)
    return TelegramBot(ctx, api, StubEngine(), background=False)


# ───────────── API ─────────────

def test_token_shape_and_text_splitting():
    assert valid_token(TOKEN) and not valid_token("AIzaSy-not-a-bot-token")
    parts = split_text("line\n" * 2000)
    assert len(parts) == 3 and all(len(p) <= 4000 for p in parts)


def test_bad_token_and_errors_never_show_the_token(ctx, fake):
    with pytest.raises(PermissionDenied):
        TelegramAPI("not-a-token")
    api = TelegramAPI(TOKEN.replace("1234", "4321"), transport=httpx.MockTransport(fake))
    with pytest.raises(PermissionDenied) as err:
        api.get_me()
    assert "AAH-" not in str(err.value)
    TelegramAPI(TOKEN, transport=httpx.MockTransport(fake), redactor=ctx.redactor)
    assert TOKEN not in ctx.redactor.redact(f"url /bot{TOKEN}/getMe")


def test_conflict_is_explained(fake):
    fake.status_for["getUpdates"] = 409
    api = TelegramAPI(TOKEN, transport=httpx.MockTransport(fake))
    with pytest.raises(Exception, match="Another program"):
        api.get_updates(None)


# ───────────── security ─────────────

def test_stranger_is_refused_once_and_logged(bot, fake, ctx):
    bot.handle_update(message("delete everything", user=STRANGER))
    bot.handle_update(message("hello?", user=STRANGER))
    replies = fake.texts(STRANGER)
    assert len(replies) == 1 and str(STRANGER) in replies[0] and "private" in replies[0]
    assert ctx.tasks.list_tasks() == []
    with ctx.db.connection() as conn:
        rows = conn.execute("SELECT was_authorised FROM telegram_messages WHERE telegram_user_id = ?",
                            (STRANGER,)).fetchall()
    assert [r["was_authorised"] for r in rows] == [0, 0]


def test_group_chats_are_ignored(bot, fake, ctx):
    bot.handle_update(message("run this", chat_type="group"))
    assert fake.calls == [] and ctx.tasks.list_tasks() == []


def test_old_messages_are_skipped(bot, fake, ctx):
    old = message("from last week")
    old["message"]["date"] = int(time.time()) - 7 * 86400
    bot.handle_update(old)
    assert ctx.tasks.list_tasks() == []


def test_rate_limit(bot, fake):
    for _ in range(RATE_LIMIT + 2):
        bot.handle_update(message("/help"))
    assert any("Too many messages" in t for t in fake.texts())


def test_removed_account_loses_access(bot, fake, ctx):
    repo = TelegramUserRepository(ctx.db)
    repo.set_flags(repo.by_telegram_id(ME).id, is_authorised=False, can_approve=False)
    bot.handle_update(message("/status"))
    assert "private" in fake.texts()[0]


# ───────────── commands ─────────────

def test_text_becomes_a_telegram_task(bot, fake, ctx):
    bot.handle_update(message("List the files in my Documents"))
    [task] = ctx.tasks.list_tasks()
    assert task.source == "telegram" and task.instruction == "List the files in my Documents"
    assert "Task #%d queued" % task.id in fake.texts()[0] and "wake" in bot.engine.calls
    assert TelegramUserRepository(ctx.db).chat_for_task(task.id) == (ME, ME)
    assert TelegramUserRepository(ctx.db).by_telegram_id(ME).last_seen_at is not None


def test_plan_and_review_modes(bot, ctx):
    bot.handle_update(message("/plan tidy my Downloads"))
    bot.handle_update(message("/review the calc project"))
    modes = sorted(t.mode for t in ctx.tasks.list_tasks())
    assert modes == ["plan", "review"]


def test_help_status_tasks_task(bot, fake, ctx):
    bot.handle_update(message("/start"))
    assert "Hello Johnson" in fake.texts()[-1] and "/stop" in fake.texts()[-1]
    bot.handle_update(message("/status"))
    assert "Ready" in fake.texts()[-1] and "Queued tasks: 0" in fake.texts()[-1]
    task = ctx.tasks.create_task("something", "desktop")
    bot.handle_update(message("/tasks"))
    assert f"#{task.id} [queued]" in fake.texts()[-1]
    bot.handle_update(message(f"/task {task.id}"))
    assert "Steps: 0/0" in fake.texts()[-1]
    bot.handle_update(message("/task 999"))
    assert "no task #999" in fake.texts()[-1]
    bot.handle_update(message("/task abc"))
    assert fake.texts()[-1].startswith("Not done:")
    bot.handle_update(message("/frobnicate"))
    assert "Unknown command" in fake.texts()[-1]
    assert HELP.splitlines()[0] in fake.texts()[0]


def test_pause_resume_cancel(bot, fake, ctx):
    bot.handle_update(message("/pause"))
    assert bot.engine.paused and "Paused" in fake.texts()[-1]
    bot.handle_update(message("/resume"))
    assert not bot.engine.paused
    task = ctx.tasks.create_task("x", "desktop")
    bot.handle_update(message(f"/cancel {task.id}"))
    assert ("cancel", task.id) in bot.engine.calls
    bot.handle_update(message("/cancel"))
    assert "No task is running" in fake.texts()[-1]


def test_emergency_stop_and_pin_to_resume(bot, fake, ctx):
    bot.handle_update(message("/stop"))
    assert bot.engine.emergency_stopped and "EMERGENCY STOP" in fake.texts()[-1]
    bot.handle_update(message("/resume"))
    assert "resume_control" in fake.texts()[-1] and bot.engine.emergency_stopped
    bot.handle_update(message("/resume_control 1234"))
    assert "No approval PIN" in fake.texts()[-1]
    ctx.secrets.set(KnownSecret.APPROVAL_PIN, "4321")
    bot.handle_update(message("/resume_control 1234"))
    assert "Wrong PIN" in fake.texts()[-1] and bot.engine.emergency_stopped
    bot.handle_update(message("/resume_control 4321"))
    assert not bot.engine.emergency_stopped and "Control resumed" in fake.texts()[-1]
    assert [m for m, _ in fake.calls].count("deleteMessage") == 3  # PIN messages removed from the chat
    with ctx.db.connection() as conn:
        logged = [r["content"] for r in conn.execute("SELECT content FROM telegram_messages").fetchall()]
    assert not any("4321" in (c or "") for c in logged)


def test_speed_command(bot, fake, ctx):
    from deskagent.database.speed_repository import SpeedRepository

    bot.handle_update(message("/speed"))
    assert "Choose one of" in fake.texts()[-1]
    bot.handle_update(message("/speed fast"))
    assert SpeedRepository(ctx.db).active().name == "fast"
    bot.handle_update(message("/speed warp"))
    assert fake.texts()[-1].startswith("Not done:")


def test_voice_needs_gemini_and_says_so(bot, fake, ctx):
    fake.files["v1"] = b"OggS"
    bot.handle_update(message(voice={"file_id": "v1", "duration": 3}))
    assert "need Google Gemini" in fake.texts()[-1] and ctx.tasks.list_tasks() == []  # 5.0: notes need Gemini


# ───────────── files ─────────────

def test_file_with_caption_is_saved_and_becomes_a_task(bot, fake, ctx):
    fake.files["f1"] = b"item,amount\nA,10\n"
    bot.handle_update(message(caption="Total the amounts in this file",
                              document={"file_id": "f1", "file_name": "../../evil name?.csv", "file_size": 17}))
    [task] = ctx.tasks.list_tasks()
    saved = ctx.tasks.files(task.id, "upload")[0]["path"]
    assert "Telegram inbox" in saved and saved.endswith("evil name_.csv") and ".." not in saved
    assert "Total the amounts" in task.instruction and saved in task.instruction
    assert open(saved, encoding="utf-8").read().startswith("item,amount")


def test_file_without_caption_is_only_saved(bot, fake, ctx):
    fake.files["f2"] = b"hello"
    bot.handle_update(message(document={"file_id": "f2", "file_name": "notes.txt", "file_size": 5}))
    bot.handle_update(message(document={"file_id": "f2", "file_name": "notes.txt", "file_size": 5}))
    assert ctx.tasks.list_tasks() == [] and "Saved to" in fake.texts()[-1]
    assert "notes (1).txt" in fake.texts()[-1]


def test_too_big_file_is_refused(bot, fake, ctx):
    fake.files["big"] = b"x"
    bot.handle_update(message(document={"file_id": "big", "file_name": "big.zip"}))
    fake.calls.clear()
    fake.files["big"] = b"x" * (21 * 1024 * 1024)
    bot.handle_update(message(document={"file_id": "big", "file_name": "big2.zip"}))
    assert "20 MB" in fake.texts()[-1]


def test_names_are_made_safe():
    assert safe_name("../../a/b/c?.xlsx") == "c_.xlsx" and safe_name("") == "file"


def test_parse_ignores_bots_and_channels():
    update = message("hi")
    update["message"]["from"]["is_bot"] = True
    assert parse_message(update).name == ""
    assert parse_message({"update_id": 1, "edited_message": {}}) is None


# ───────────── building from settings ─────────────

def test_bot_from_context_needs_token_and_account(ctx, fake):
    with pytest.raises(Exception, match="No Telegram bot token"):
        bot_from_context(ctx, transport=httpx.MockTransport(fake))
    ctx.secrets.set(KnownSecret.TELEGRAM_BOT_TOKEN, TOKEN)
    with pytest.raises(Exception, match="authorised Telegram account"):
        bot_from_context(ctx, transport=httpx.MockTransport(fake))
    TelegramUserRepository(ctx.db).add(ME)
    bot = bot_from_context(ctx, transport=httpx.MockTransport(fake), background=False)
    assert bot.check()["username"] == "desk_test_bot"


def test_polling_thread_runs_and_stops(ctx, fake):
    TelegramUserRepository(ctx.db).add(ME)
    ctx.secrets.set(KnownSecret.TELEGRAM_BOT_TOKEN, TOKEN)
    bot = bot_from_context(ctx, transport=httpx.MockTransport(fake))
    bot.start()
    deadline = time.time() + 5
    while "running" not in bot.status and time.time() < deadline:
        time.sleep(0.05)
    assert bot.status == "running as @desk_test_bot"
    bot.stop()
    assert not bot.running and bot.status == "stopped"


# ───────────── Demo 1: Telegram → Excel report → file returned ─────────────

def test_demo1_telegram_excel_report_file_returned(ctx, fake, home):  # noqa: F811
    TelegramUserRepository(ctx.db).add(ME, "Johnson")
    plan = json.dumps({"goal": "report", "steps": [
        {"description": "Build the report", "tool": "excel.create_report", "arguments": {
            "source": "Documents/sales.xlsx", "output": "Sales report.xlsx", "title": "Sales",
            "total_columns": ["Amount"],
            "filters": [{"label": "Unpaid invoices", "conditions": [{"column": "Status", "value": "Unpaid"}]}]}}]})
    llm = ScriptedLLM(plan, "Total sales 5,650.73; 4 unpaid invoices worth 1,450.23. Report saved.")
    engine = AgentEngine(ctx, lambda: llm, home=home, policy=default_policy(
        home, ctx.settings.resolved_workspace_dir, ctx.settings.resolved_data_dir))
    api = TelegramAPI(TOKEN, transport=httpx.MockTransport(fake), redactor=ctx.redactor)
    bot = TelegramBot(ctx, api, engine, background=False)
    bot._subscribe()

    bot.handle_update(message("Analyse sales.xlsx in my Documents, total the sales, list unpaid invoices "
                              "and send me the report"))
    [task] = ctx.tasks.list_tasks()
    done = engine.run_task(task.id)

    assert done.status == TaskStatus.COMPLETED
    texts = fake.texts()
    assert texts[0].startswith(f"Task #{task.id} queued")
    assert texts[1] == f"▶ Started task #{task.id}."
    assert texts[2].startswith(f"✅ Task #{task.id} finished") and "1,450.23" in texts[2]
    assert "1 step(s) done" in texts[2] and "Files: Sales report.xlsx" in texts[2]  # the end-of-task report
    [document] = fake.documents()
    assert b'filename="Sales report.xlsx"' in document and b"PK" in document  # a real .xlsx (zip) was sent
    with ctx.db.connection() as conn:
        out = conn.execute("SELECT message_type, content FROM telegram_messages WHERE direction='outbound' "
                           "AND task_id = ? ORDER BY id", (task.id,)).fetchall()
    assert [r["message_type"] for r in out] == ["text", "text", "text", "document"]


def test_failed_task_is_reported_without_files(ctx, fake, home):  # noqa: F811
    TelegramUserRepository(ctx.db).add(ME)
    llm = ScriptedLLM(json.dumps({"goal": "x", "steps": [
        {"description": "Read missing", "tool": "files.read_text", "arguments": {"path": "Documents/none.csv"}}]}))
    engine = AgentEngine(ctx, lambda: llm, home=home, policy=default_policy(
        home, ctx.settings.resolved_workspace_dir, ctx.settings.resolved_data_dir))
    bot = TelegramBot(ctx, TelegramAPI(TOKEN, transport=httpx.MockTransport(fake)), engine, background=False)
    bot._subscribe()
    bot.handle_update(message("read none.csv"))
    [task] = ctx.tasks.list_tasks()
    engine.run_task(task.id)
    assert fake.texts()[-1].startswith(f"⚠️ Task #{task.id} did not finish")
    [diagnostics] = fake.documents()                     # no result files; only the diagnostics zip (20.1)
    assert b"deskagent-diagnostics" in diagnostics and f"task #{task.id}".encode() in diagnostics


# ───────────── Phase 9: memory and breaks over Telegram ─────────────

def test_remember_memories_forget(bot, fake, ctx):
    bot.handle_update(message("/remember My invoices are in Documents\\Billing"))
    assert fake.texts()[-1].startswith("Remembered (#")
    bot.handle_update(message("/memories"))
    assert "Billing" in fake.texts()[-1]
    bot.handle_update(message("/remember my token is sk-abcdefghijklmnopqrstuvwxyz1234"))
    assert "does not store secrets" in fake.texts()[-1]
    bot.handle_update(message("/forget 1"))
    assert "Forgot #1" in fake.texts()[-1]
    bot.handle_update(message("/memories"))
    assert "Nothing remembered" in fake.texts()[-1]


def test_break_and_session_commands(bot, fake, ctx):
    from deskagent.sessions.manager import SessionManager, SessionPlan

    bot.handle_update(message("/session"))
    assert "only in the DeskAgent app" in fake.texts()[-1]
    bot.sessions = SessionManager(ctx, bot.engine)
    bot._subscribe()
    TelegramUserRepository(ctx.db).touch(TelegramUserRepository(ctx.db).by_telegram_id(ME).id)
    bot.handle_update(message("/session"))
    assert "No work session" in fake.texts()[-1]
    bot.handle_update(message("/break 20"))
    assert bot.engine.paused and "safe break until" in fake.texts()[-1].lower()
    assert any(t.startswith("☕ Break") for t in fake.texts())
    bot.handle_update(message("/endbreak"))
    assert not bot.engine.paused and "Break ended" in fake.texts()[-1]
    bot.sessions.start(SessionPlan(total_min=60, work_block_min=30, break_min=10))
    bot.handle_update(message("/session"))
    assert "working until" in fake.texts()[-1]
    bot.sessions.stop()
    assert any(t.startswith("Session report") for t in fake.texts())


def test_screen_command_and_default(bot, fake, ctx):
    bot.handle_update(message("/screen open Notepad and type hello"))
    ctx.preferences.set("agent.screen_default", True, "test")
    bot.handle_update(message("write a shopping list in Notepad"))
    tasks = sorted(ctx.tasks.list_tasks(), key=lambda t: t.id)
    assert [t.on_screen for t in tasks] == [True, True] and "(on screen)" in fake.texts()[-1]


def test_screenmode_command_and_status(bot, fake, ctx):
    bot.handle_update(message("/screenmode on"))
    assert "Screen mode on" in fake.texts()[-1]
    bot.handle_update(message("close notepad"))
    assert ctx.tasks.list_tasks()[0].on_screen and "(on screen)" in fake.texts()[-1]
    bot.handle_update(message("/screenmode off"))
    bot.handle_update(message("list my documents"))
    assert not max(ctx.tasks.list_tasks(), key=lambda t: t.id).on_screen
    bot.handle_update(message("/status"))
    from deskagent import __version__
    assert f"Version: {__version__}" in fake.texts()[-1] and "Screen mode: off" in fake.texts()[-1]


def test_screenshot_command_started_message_and_end_picture(bot, fake, ctx, tmp_path):
    from tests.fakes import FakeDesktop

    bot.handle_update(message("/screenshot"))
    assert "not available" in fake.texts()[-1] and not fake.documents()
    desk = FakeDesktop()
    desk.add_window("Untitled - Notepad", "notepad.exe")
    bot.engine.desktop = desk
    bot._subscribe()
    bot.handle_update(message("/screenshot"))
    assert len(fake.documents()) == 1 and b"The screen right now" in fake.documents()[0]

    bot.handle_update(message("/screenmode on"))
    bot.handle_update(message("/screenshots on"))
    bot.handle_update(message("close notepad"))
    task = max(ctx.tasks.list_tasks(), key=lambda t: t.id)
    ctx.tasks.transition(task.id, TaskStatus.PLANNING)
    assert "▶ Started task #%d on screen" % task.id in fake.texts()[-1]
    ctx.bus.publish("task.step", task_id=task.id, index=0, description="Close Notepad", status="running",
                    observation="")
    bot.engine.current_task = task.id
    bot.handle_update(message("/status"))
    assert "Now: Close Notepad" in fake.texts()[-1]
    ctx.bus.publish("task.result", task_id=task.id, summary="Closed.", ok=True)
    assert len(fake.documents()) == 2 and b"the screen at the end" in fake.documents()[-1]


def test_screenshot_needs_an_approver(ctx, fake):
    TelegramUserRepository(ctx.db).add(ME, "Johnson", can_approve=False)
    api = TelegramAPI(TOKEN, transport=httpx.MockTransport(fake), redactor=ctx.redactor)
    bot = TelegramBot(ctx, api, StubEngine(), background=False)
    bot.handle_update(message("/screenshot"))
    assert not fake.documents()


def test_progress_report_and_diagnostics(bot, fake, ctx):
    import zipfile

    ctx.secrets.set("provider.x", "sk-verysecretvalue1234567890")
    ctx.preferences.set("telegram.bot_token_hint", "123:ABCsecret", "test")
    bot.handle_update(message("/progress 0"))
    assert "off" in fake.texts()[-1]
    bot.handle_update(message("/progress 1"))
    bot.handle_update(message("make a report"))
    task = max(ctx.tasks.list_tasks(), key=lambda t: t.id)
    bot._subscribe()
    bot.__dict__["_progress_marks"] = {task.id: 0.0, ("last", task.id): 0.0}  # it has been running a while
    ctx.bus.publish("task.step", task_id=task.id, index=0, description="Type the data", status="running",
                    observation="")
    assert "⏳ Task #%d" % task.id in fake.texts()[-1] and "Now: Type the data" in fake.texts()[-1]

    bot.handle_update(message("/diagnostics"))
    assert b"diagnostics" in fake.documents()[-1]
    from pathlib import Path

    reports = sorted((Path(ctx.settings.resolved_data_dir) / "diagnostics").glob("*.zip"))
    assert reports
    with zipfile.ZipFile(reports[-1]) as zf:
        everything = "".join(zf.read(n).decode() for n in zf.namelist())
    assert "make a report" in everything and "sk-verysecretvalue" not in everything
    assert "ABCsecret" not in everything


def test_ai_command_lists_and_changes_services(bot, fake, ctx):
    from deskagent.database.providers_repository import ProviderRepository

    repo = ProviderRepository(ctx.db)
    gem = repo.save(provider_id=None, name="Gemini", provider_type="gemini", base_url="", default_model="g",
                    is_enabled=True, is_default=True)
    groq = repo.save(provider_id=None, name="Groq", provider_type="openai_compatible",
                     base_url="https://api.groq.com/openai/v1", default_model="l", is_enabled=True,
                     is_default=False)
    bot.handle_update(message("/ai backup groq"))
    assert "Backups, in order: Groq" in fake.texts()[-1]
    bot.handle_update(message("/ai default groq"))
    assert repo.get(groq).is_default and not repo.get(gem).is_default
    bot.handle_update(message("/ai tokens 1200"))
    assert ctx.preferences.get("ai.max_tokens") == 1200
    bot.handle_update(message("/ai"))
    assert "Groq · l (default" in fake.texts()[-1]


def test_demo_command_and_failure_picture(bot, fake, ctx):
    from tests.fakes import FakeDesktop

    bot.handle_update(message("/demo"))
    task = max(ctx.tasks.list_tasks(), key=lambda t: t.id)
    assert task.on_screen and task.instruction.startswith("[DeskAgent demo]") and "Hands off" in fake.texts()[-1]
    bot.engine.desktop = FakeDesktop()
    bot._subscribe()
    ctx.bus.publish("task.result", task_id=task.id, summary="Failed: something", ok=False)
    assert any(b"the screen at the end" in d for d in fake.documents())
    assert b"deskagent-diagnostics" in fake.documents()[-1]          # 20.1: then the diagnostics, by themselves


# ───────────── 1.8.6: a long prompt arrives as several Telegram messages ─────────────

def _part(text, n):
    update = message(text)
    update["update_id"], update["message"]["message_id"] = n, n
    return update


def test_a_long_prompt_cut_by_telegram_is_one_task(bot, fake, ctx):
    """Tasks #63 and #64: one 5,000-character prompt came as two messages, 0.3 s apart, and became two tasks."""
    first = "Work for 9 hours.\n" + ("x" * 4000) + "\n10. Build these pieces in order."
    second = "a. data/products.csv\nb. loader.py\nThe end."
    bot.handle_update(_part(first, 1))
    assert ctx.tasks.list_tasks() == []                     # held for a moment: more may follow
    bot.handle_update(_part(second, 2))
    [task] = ctx.tasks.list_tasks()
    assert task.instruction == first + "\n" + second       # both parts, in order, one task
    assert "2 parts" in fake.texts()[-1] and "joined as one task" in fake.texts()[-1]


def test_three_parts_are_joined_too(bot, ctx):
    long_part = "y" * 3900
    bot.handle_update(_part(long_part, 1))
    bot.handle_update(_part(long_part, 2))
    assert ctx.tasks.list_tasks() == []                     # the second is long as well: still waiting
    bot.handle_update(_part("last bit", 3))
    [task] = ctx.tasks.list_tasks()
    assert task.instruction == f"{long_part}\n{long_part}\nlast bit"


def test_a_long_message_with_no_second_part_starts_after_a_short_wait(bot, ctx):
    bot.split_wait = 0.05
    bot.handle_update(_part("z" * 3800, 1))
    assert ctx.tasks.list_tasks() == []
    for _ in range(100):
        time.sleep(0.05)
        if ctx.tasks.list_tasks():
            break
    [task] = ctx.tasks.list_tasks()
    assert task.instruction == "z" * 3800


def test_short_messages_still_start_at_once_and_stay_separate(bot, ctx):
    bot.handle_update(_part("first job", 1))
    bot.handle_update(_part("second job", 2))
    assert sorted(t.instruction for t in ctx.tasks.list_tasks()) == ["first job", "second job"]


def test_the_command_of_a_long_message_leads_the_task(bot, ctx):
    bot.handle_update(_part("/plan " + "p" * 3600, 1))
    bot.handle_update(_part("and the rest", 2))
    [task] = ctx.tasks.list_tasks()
    assert task.mode == "plan" and task.instruction.endswith("\nand the rest")
