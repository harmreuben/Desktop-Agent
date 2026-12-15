"""7.0–20.0 (Windows): pop-ups, Outlook, invoices, talking to a running job, spoken reports, projects over days,
teaching by showing, recipe files and starters, self-review, the team folder and the control panel."""

import json
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from deskagent.core.errors import ApprovalRequired, EnvironmentProblem, PermissionDenied
from tests.integration.test_engine_and_api import home, make_engine  # noqa: F401
from tests.integration.test_screen_mode import plan
from tests.integration.test_tools_and_planner import ScriptedLLM


def _tool_ctx(home, tmp_path, desktop=None, approved=False):  # noqa: F811
    from tests.integration.test_v3_features import _tool_ctx as base

    ctx = base(home, tmp_path, desktop=desktop, approved=approved)
    ctx.visible_pointer = True
    return ctx


class Engine:
    """Stands in for the agent engine in bot tests."""

    def __init__(self, llm=None, desktop=None):
        from tests.integration.test_telegram import StubEngine

        self.stub = StubEngine()
        self.current_task, self.paused, self.desktop = None, False, desktop
        self.told = []
        self.llm_factory = (lambda: llm) if llm is not None else None

    def __getattr__(self, name):
        return getattr(self.stub, name)

    def tell(self, text, task_id=None):
        if self.current_task:
            self.told.append(text)
        return self.current_task


def _bot(ctx, engine=None):
    from deskagent.database.telegram_repository import TelegramUserRepository
    from deskagent.telegram.api import TelegramAPI
    from deskagent.telegram.bot import TelegramBot
    from tests.integration.test_telegram import ME, TOKEN, FakeTelegram

    fake = FakeTelegram()
    TelegramUserRepository(ctx.db).add(ME, "Johnson", can_approve=True)
    bot = TelegramBot(ctx, TelegramAPI(TOKEN, transport=httpx.MockTransport(fake), redactor=ctx.redactor),
                      engine or Engine(), background=False)
    return bot, fake, ME


_ids = iter(range(20_000, 90_000))


def say(bot, me, text):
    n = next(_ids)
    bot.handle_update({"update_id": n, "message": {
        "message_id": n, "date": int(time.time()), "text": text,
        "from": {"id": me, "first_name": "Johnson", "is_bot": False}, "chat": {"id": me, "type": "private"},
        "entities": [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}]
        if text.startswith("/") else []}})


def last(fake):
    return fake.texts()[-1]


# ───────────── 7.0: pop-ups ─────────────
def _box(title, buttons, texts=()):
    from deskagent.computer.backend import ControlInfo
    from tests.fakes import FakeDesktop

    fake = FakeDesktop()
    fake.add_window("Book1 - Excel", "excel.exe")
    handle = fake.add_window(title, "excel.exe")
    fake.windows[handle]["controls"] = [ControlInfo(b, "Button", rect=(100 + 90 * i, 300, 180 + 90 * i, 330))
                                        for i, b in enumerate(buttons)]
    fake.window_texts = lambda h: list(texts) if h == handle else []
    return fake


def test_a_tip_box_is_closed_with_its_gentlest_button(home, tmp_path):  # noqa: F811
    from deskagent.tools.visible_popups import HandlePopup

    fake = _box("Microsoft Excel", ["Got it", "Learn more"], ["Tip: try the new Copilot pane."])
    result = HandlePopup().run(HandlePopup().parse_args({}), _tool_ctx(home, tmp_path, desktop=fake))
    assert result.ok and "“Got it”" in result.observation


@pytest.mark.parametrize("title,buttons,texts", [
    ("Microsoft Excel", ["Save", "Don't Save", "Cancel"], ["Want to save your changes to Book1?"]),
    ("Confirm", ["OK", "Cancel"], ["This will permanently delete 3 files."]),
    ("Update available", ["Install now", "Later"], ["A new version is ready to install."]),
])
def test_a_box_that_asks_a_real_question_is_never_answered(home, tmp_path, title, buttons, texts):  # noqa: F811
    from deskagent.tools.visible_popups import HandlePopup

    fake = _box(title, buttons, texts)
    with pytest.raises(EnvironmentProblem, match="only the user should decide"):
        HandlePopup().run(HandlePopup().parse_args({}), _tool_ctx(home, tmp_path, desktop=fake))
    assert not any(entry[0] in ("click", "invoke") for entry in fake.log)


