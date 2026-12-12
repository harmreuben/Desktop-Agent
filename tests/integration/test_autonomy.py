"""Working on its own: big jobs continue as follow-up milestones, and runnable results are shown."""

import json

import pytest

from deskagent.core.errors import PermissionDenied
from deskagent.core.task_state import TaskStatus
from deskagent.database.telegram_repository import TelegramUserRepository
from tests.integration.test_engine_and_api import home, make_engine  # noqa: F401
from tests.integration.test_tools_and_planner import ScriptedLLM


def plan(*steps, more=False, next_task=None):
    return json.dumps({"goal": "g", "continue_after": more, "next_task": next_task, "steps": [
        {"description": d, "tool": t, "arguments": a, "verification": "checked"} for d, t, a in steps]})


REPLY = ("Say", "agent.reply", {"text": "Milestone done."})


def test_big_job_continues_as_milestones(ctx, home):  # noqa: F811
    llm = ScriptedLLM(plan(REPLY, next_task="In the project myshop, add a cart."), "Products done.",
                      plan(REPLY, next_task="In the project myshop, add checkout."), "Cart done.",
                      plan(REPLY), "Checkout done.")
    ctx.preferences.set("agent.max_followups", 10, "test")
    engine = make_engine(ctx, home, llm, answer="approve")  # you say yes to each next part
    first = ctx.tasks.create_task("Build a shop like Shopify", "telegram")
    done = engine.run_task(first.id)
    assert done.status == TaskStatus.COMPLETED and "the next part is task #" in done.result_summary
    second = ctx.tasks.next_queued()
    assert second.title == "In the project myshop, add a cart." and second.source == "telegram"
    assert "Build a shop like Shopify" in second.instruction and "Milestone 2" in second.instruction
    engine.run_task(second.id)
    third = ctx.tasks.next_queued()
    assert "checkout" in third.title and ctx.tasks.chain(third.id) == [first.id, second.id, third.id]
    final = engine.run_task(third.id)
    assert "next part" not in final.result_summary and ctx.tasks.next_queued() is None


def test_no_next_part_without_your_yes(ctx, home):  # noqa: F811
    llm = ScriptedLLM(plan(REPLY, next_task="In the project myshop, add a cart."), "Products done.")
    engine = make_engine(ctx, home, llm, answer="reject")
    done = engine.run_task(ctx.tasks.create_task("Build a shop", "telegram").id)
    assert done.status == TaskStatus.COMPLETED and "Stopped here, as you chose" in done.result_summary
    assert ctx.tasks.next_queued() is None


def test_followup_limit(ctx, home):  # noqa: F811
    ctx.preferences.set("agent.max_followups", 1, "test")
    llm = ScriptedLLM(plan(REPLY, next_task="step 2"), "one", plan(REPLY, next_task="step 3"), "two")
    engine = make_engine(ctx, home, llm, answer="approve")
    engine.run_task(ctx.tasks.create_task("big job", "desktop").id)
    second = ctx.tasks.next_queued()
    done = engine.run_task(second.id)
    assert "follow-up limit was reached" in done.result_summary and ctx.tasks.next_queued() is None


def test_plan_and_review_modes_never_continue(ctx, home):  # noqa: F811
    llm = ScriptedLLM(plan(("Say", "agent.reply", {"text": "Plan: 1, 2, 3"}), next_task="do step 1"))
    engine = make_engine(ctx, home, llm)
    engine.run_task(ctx.tasks.create_task("plan a shop", "desktop", mode="plan").id)
    assert ctx.tasks.next_queued() is None


def test_planner_is_told_to_finish_on_its_own(ctx, home):  # noqa: F811
    llm = ScriptedLLM(plan(REPLY), "ok")
    make_engine(ctx, home, llm).run_task(ctx.tasks.create_task("x", "desktop").id)
    system = llm.calls[0][0].content
    assert "Never refuse or stop because a request is big" in system
    assert "code.open_browser" in system and "next_task" in system


