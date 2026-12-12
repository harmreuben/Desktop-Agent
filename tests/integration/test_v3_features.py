"""3.0: carry on past failures, the second PC's fixes, and reach across the whole PC."""

import json
from pathlib import Path

import pytest

from deskagent.core.errors import ApprovalRequired, ApprovalTimedOut, PermissionDenied
from deskagent.core.task_state import TaskStatus
from deskagent.security.file_access import default_policy
from deskagent.tools.base import ToolContext
from deskagent.tools.builtin import default_registry
from tests.integration.test_engine_and_api import home, make_engine  # noqa: F401
from tests.integration.test_screen_mode import plan
from tests.integration.test_tools_and_planner import ScriptedLLM


# ───────────── the AI's replies ─────────────
def test_common_json_slips_are_mended():
    from deskagent.ai.planner import extract_json

    reply = '{"goal": "g", "steps": [{"description": "d", "tool": "agent.reply", "arguments": {"text": "a, ]"},},],}'
    assert extract_json(reply)["steps"][0]["arguments"]["text"] == "a, ]"
    assert extract_json('{“goal”: "g"}') == {"goal": "g"}


def test_an_unusable_ai_reply_is_asked_again_instead_of_ending_the_task(ctx, home):  # noqa: F811
    good = plan(("Read", "files.read_text", {"path": "Documents/sales.csv"}))
    llm = ScriptedLLM(*["not json"] * 4, good, "Read it.")  # one whole planning attempt fails, the next works
    engine = make_engine(ctx, home, llm)
    engine.PLAN_RETRY_WAIT = 0
    done = engine.run_task(ctx.tasks.create_task("read sales", "desktop").id)
    assert done.status == TaskStatus.COMPLETED, done.error_message
    assert any(log["event"] == "task.plan_retry" for log in ctx.tasks.logs(done.id))


def test_hours_and_minutes_are_added_up():
    from deskagent.orchestration.engine import requested_minutes

    assert requested_minutes("Work for 6 hours 20 minutes on it") == 380
    assert requested_minutes("for 2 hours and 15 mins") == 135
    assert requested_minutes("Work for 9 hours") == 540


# ───────────── long jobs ─────────────
def test_a_timed_job_is_never_cut_into_parts(ctx, home):  # noqa: F811
    first = json.dumps({"goal": "g", "continue_after": False, "next_task": "Now write the second file.",
                        "steps": [{"description": "Read", "tool": "files.read_text",
                                   "arguments": {"path": "Documents/sales.csv"}}]})
    llm = ScriptedLLM(first, plan(("Read again", "files.read_text", {"path": "Documents/sales.csv"})), "Done.")
    done = make_engine(ctx, home, llm, answer="approve").run_task(
        ctx.tasks.create_task("Work for 30 minutes on the sales", "desktop").id)
    assert done.status == TaskStatus.COMPLETED
    assert "Carry straight on, in this same task, with: Now write the second file." in llm.calls[1][1].content
    assert [t.id for t in ctx.tasks.list_tasks()] == [done.id]  # no follow-up task was made


def test_a_follow_up_part_carries_the_whole_original_request(ctx, home):  # noqa: F811
    rules = "RULES: never use pytest. " * 40 + "LAST RULE: keep files short."
    first = json.dumps({"goal": "g", "continue_after": False, "next_task": "Part two.",
                        "steps": [{"description": "Read", "tool": "files.read_text",
                                   "arguments": {"path": "Documents/sales.csv"}}]})
    llm = ScriptedLLM(first, "Part one done.")
    ctx.preferences.set("agent.max_followups", 3, "test")
    make_engine(ctx, home, llm, answer="approve").run_task(
        ctx.tasks.create_task(f"Build it. {rules}", "desktop").id)
    follow = max(ctx.tasks.list_tasks(), key=lambda t: t.id)
    assert follow.instruction.startswith("Part two.") and "LAST RULE: keep files short." in follow.instruction


def test_no_answer_to_an_approval_skips_that_action_and_carries_on(ctx, home):  # noqa: F811
    (home / "Documents" / "old.txt").write_text("x")
    llm = ScriptedLLM(plan(("Delete old", "files.delete", {"path": "Documents/old.txt"})),
                      plan(("Read sales", "files.read_text", {"path": "Documents/sales.csv"})),
                      "Read the sales; the delete was not done.")
    engine = make_engine(ctx, home, llm, answer=None)

    def nobody_answers(task_id, step_id, action, summary, details, token):
        raise ApprovalTimedOut(f"No answer within 30 minutes, so this was not done: {summary}.")
    engine._get_approval = nobody_answers
    done = engine.run_task(ctx.tasks.create_task("tidy and read", "desktop").id)
    assert done.status == TaskStatus.COMPLETED and (home / "Documents" / "old.txt").exists()
    assert "you said no or did not answer" in done.result_summary
    assert "do not reach the same result another way" in llm.calls[1][1].content