# ───────────── 8.0: Outlook and invoices ─────────────
def test_outlook_addresses_and_the_approval_name_the_service(home, tmp_path):  # noqa: F811
    from deskagent.tools.visible_email import SendEmail, compose_url

    tool = SendEmail()
    args = tool.parse_args({"to": ["a@b.co"], "subject": "Rent", "body": "Paid.", "service": "outlook"})
    assert compose_url(args).startswith("https://outlook.live.com/mail/0/deeplink/compose?to=a@b.co&subject=Rent")
    work = tool.parse_args({"to": ["a@b.co"], "subject": "x", "body": "y", "service": "outlook-work"})
    assert compose_url(work).startswith("https://outlook.office.com/mail/deeplink/compose?")
    with pytest.raises(ApprovalRequired) as asked:
        tool.run(args, _tool_ctx(home, tmp_path))
    assert "from Outlook to a@b.co" in asked.value.summary


def test_an_invoice_has_formulas_and_checked_totals():
    from datetime import date

    from deskagent.tools.visible_invoice import MakeInvoice, rows_for, totals

    args = MakeInvoice().parse_args({
        "customer": "Wanjiku Stores", "invoice_number": "INV-007", "path": "inv.xlsx", "vat_percent": 16,
        "lines": [{"description": "Rent, unit A2", "quantity": 1, "unit_price": 12000},
                  {"description": "Water", "quantity": 8.5, "unit_price": 100}]})
    rows = rows_for(args, date(2026, 12, 13))
    assert rows[0] == ["INVOICE", "", "", "INV-007"] and rows[3][3] == "2026-12-27"
    assert rows[6] == ["Rent, unit A2", "1", "12000", "=B7*C7"] and rows[7][3] == "=B8*C8"
    assert rows[9][3] == "=SUM(D7:D8)" and rows[10][3] == "=ROUND(D10*16/100,2)" and rows[11][3] == "=D10+D11"
    subtotal, vat, total = totals(args)
    assert (str(subtotal), str(vat), str(total)) == ("12850.00", "2056.00", "14906.00")


def test_a_saved_invoice_is_read_back(tmp_path):
    from openpyxl import Workbook

    from deskagent.tools.visible_invoice import MakeInvoice, check_saved, rows_for

    args = MakeInvoice().parse_args({"customer": "C", "invoice_number": "1", "path": "x.xlsx",
                                     "lines": [{"description": "Item", "quantity": 2, "unit_price": 5}]})
    book = Workbook()
    for row in rows_for(args):
        book.active.append(row or [None])
    book.save(tmp_path / "ok.xlsx")
    assert check_saved(tmp_path / "ok.xlsx", args) is None
    book.active["D7"] = "10"
    book.save(tmp_path / "bad.xlsx")
    assert "D7" in check_saved(tmp_path / "bad.xlsx", args)


# ───────────── 11.0: talk to it ─────────────
def test_what_you_tell_a_running_job_reaches_its_next_round(ctx, home):  # noqa: F811
    llm = ScriptedLLM(plan(("Read", "files.read_text", {"path": "Documents/sales.csv"})), "Done.")
    engine = make_engine(ctx, home, llm)
    task = ctx.tasks.create_task("read sales", "desktop")
    engine.current_task = task.id
    assert engine.tell("use the second sheet instead") == task.id
    engine.current_task = None
    engine.run_task(task.id)
    assert "MESSAGE FROM THE USER: use the second sheet instead" in llm.calls[0][1].content
    assert any(log["event"] == "task.told" for log in ctx.tasks.logs(task.id))