def test_open_browser_local_only(ctx, home, monkeypatch):  # noqa: F811
    opened = []
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url) or True)
    llm = ScriptedLLM(plan(("Show it", "code.open_browser", {"url": "http://localhost:8000/"})), "Shown.")
    done = make_engine(ctx, home, llm).run_task(ctx.tasks.create_task("show my app", "desktop").id)
    assert done.status == TaskStatus.COMPLETED and opened == ["http://localhost:8000/"]
    from deskagent.coding.servers import check_local_url

    with pytest.raises(PermissionDenied):
        check_local_url("https://evil.example/")


def test_followups_report_to_the_telegram_chat_that_started_the_job(ctx):
    repo = TelegramUserRepository(ctx.db)
    first = ctx.tasks.create_task("big job", "telegram")
    repo.log_message(telegram_user_id=111, chat_id=111, direction="inbound", message_type="text",
                     content="big job", authorised=True, task_id=first.id)
    second = ctx.tasks.create_task("part 2", "telegram", parent_task_id=first.id)
    third = ctx.tasks.create_task("part 3", "telegram", parent_task_id=second.id)
    assert repo.chat_for_task(third.id) == (111, 111)


def test_screen_mode_keeps_visible_command_tools():
    from deskagent.tools.builtin import default_registry
    from deskagent.tools.coding import register_coding_tools
    from deskagent.tools.desktop import register_desktop_tools
    from deskagent.tools.screen import register_screen_tools

    registry = default_registry()
    for add in (register_coding_tools, register_desktop_tools, register_screen_tools):
        add(registry)
    names = set(registry.screen_only().names())
    assert {"code.start_server", "code.run_tests", "code.open_browser", "desktop.open_in"} <= names
    assert "code.write_file" not in names
    assert "files.delete" not in names and "files.replace_original" not in names


# ───────────── recovering from a failed step ─────────────

def test_recovers_when_the_redo_works(ctx, home):  # noqa: F811
    good = home / "Documents" / "notes.txt"
    good.write_text("hello")
    llm = ScriptedLLM(plan(("Read the notes", "files.read_text", {"path": "Documents/note.txt"})),  # typo
                      plan(("Read the notes (correct name)", "files.read_text", {"path": "Documents/notes.txt"})),
                      "The notes say hello.")
    done = make_engine(ctx, home, llm).run_task(ctx.tasks.create_task("read my notes", "desktop").id)
    assert done.status == TaskStatus.COMPLETED, done.error_message
    prompt = llm.calls[1][1].content
    assert "FAILED (problem #1)" in prompt and "different way" in prompt and "carries on" in prompt
    statuses = [s["status"] for s in ctx.tasks.steps(done.id)]
    assert statuses == ["failed", "succeeded"]  # the failure stays on record; the redo fixed it
    assert "Fixed along the way" in done.result_summary and "not solved" not in done.result_summary


def test_giving_up_after_a_failure_is_not_success(ctx, home):  # noqa: F811
    llm = ScriptedLLM(plan(("Read", "files.read_text", {"path": "Documents/missing.txt"})),
                      plan(("Say it is fine", "agent.reply", {"text": "All done!"})))
    done = make_engine(ctx, home, llm).run_task(ctx.tasks.create_task("read", "desktop").id)
    assert done.status == TaskStatus.FAILED and "not found" in done.error_message.lower()
    assert ctx.tasks.steps(done.id)[0]["status"] == "failed"


def test_the_same_failure_is_counted_once_and_not_retried_blindly(ctx, home):  # noqa: F811
    bad = plan(("Read", "files.read_text", {"path": "Documents/missing.txt"}))
    llm = ScriptedLLM(*([bad] * 3))
    engine = make_engine(ctx, home, llm)
    done = engine.run_task(ctx.tasks.create_task("read", "desktop").id)
    assert done.status == TaskStatus.FAILED  # nothing at all worked
    assert len(engine._problems.items) == 1 and engine._problems.items[0].attempts == 3
    assert "do NOT try it now" in llm.calls[2][1].content  # told to move on after the second identical failure