# ───────────── the second PC ─────────────
def test_the_terminal_is_started_with_python_exe_under_pythonw(tmp_path, monkeypatch):
    from deskagent.coding import runner

    (tmp_path / "python.exe").write_text("")
    (tmp_path / "pythonw.exe").write_text("")
    assert runner.console_python(str(tmp_path / "pythonw.exe")) == str(tmp_path / "python.exe")
    monkeypatch.setattr(runner.sys, "executable", str(tmp_path / "pythonw.exe"))
    assert runner.show_run_prefix()[0] == str(tmp_path / "python.exe")


def test_python_dash_m_runs_the_projects_own_package_only(tmp_path):
    from deskagent.coding.runner import check_command

    (tmp_path / "shamba").mkdir()
    (tmp_path / "shamba" / "__main__.py").write_text("print(1)")
    assert check_command(["python", "-m", "shamba", "profit", "2026-10"], tmp_path)[1:3] == ["-m", "shamba"]
    for refused in (["python", "-m", "os"], ["python", "-m", "shamba.missing"], ["python", "-m", "..x"]):
        with pytest.raises(PermissionDenied):
            check_command(refused, tmp_path)


def test_vs_code_language_settings_cannot_reformat_typed_files():
    from deskagent.tools.visible_code import VSCODE_SETTINGS

    block = next(v for k, v in VSCODE_SETTINGS.items() if k.startswith("[python]"))
    assert "[markdown]" in next(k for k in VSCODE_SETTINGS if k.startswith("[python]"))
    assert block == {"editor.formatOnSave": False, "editor.formatOnType": False, "editor.autoIndent": "none"}


def test_a_blocked_key_says_which_tool_to_use():
    from deskagent.computer.protection import normalise_keys

    with pytest.raises(PermissionDenied, match="code.run"):
        normalise_keys("ctrl+`")
    with pytest.raises(PermissionDenied, match="desktop.delete_files"):
        normalise_keys("delete")


# ───────────── the whole PC ─────────────
def test_whole_pc_reach_keeps_system_and_secret_folders_out(tmp_path):
    home = tmp_path / "home"
    policy = default_policy(home, home / "Documents" / "DeskAgent", tmp_path / "data", reach="machine")
    elsewhere = tmp_path / "Projects" / "veejam" / "a.py"
    assert policy.check_write(elsewhere) == elsewhere.resolve()  # outside the home folder: fine now
    for refused in (home / "AppData" / "Roaming" / "x", tmp_path / "data" / "db", home / ".ssh" / "id_rsa"):
        with pytest.raises(PermissionDenied):
            policy.check_read(refused)
    if Path("/usr").exists():
        policy.check_read(Path("/usr/share/x"))  # program folders can be read…
        with pytest.raises(PermissionDenied):
            policy.check_write(Path("/usr/share/x"))  # …never changed


def test_the_engine_uses_whole_pc_reach_by_default(ctx, tmp_path):
    from deskagent.orchestration.engine import AgentEngine

    engine = AgentEngine(ctx, llm_factory=lambda: None, home=tmp_path / "home")
    assert engine.reach == "machine" and engine.policy.blocked_parts
    ctx.preferences.set("files.reach", "home", "test")
    assert AgentEngine(ctx, llm_factory=lambda: None, home=tmp_path / "home").policy.blocked_parts == frozenset()


def _tool_ctx(home, tmp_path, desktop=None, approved=False):
    from deskagent.core.desktop_lock import DesktopControlLock

    ctx = ToolContext(policy=default_policy(home, tmp_path / "ws", tmp_path / "data", reach="machine"),
                      workspace=tmp_path / "ws", home=home, desktop=desktop, desktop_lock=DesktopControlLock())
    ctx.approved = approved
    return ctx


def test_delete_asks_first_naming_every_item_then_uses_the_recycle_bin(home, tmp_path, monkeypatch):  # noqa: F811
    from deskagent.tools import visible_delete

    folder = home / "Documents" / "DeskAgent"
    (folder / "duka-ledger").mkdir(parents=True)
    (folder / "duka-quick.xlsx").write_bytes(b"x")
    tool = visible_delete.DeleteFiles()
    args = tool.parse_args({"paths": [str(folder / "duka-ledger"), str(folder / "duka-quick.xlsx")]})
    with pytest.raises(ApprovalRequired) as asked:
        tool.run(args, _tool_ctx(home, tmp_path))
    assert "duka-ledger" in asked.value.summary and "duka-quick.xlsx" in asked.value.summary
    assert asked.value.action_type == "destructive" and (folder / "duka-ledger").exists()
    binned = []
    monkeypatch.setattr("send2trash.send2trash", lambda p: (binned.append(p), __import__("shutil").rmtree(p)
                                                            if Path(p).is_dir() else Path(p).unlink()))
    result = tool.run(args, _tool_ctx(home, tmp_path, approved=True))
    assert result.ok and len(binned) == 2 and tool.verify(args, result, _tool_ctx(home, tmp_path))