def test_tell_and_spoken_commands(ctx):
    engine = Engine()
    bot, fake, me = _bot(ctx, engine)
    say(bot, me, "/tell stop using Notepad")
    assert "No task is running" in last(fake)
    engine.current_task = 7
    say(bot, me, "/tell stop using Notepad")
    assert engine.told == ["stop using Notepad"] and "task #7" in last(fake)
    user = SimpleNamespace(can_approve=True, id=1)
    m = SimpleNamespace(chat_id=me, user_id=me)
    assert bot.voice_command(m, user, "Pause.", "t") and engine.stub.paused
    assert bot.voice_command(m, user, "tell it to use VS Code", "t") and engine.told[-1] == "tell it to use VS Code"
    assert not bot.voice_command(m, user, "Open Excel and make a budget", "t")


def test_spoken_reports_go_through_windows_speech_without_the_text_on_the_command_line(tmp_path):
    from deskagent.ai import speech

    seen = []

    def runner(command):
        seen.append(command)
        Path(command[-1]).write_bytes(b"RIFF....WAVE") if command[-1].endswith(".wav") else None
        text_file = Path(command[command.index("-File") + 2])
        seen.append(text_file.read_text(encoding="utf-8"))
        return SimpleNamespace(returncode=0)

    path = speech.speech_file("Task 5 done ✅ see C:\\Users\\kariu\\x.xlsx & https://x.y", tmp_path / "a.wav", runner)
    assert path.read_bytes().startswith(b"RIFF")
    assert "x.xlsx" not in " ".join(seen[0]) and seen[1] == "Task 5 done see a file a link"


# ───────────── 10.0 and 20.0: projects ─────────────
def test_a_project_is_planned_approved_run_day_by_day_and_remembered(ctx):
    llm = ScriptedLLM(json.dumps({"parts": ["Make the data files", "Write the money module", "Test and report"]}))
    engine = Engine(llm=llm)
    bot, fake, me = _bot(ctx, engine)
    say(bot, me, "/project new nyumba | build the Nyumba Rentals app | 3 | 09:00 | 2")
    assert "Day 2: Write the money module" in last(fake) and "/project approve nyumba" in last(fake)
    assert "<untrusted_data>\nbuild the Nyumba Rentals app" in llm.calls[0][1].content
    assert bot.run_due_projects(datetime(2026, 12, 14, 10, 0)) == []          # not approved: nothing runs
    say(bot, me, "/project approve nyumba")
    assert bot.run_due_projects(datetime(2026, 12, 14, 8, 0)) == []           # before its time
    first = bot.run_due_projects(datetime(2026, 12, 14, 9, 5))
    assert len(first) == 1
    task = ctx.tasks.get(first[0])
    assert "Work for 120 minutes" in task.instruction and "TODAY'S PART: Make the data files" in task.instruction
    assert bot.run_due_projects(datetime(2026, 12, 14, 11, 0)) == []          # once a day
    bot.after_result(first[0], True, "Made units.csv and payments.csv.", None, None)
    second = bot.run_due_projects(datetime(2026, 12, 15, 9, 1))
    assert "Day 1: Made units.csv" in ctx.tasks.get(second[0]).instruction
    bot.after_result(second[0], False, "Ran out of time.", None, None)       # not done: the same day again
    third = bot.run_due_projects(datetime(2026, 12, 16, 9, 1))
    assert "TODAY'S PART: Write the money module" in ctx.tasks.get(third[0]).instruction
    say(bot, me, "/project history nyumba")
    assert "Made units.csv" in last(fake) and "did not finish" in last(fake)


def test_project_input_is_checked():
    from deskagent.sessions import projects as pj

    assert pj.parse("shop | sell things")[2:4] == (5, datetime(2000, 1, 1, 9, 0).time())
    for bad in ("bad name! | x", "shop", "shop | x | 99", "shop | x | 3 | 25:00", "shop | x | 3 | 09:00 | 20"):
        with pytest.raises(PermissionDenied):
            pj.parse(bad)