def test_a_failure_does_not_stop_the_rest_of_the_job(ctx, home):  # noqa: F811
    (home / "Documents" / "b.txt").write_text("bee")
    llm = ScriptedLLM(plan(("Read a", "files.read_text", {"path": "Documents/a.txt"}), more=True),
                      plan(("Read b", "files.read_text", {"path": "Documents/b.txt"})),   # carries on, then finishes
                      plan(("Look for a again", "files.list_dir", {"path": "Documents"})),  # fix-up phase
                      "Read b; a is missing.")
    done = make_engine(ctx, home, llm).run_task(ctx.tasks.create_task("read a and b", "desktop").id)
    assert done.status == TaskStatus.COMPLETED, done.error_message
    assert done.result_summary.startswith("Finished, with 1 problem(s) not solved")
    assert "Not solved:\n- #1 Read a" in done.result_summary
    assert "FIX-UP PHASE" in llm.calls[2][1].content and "#1 Read a" in llm.calls[2][1].content
    assert [s["status"] for s in ctx.tasks.steps(done.id)] == ["failed", "succeeded", "succeeded"]


def test_the_ai_can_report_a_problem_fixed(ctx, home):  # noqa: F811
    (home / "Documents" / "b.txt").write_text("bee")
    llm = ScriptedLLM(plan(("Read a", "files.read_text", {"path": "Documents/a.txt"})),
                      plan(("Read b instead", "files.list_dir", {"path": "Documents"})),
                      json.dumps({"goal": "g", "fixed": [1], "steps": [
                          {"description": "Tell", "tool": "agent.reply", "arguments": {"text": "ok"}}]}),
                      "Done.")
    done = make_engine(ctx, home, llm).run_task(ctx.tasks.create_task("read a", "desktop").id)
    assert done.status == TaskStatus.COMPLETED and "solved another way" in done.result_summary


def test_failures_in_a_row_pause_then_stop_with_the_report(ctx, home):  # noqa: F811
    from deskagent.orchestration import engine as engine_module

    bad = [plan((f"Read {i}", "files.read_text", {"path": f"Documents/missing{i}.txt"})) for i in range(30)]
    llm = ScriptedLLM(*bad)
    engine = make_engine(ctx, home, llm)
    engine.STUCK_WAIT = 0
    engine_module.MAX_ROUNDS, saved = 100, engine_module.MAX_ROUNDS
    stuck = []
    ctx.bus.subscribe("task.stuck", lambda e: stuck.append(e.payload["in_a_row"]))
    try:
        done = engine.run_task(ctx.tasks.create_task("read", "desktop").id)
    finally:
        engine_module.MAX_ROUNDS = saved
    assert stuck == [8, 16] and len(llm.calls) == engine_module.STUCK_STOP_AFTER
    assert done.status == TaskStatus.FAILED and "in a row failed" in done.error_message
    assert "Not solved:" in done.error_message


def test_no_means_no_without_workarounds(ctx, home):  # noqa: F811
    (home / "Documents" / "old.txt").write_text("x")
    llm = ScriptedLLM(plan(("Delete", "files.delete", {"path": "Documents/old.txt"})),
                      plan(("Delete another way", "files.delete", {"path": "Documents/old.txt"})))
    done = make_engine(ctx, home, llm, answer="reject").run_task(ctx.tasks.create_task("delete", "desktop").id)
    assert done.status == TaskStatus.FAILED and "You said no" in done.error_message and len(llm.calls) == 1


def test_existing_project_is_continued_not_failed(ctx, home):  # noqa: F811
    root = ctx.settings.resolved_workspace_dir / "projects" / "myshop"
    root.mkdir(parents=True)
    (root / "main.py").write_text("print('shop')\n")
    llm = ScriptedLLM(plan(("Create", "code.create_project", {"name": "myshop", "template": "fastapi"})), "Ok.")
    done = make_engine(ctx, home, llm).run_task(ctx.tasks.create_task("build myshop", "desktop").id)
    assert done.status == TaskStatus.COMPLETED and (root / "main.py").read_text() == "print('shop')\n"
    assert not (root / "app").exists()  # nothing was added or overwritten