def test_delete_never_takes_main_folders_or_deskagent_itself(home, tmp_path):  # noqa: F811
    from deskagent.tools import visible_delete

    (tmp_path / "ws").mkdir()
    ctx = _tool_ctx(home, tmp_path)
    for raw in (str(home), str(home / "Documents"), str(tmp_path / "ws"), str(Path(visible_delete.__file__)),
                str(home / "AppData" / "Local" / "secret.txt")):
        with pytest.raises(PermissionDenied):
            visible_delete.checked_target(ctx, raw)


# ───────────── any app ─────────────
def test_any_app_opens_from_start_and_terminals_are_refused(home, tmp_path):  # noqa: F811
    from deskagent.tools.desktop import register_desktop_tools
    from tests.fakes import HumanWindows

    fake = HumanWindows()
    fake.START = dict(fake.START, loggy3=("Loggy3", "loggy3.exe"))
    registry = register_desktop_tools(default_registry())
    ctx = _tool_ctx(home, tmp_path, desktop=fake)
    ctx.visible_pointer = True
    tool = registry.get("desktop.open_app")
    result = tool.run(tool.parse_args({"app": "Loggy3"}), ctx)
    assert result.ok and "Loggy3" in result.observation and "from Start" in result.observation
    again = tool.run(tool.parse_args({"app": "loggy 3"}), ctx)  # already open: brought to the front
    assert "already open" in again.observation
    for name in ("PowerShell", "cmd", "Windows Terminal", "Registry Editor", "Telegram"):
        with pytest.raises(PermissionDenied):
            tool.run(tool.parse_args({"app": name}), ctx)


def test_taskbar_button_names_are_read_like_a_person_reads_them():
    from deskagent.tools.visible_apps import _button_name, norm

    assert _button_name("Loggy3 - 1 running window") == "loggy3"
    assert _button_name("Visual Studio Code - 2 running windows") == "visualstudiocode"
    assert norm("Loggy 3") == "loggy3"


def test_telegram_says_when_a_task_finished_with_problems(ctx):
    import httpx

    from deskagent.database.telegram_repository import TelegramUserRepository
    from deskagent.telegram.api import TelegramAPI
    from deskagent.telegram.bot import TelegramBot
    from tests.integration.test_telegram import ME, TOKEN, FakeTelegram, StubEngine, message

    fake = FakeTelegram()
    TelegramUserRepository(ctx.db).add(ME, "Johnson")
    bot = TelegramBot(ctx, TelegramAPI(TOKEN, transport=httpx.MockTransport(fake), redactor=ctx.redactor),
                      StubEngine(), background=False)
    bot._subscribe()
    bot.handle_update(message("build the ledger"))
    task = max(ctx.tasks.list_tasks(), key=lambda t: t.id)
    ctx.bus.publish("task.result", task_id=task.id, summary="Finished, with 2 problem(s) not solved.", ok=True,
                    problems=2)
    assert any(t.startswith(f"🟡 Task #{task.id} finished, 2 problem(s) not solved") for t in fake.texts())
    ctx.bus.publish("task.stuck", task_id=task.id, in_a_row=8, error="The Open box did not appear")
    assert "8 steps in a row failed" in fake.texts()[-1]


def test_update_command_needs_an_approver_and_reports_the_check(ctx):
    import httpx

    from deskagent.database.telegram_repository import TelegramUserRepository
    from deskagent.maintenance.updater import Status
    from deskagent.telegram.api import TelegramAPI
    from deskagent.telegram.bot import TelegramBot
    from tests.integration.test_telegram import ME, TOKEN, FakeTelegram, StubEngine, message

    fake = FakeTelegram()
    TelegramUserRepository(ctx.db).add(ME, "Johnson")
    bot = TelegramBot(ctx, TelegramAPI(TOKEN, transport=httpx.MockTransport(fake), redactor=ctx.redactor),
                      StubEngine(), background=False)

    class FakeUpdater:
        def check(self):
            return Status(current="3.0.0", latest="3.0.1", available=True)
    bot.updater = FakeUpdater()
    bot.handle_update(message("/update"))
    assert "DeskAgent 3.0.1 is available" in fake.texts()[-1] and "/update now" in fake.texts()[-1]


def test_a_long_job_is_told_its_real_number_of_rounds(ctx, home):  # noqa: F811
    llm = ScriptedLLM(plan(("Read", "files.read_text", {"path": "Documents/sales.csv"}), more=True), "Done.")
    make_engine(ctx, home, llm).run_task(ctx.tasks.create_task("Work for 10 hours on the sales", "desktop").id)
    assert "This is round 2 of 900." in llm.calls[1][1].content  # not 240: it must not stop early


def test_a_long_job_waits_longer_for_a_busy_ai(ctx, home, monkeypatch):  # noqa: F811
    import deskagent.orchestration.engine as engine_module

    monkeypatch.setattr(engine_module, "AI_WAIT_MINUTES", 10)
    engine = make_engine(ctx, home, ScriptedLLM(plan(("Read", "files.read_text", {"path": "Documents/sales.csv"}))))
    engine.run_task(ctx.tasks.create_task("Work for 10 hours on the sales", "desktop").id)
    assert engine._ai_wait == 60
    engine.run_task(ctx.tasks.create_task("read the sales", "desktop").id)
    assert engine._ai_wait == 10