# ───────────── 12.0: teach by showing ─────────────
def test_teaching_notes_windows_not_keys_and_writes_a_recipe(ctx):
    from tests.fakes import FakeDesktop

    desk = FakeDesktop()
    desk.add_window("Downloads - File Explorer", "explorer.exe")
    llm = ScriptedLLM("Open File Explorer at Downloads, open the newest statement in Excel, and total column C.")
    engine = Engine(llm=llm, desktop=desk)
    bot, fake, me = _bot(ctx, engine)
    say(bot, me, "/teach start mpesa")
    recorder = bot._recorder
    recorder.stop()
    recorder.events.clear()
    recorder.look()
    desk.add_window("statement.xlsx - Excel", "excel.exe")
    recorder.look()
    recorder.look()                              # the same window again is not a new event
    assert [e["process"] for e in recorder.events] == ["explorer.exe", "excel.exe"]
    say(bot, me, "/teach stop")
    assert "Downloads - File Explorer" in llm.calls[0][1].content and "Recipe “mpesa”" in last(fake)
    say(bot, me, "/teach save")
    assert ctx.preferences.get("telegram.recipes")["mpesa"].startswith("Open File Explorer at Downloads")


# ───────────── 13.0 and 18.0: recipe files and starters ─────────────
def test_recipe_files_are_shown_in_full_before_install_and_starters_install(ctx, tmp_path):
    from deskagent.sessions import recipes as rc

    bot, fake, me = _bot(ctx)
    say(bot, me, "/recipe starters")
    assert "payroll-prep" in last(fake) and "mpesa-summary" in last(fake)
    say(bot, me, "/recipe starter payroll-prep")
    assert "never guess a rate" in ctx.preferences.get("telegram.recipes")["payroll-prep"]
    shared = rc.export(tmp_path / f"weekly{rc.SUFFIX}", "weekly", "Make the weekly sales summary.")
    m = SimpleNamespace(chat_id=me, user_id=me)
    assert bot.received_recipe_file(m, shared)
    assert "It says, in full:\n\nMake the weekly sales summary." in last(fake)
    assert "weekly" not in ctx.preferences.get("telegram.recipes")
    say(bot, me, "/recipe install weekly")
    assert ctx.preferences.get("telegram.recipes")["weekly"] == "Make the weekly sales summary."
    (tmp_path / f"bad{rc.SUFFIX}").write_text('{"name": "x"}')
    with pytest.raises(PermissionDenied):
        rc.read_file(tmp_path / f"bad{rc.SUFFIX}")


def test_the_audit_trail_is_readable_from_the_phone(ctx):
    bot, fake, me = _bot(ctx)
    ctx.audit.record("recipe.added", actor="telegram:1", source="telegram")
    say(bot, me, "/audit 5")
    assert "recipe.added" in last(fake)


# ───────────── 19.0: self-review ─────────────
def test_self_review_proposes_lessons_that_are_added_only_after_yes(ctx, home):  # noqa: F811
    from deskagent.orchestration.engine import LESSONS_KEY

    make_engine(ctx, home, ScriptedLLM(*[plan(("Read", "files.read_text", {"path": "Documents/nope.txt"}))] * 4)) \
        .run_task(ctx.tasks.create_task("read nope", "desktop").id)
    answer = json.dumps({"findings": ["Files are read by a wrong name."],
                         "lessons": [{"tool": "files.read_text", "error": "not found", "fix": "list the folder first"}],
                         "settings": ["Add a backup AI."]})
    llm = ScriptedLLM(answer)
    bot, fake, me = _bot(ctx, Engine(llm=llm))
    say(bot, me, "/selfreview")
    assert "nope.txt" in llm.calls[0][1].content and "list the folder first" in last(fake)
    assert not any(x.get("reviewed") for x in ctx.preferences.get(LESSONS_KEY, []) or [])
    say(bot, me, "/selfreview apply")
    assert any(x.get("reviewed") and x["fix"] == "list the folder first" for x in ctx.preferences.get(LESSONS_KEY))


# ───────────── 9.0, 17.0, 20.0: the team folder ─────────────
def test_team_files_must_carry_the_team_signature(tmp_path):
    from deskagent.sessions import team as tm

    a = tm.Team(tmp_path, "k" * 24, "pc1")
    a.write_status({"state": "free"})
    forged = tm.Team(tmp_path, "x" * 24, "pc9")
    forged.write_status({"state": "free"})
    forged.hand_off("pc1", "delete everything", 1, 1)
    assert [s["pc"] for s in a.statuses()] == ["pc1"]
    assert a.take_jobs() == []                               # a job not signed with the team key is ignored