def test_time_in_the_message_is_read():
    from deskagent.orchestration.engine import requested_minutes

    assert requested_minutes("Work for 20 minutes on the shop") == 20
    assert requested_minutes("work for 2 hours, everything on screen") == 120
    assert requested_minutes("Keep going for about 1.5 hrs") == 90
    assert requested_minutes("for 90 min") == 90
    assert requested_minutes("Build a shop with 20 products") is None
    assert requested_minutes("for 0 minutes") is None


def test_asked_time_tells_the_ai_to_wrap_up_and_caps_the_task(ctx, home, monkeypatch):  # noqa: F811
    import deskagent.orchestration.engine as engine_module

    clock = iter([0.0, 0.0, 60.0 * 4])  # start, round 1 (0 min), round 2 (4 of 5 minutes gone)
    monkeypatch.setattr(engine_module.time, "monotonic", lambda: next(clock, 60.0 * 4))
    llm = ScriptedLLM(plan(REPLY, more=True), plan(REPLY))
    engine = make_engine(ctx, home, llm)
    done = engine.run_task(ctx.tasks.create_task("Work for 5 minutes on notes", "desktop").id)
    assert done.status == TaskStatus.COMPLETED
    assert "user asked for 5 minutes" in llm.calls[0][1].content
    assert "TIME IS UP" in llm.calls[1][1].content


def test_busy_ai_is_waited_out_and_the_task_carries_on(ctx, home, monkeypatch):  # noqa: F811
    import deskagent.orchestration.engine as engine_module
    from deskagent.core.errors import TransientError

    monkeypatch.setattr(engine_module, "AI_WAIT_MINUTES", 5)
    waits = []
    llm = ScriptedLLM(plan(REPLY))
    real = llm.complete
    failures = iter([True, True, False])

    def busy_twice(messages, **kwargs):
        if next(failures, False):
            raise TransientError("Gemini is busy (503)")
        return real(messages, **kwargs)
    llm.complete = busy_twice
    engine = make_engine(ctx, home, llm)
    monkeypatch.setattr("deskagent.ai.base.complete_with_retry",
                        lambda client, messages, **kw: client.complete(messages, **kw), raising=False)
    monkeypatch.setattr("deskagent.ai.planner.complete_with_retry",
                        lambda client, messages, **kw: client.complete(
                            messages, **{k: v for k, v in kw.items() if k != "token"}))
    from deskagent.core.cancellation import CancellationToken

    monkeypatch.setattr(CancellationToken, "sleep", lambda self, s: waits.append(s))
    done = engine.run_task(ctx.tasks.create_task("say hi", "desktop").id)
    assert done.status == TaskStatus.COMPLETED and waits.count(60) == 2


def test_failure_lists_the_windows_the_task_left_open(ctx, home):  # noqa: F811
    from tests.fakes import FakeDesktop

    fake = FakeDesktop()
    fake.add_window("Inbox - Outlook", "outlook.exe")       # was already open: not listed
    llm = ScriptedLLM(*[plan(("Read", "files.read_text", {"path": "Documents/missing.txt"}))] * 5)
    engine = make_engine(ctx, home, llm)
    engine.desktop = fake
    real_plan = engine._plan_waiting_for_ai

    def open_notepad_then_plan(*a, **k):
        if not any("Notepad" in w["title"] for w in fake.windows.values()):
            fake.add_window("*notes - Notepad", "notepad.exe")
        return real_plan(*a, **k)
    engine._plan_waiting_for_ai = open_notepad_then_plan
    seen = []
    ctx.bus.subscribe("task.result", lambda e: seen.append(e.payload["summary"]))
    done = engine.run_task(ctx.tasks.create_task("read it", "desktop").id)
    assert done.status == TaskStatus.FAILED
    assert "Left open by this task" in seen[-1] and "*notes - Notepad" in seen[-1] and "Outlook" not in seen[-1]