def test_two_pcs_share_status_lessons_and_hand_jobs_over(ctx, tmp_path):
    from deskagent.orchestration.engine import LESSONS_KEY

    team_dir = tmp_path / "OneDrive" / "team"
    team_dir.mkdir(parents=True)
    if ctx.secrets is None:
        pytest.skip("no secret store in this test context")
    bot, fake, me = _bot(ctx)
    ctx.preferences.set("telegram.pc_name", "pc1", "test")
    ctx.preferences.set(LESSONS_KEY, [{"tool": "code.run", "error": "py not found", "fix": "use python"}], "test")
    say(bot, me, f"/team on {team_dir}")
    assert "Settings → Team folder" in last(fake)                 # no code yet: it is never sent through chat
    from deskagent.sessions import team as tm

    code = tm.new_key()
    ctx.secrets.set(tm.KEY_NAME, code)                            # typed in Settings on each PC
    say(bot, me, f"/team on {team_dir}")
    assert "Team folder ON for pc1" in last(fake) and code not in " ".join(fake.texts())
    other = tm.Team(team_dir, code, "pc2")                   # the second PC, with the code it was given
    other.write_status({"state": "working", "task": "nyumba tests", "version": "20.0.0", "queued": 0})
    other.share_lessons([{"tool": "desktop.write_file", "error": "replace", "fix": "open and type over"}])
    job = other.hand_off("pc1", "Run the tests in nyumba-rentals and report.", me, me)
    bot.team_tick()
    assert any(x["tool"] == "desktop.write_file" and x.get("shared") for x in ctx.preferences.get(LESSONS_KEY))
    assert any(x["tool"] == "code.run" for x in other.others_lessons())
    task = next(t for t in ctx.tasks.list_tasks() if "Run the tests in nyumba-rentals" in t.instruction)
    say(bot, me, "/team")
    assert "pc2: working" in last(fake) and "nyumba tests" in last(fake)
    bot.after_result(task.id, True, "12 tests passed.", None, None)
    result = other.take_results()
    assert result[0]["id"] == job and result[0]["summary"] == "12 tests passed."
    say(bot, me, "/handoff pc2 check the dashboard")
    assert other.take_jobs()[0]["text"] == "check the dashboard"


# ───────────── 15.0: the control panel ─────────────
def test_the_control_panel_needs_the_token_and_shows_the_pcs(ctx):
    from fastapi.testclient import TestClient

    from deskagent.api.server import create_api, ensure_token, panel_address

    if ctx.secrets is None:
        pytest.skip("no secret store in this test context")
    token = ensure_token(ctx)
    ctx.preferences.set("telegram.recipes", {"rent-report": "Total the rent."}, "test")
    client = TestClient(create_api(ctx, None))
    page = client.get("/panel")
    assert page.status_code == 200 and "DeskAgent control panel" in page.text and token not in page.text
    assert client.get("/panel/data").status_code == 401
    data = client.get("/panel/data", headers={"Authorization": f"Bearer {token}"}).json()
    assert data["pcs"][0]["this"] and data["recipes"] == ["rent-report"]
    made = client.post("/panel/recipe/rent-report", headers={"Authorization": f"Bearer {token}"})
    assert made.status_code == 201 and ctx.tasks.get(made.json()["id"]).instruction == "Total the rent."
    assert panel_address(ctx).startswith("http://127.0.0.1:") and panel_address(ctx).endswith(f"/panel#t={token}")


def test_excel_ribbon_letters_are_refused_in_another_language():
    from deskagent.tools.visible_code import ribbon_letters_ok

    ribbon_letters_ok("en-us")
    ribbon_letters_ok("")
    with pytest.raises(EnvironmentProblem, match="fr-fr.*click_described"):
        ribbon_letters_ok("fr-fr")


# ───────────── from self-test #83 on the main PC ─────────────
def test_excel_start_screen_is_left_for_a_blank_workbook_before_typing(home, tmp_path):  # noqa: F811
    from deskagent.tools.visible_files import TypeTable
    from tests.fakes import FakeDesktop

    class StartScreen(FakeDesktop):
        def press(self, keys):
            super().press(keys)
            window = self.windows.get(self.active)
            if window and window["title"] == "Excel" and list(keys) == ["escape"]:
                window["title"] = "Book1 - Excel"

    fake = StartScreen()
    fake.add_window("Excel", "excel.exe")
    ctx = _tool_ctx(home, tmp_path, desktop=fake)
    result = TypeTable().run(TypeTable().parse_args({"window_title": "Excel", "rows": [["Item", "Amount"]]}), ctx)
    assert "Book1 - Excel" in result.observation
    keys = [entry[1] for entry in fake.log if entry[0] == "press"]
    assert keys.index(("escape",)) < keys.index(("tab",))      # out of the start screen before any cell


def test_excel_stuck_on_its_start_screen_types_nothing(home, tmp_path, monkeypatch):  # noqa: F811
    from deskagent.tools import visible_files as vf
    from tests.fakes import FakeDesktop

    monkeypatch.setattr(vf, "_wait_for_document", lambda ctx, owner: owner)
    fake = FakeDesktop()
    fake.add_window("Excel", "excel.exe")
    with pytest.raises(EnvironmentProblem, match="start screen"):
        vf.TypeTable().run(vf.TypeTable().parse_args({"window_title": "Excel", "rows": [["a"]]}),
                           _tool_ctx(home, tmp_path, desktop=fake))
    assert not any(entry[0] == "type" for entry in fake.log)


def test_vs_code_text_in_an_old_unsaved_file_is_never_saved(home, tmp_path):  # noqa: F811
    from deskagent.tools import visible_files as vf
    from tests.fakes import FakeDesktop

    fake = FakeDesktop()
    handle = fake.add_window("● import os • Untitled-2 - Visual Studio Code", "code.exe")
    ctx = _tool_ctx(home, tmp_path, desktop=fake)
    window = next(w for w in fake.list_windows() if w.handle == handle)
    code = "total = sum(range(1, 11))\nprint(total)\n"
    with pytest.raises(EnvironmentProblem, match="another unsaved file"):
        vf._typed_into_this_file(ctx, window, code)
    assert vf._wait_for_clean_untitled(ctx, window, seconds=0) is None    # a changed old file is not "new"
    fake.windows[handle]["title"] = "● total = sum(range(1, 11)) • Untitled-3 - Visual Studio Code"
    assert vf._typed_into_this_file(ctx, window, code).title.startswith("● total")
    fake.windows[handle]["title"] = "● Untitled-3 - selftest - Visual Studio Code"   # names, not first lines
    assert vf._typed_into_this_file(ctx, window, code) is not None
    fake.windows[handle]["title"] = "Untitled-3 - selftest - Visual Studio Code"
    assert vf._wait_for_clean_untitled(ctx, window, seconds=0) is not None


def test_the_self_test_checks_python_in_the_terminal_on_its_own():
    from deskagent.ai.selftest import checks

    names = [c[0] for c in checks("1")]
    assert names.index("Terminal: Python answers") < names.index("Terminal: run the VS Code file")
    assert checks("1")[names.index("Terminal: Python answers")][2]["command"] == ["python", "--version"]


def test_a_windows_popup_over_a_close_button_is_dismissed_but_apps_are_not(home, tmp_path):  # noqa: F811
    from deskagent.tools.visible_close import _dismiss_windows_popup
    from tests.fakes import FakeDesktop

    fake = FakeDesktop()
    code = fake.add_window("USAGE.md - kinyozi-bookings - Visual Studio Code", "code.exe")
    fake.add_window("Pop-upHost", "explorer.exe")                     # in front, over the close button
    ctx = _tool_ctx(home, tmp_path, desktop=fake)
    window = next(w for w in fake.list_windows() if w.handle == code)
    assert _dismiss_windows_popup(ctx, window) and ("press", ("escape",)) in fake.log
    fake.log.clear()
    fake.add_window("Inbox - Google Chrome", "chrome.exe")            # your own app in front: left alone
    assert not _dismiss_windows_popup(ctx, window) and not fake.log


# ───────────── 20.0.5: saved projects run one after another, and on a schedule ─────────────
def test_save_a_sent_project_then_a_line_up_runs_them_one_after_another(ctx):
    bot, fake, me = _bot(ctx)
    long_prompt = "Work for 10 hours on this project. PROJECT: Boda Sacco " + "x" * 3900
    from deskagent.database.telegram_repository import TelegramUserRepository

    user = next(u for u in TelegramUserRepository(ctx.db).list() if u.telegram_user_id == me)
    first = ctx.tasks.create_task(long_prompt, "telegram", telegram_user_ref=user.id)
    say(bot, me, "/save boda-sacco")
    assert "Saved task #" in last(fake) and ctx.preferences.get("telegram.recipes")["boda-sacco"] == long_prompt
    second = ctx.tasks.create_task("Work for 5 hours on Maji Bills", "telegram", telegram_user_ref=user.id)
    say(bot, me, f"/save maji {second.id}")
    say(bot, me, "/lineup add boda-sacco maji")
    assert "1. boda-sacco" in last(fake) and "2. maji" in last(fake)
    say(bot, me, "/lineup start")
    assert "Line-up 1 of 2: “boda-sacco” started as task #" in last(fake)
    run1 = int(last(fake).rsplit("#", 1)[1].rstrip("."))
    assert ctx.tasks.get(run1).instruction == long_prompt
    bot.after_result(run1, False, "Ended with problems.", None, None)          # did not finish: the next one starts
    assert "Line-up 2 of 2: “maji”" in last(fake)
    run2 = int(last(fake).rsplit("#", 1)[1].rstrip("."))
    bot.after_result(run2, True, "Done.", None, None)
    assert "Line-up finished" in last(fake) and "1. boda-sacco: ✗" in last(fake) and "2. maji: ✓" in last(fake)
    assert first.id != run1


def test_cancelling_a_line_up_task_stops_the_line_up(ctx):
    bot, fake, me = _bot(ctx)
    ctx.preferences.set("telegram.recipes", {"a": "Job A", "b": "Job B"}, "test")
    say(bot, me, "/lineup add a b")
    say(bot, me, "/lineup start")
    run1 = int(last(fake).rsplit("#", 1)[1].rstrip("."))
    tasks_before = len(ctx.tasks.list_tasks())
    bot.after_result(run1, False, "Cancelled: emergency stop", None, None)
    assert "Line-up stopped" in last(fake) and len(ctx.tasks.list_tasks()) == tasks_before
    say(bot, me, "/lineup start")                                              # carries on with the next one
    assert "Line-up 2 of 2: “b”" in last(fake)


def test_a_schedule_can_start_the_line_up_or_a_saved_project(ctx):
    from datetime import datetime

    bot, fake, me = _bot(ctx)
    ctx.preferences.set("telegram.recipes", {"maji": "Work for 5 hours on Maji Bills"}, "test")
    say(bot, me, "/lineup add maji")
    say(bot, me, "/schedule add daily 21:00 lineup")
    say(bot, me, "/schedule add daily 22:00 project maji")
    say(bot, me, "/schedule add daily 23:00 project nothing-saved")
    say(bot, me, "/schedule on")
    bot.run_due_schedules(datetime(2026, 12, 15, 21, 1))
    assert "Line-up 1 of 1: “maji”" in " ".join(fake.texts())
    started = bot.run_due_schedules(datetime(2026, 12, 15, 22, 1))
    assert ctx.tasks.get(started[0]).instruction == "Work for 5 hours on Maji Bills"
    assert bot.run_due_schedules(datetime(2026, 12, 15, 23, 1)) == []
    assert "no saved project called “nothing-saved”" in last(fake)


def test_the_panel_shows_the_line_up(ctx):
    from deskagent.api.panel import panel_data

    ctx.preferences.set("lineup.items", ["a", "b"], "test")
    ctx.preferences.set("lineup.state", {"active": True, "index": 1, "task_id": 9,
                                         "done": [{"index": 0, "task_id": 8, "ok": True}]}, "test")
    data = panel_data(ctx, None)
    assert data["lineup"] == {"active": True, "items": [{"name": "a", "state": "done"},
                                                        {"name": "b", "state": "running"}]}


# ───────────── 20.1 ─────────────
def test_a_file_with_the_same_name_in_another_project_is_not_taken_for_this_one():
    from pathlib import PureWindowsPath as P

    from deskagent.tools.visible_files import title_shows_file

    target = P(r"C:\Users\kariu\Documents\DeskAgent\boda-sacco\sacco\db.py")
    assert not title_shows_file("db.py - maji-bills - Visual Studio Code", target)          # task #89's mistake
    assert not title_shows_file(r"C:\Users\kariu\Documents\DeskAgent\maji-bills\maji\db.py - maji-bills - "
                                "Visual Studio Code", target)
    assert title_shows_file("● db.py - boda-sacco - Visual Studio Code", target)
    assert title_shows_file(r"C:\Users\kariu\Documents\DeskAgent\boda-sacco\sacco\db.py - boda-sacco - "
                            "Visual Studio Code", target)


def test_vs_code_settings_show_full_paths_and_never_block_a_save():
    from deskagent.tools.visible_code import VSCODE_SETTINGS

    assert "${activeEditorLong}" in VSCODE_SETTINGS["window.title"]
    assert VSCODE_SETTINGS["files.saveConflictResolution"] == "overwriteFileOnDisk"


def test_code_is_pasted_in_vs_code_only_when_switched_on(home, tmp_path):  # noqa: F811
    from types import SimpleNamespace

    from deskagent.tools import visible_files as vf
    from tests.fakes import FakeDesktop

    fake = FakeDesktop()
    handle = fake.add_window("db.py - shop - Visual Studio Code", "code.exe")
    ctx = _tool_ctx(home, tmp_path, desktop=fake)
    prefs = {}
    ctx.code = SimpleNamespace(roots=SimpleNamespace(_prefs=SimpleNamespace(get=lambda k, d=None: prefs.get(k, d))))
    window = next(w for w in fake.list_windows() if w.handle == handle)
    code = "def total(rows):\n    return sum(r['amount'] for r in rows)\n"
    assert not vf.paste_code(ctx, window)                                     # off unless you switch it on
    prefs[vf.PASTE_KEY] = "paste"
    assert vf.paste_code(ctx, window)
    with ctx.desktop_lock.hold("agent"):
        vf.type_code_lines(ctx, window, code)
    assert any(e[0] == "paste" for e in fake.log)
    notepad = fake.add_window("notes.txt - Notepad", "notepad.exe")
    assert not vf.paste_code(ctx, next(w for w in fake.list_windows() if w.handle == notepad))   # only VS Code


def test_paste_check_and_autodiag_commands(ctx):
    bot, fake, me = _bot(ctx)
    say(bot, me, "/paste on")
    assert ctx.preferences.get("typing.code_files") == "paste"
    say(bot, me, "/paste off")
    assert ctx.preferences.get("typing.code_files") == "type"
    say(bot, me, "/check")
    task = ctx.tasks.list_tasks()[0]
    assert task.instruction.startswith("Work for 30 minutes on this check project")


def test_diagnostics_arrive_by_themselves_after_a_job_with_problems(ctx, monkeypatch, tmp_path):
    bot, fake, me = _bot(ctx)
    sent = []
    monkeypatch.setattr(bot, "send_file", lambda chat, path, caption, *a, **k: sent.append((path, caption)))
    bot.after_result(5, True, "All done.", me, me, 0)
    bot.after_result(6, False, "Cancelled: you stopped it", me, me, 0)
    assert sent == []                                       # a clean job and a job you cancelled send nothing
    bot.after_result(7, True, "Finished, with 2 problem(s) not solved", me, me, 2)
    bot.after_result(8, False, "Failed (logic): boom", me, me, 0)
    assert len(sent) == 2 and "task #7" in sent[0][1] and sent[0][0].name.startswith("deskagent-diagnostics")
    say(bot, me, "/autodiag off")
    bot.after_result(9, False, "Failed (logic): boom", me, me, 0)
    assert len(sent) == 2
