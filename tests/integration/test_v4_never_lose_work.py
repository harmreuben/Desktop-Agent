"""4.0: a job carries on after an interruption with the time that was left, and waits while the screen is locked."""

import json

from deskagent.core.task_state import TaskStatus
from deskagent.orchestration import resume
from tests.integration.test_engine_and_api import home, make_engine  # noqa: F401
from tests.integration.test_screen_mode import plan, screen_engine
from tests.integration.test_tools_and_planner import ScriptedLLM


def test_a_working_task_keeps_its_place_and_forgets_it_when_done(ctx, home):  # noqa: F811
    saved = []
    llm = ScriptedLLM(plan(("Read", "files.read_text", {"path": "Documents/sales.csv"}), more=True),
                      plan(("Read again", "files.read_text", {"path": "Documents/missing.txt"})), "Done.")
    engine = make_engine(ctx, home, llm)
    real = resume.save

    def spy(data_dir, task_id, state):
        saved.append(json.loads(json.dumps(state)))
        real(data_dir, task_id, state)
    resume.save, original = spy, resume.save
    try:
        done = engine.run_task(ctx.tasks.create_task("Work for 30 minutes on the sales", "desktop").id)
    finally:
        resume.save = original
    assert saved[0]["asked"] == 30 and saved[0]["work_log"] == ["✓ Read"]
    assert saved[-1]["problems"][0]["tool"] == "files.read_text"  # the failure is in the saved place
    assert done.status == TaskStatus.COMPLETED
    assert resume.load(ctx.settings.resolved_data_dir, done.id) is None  # finished: the place is gone


def test_continuing_gets_the_time_left_the_work_log_and_the_fix_later_list(ctx, home):  # noqa: F811
    old = ctx.tasks.create_task("Work for 10 hours on the ledger. RULE: unittest only.", "telegram")
    ctx.tasks.transition(old.id, TaskStatus.PLANNING)
    ctx.tasks.transition(old.id, TaskStatus.PAUSED, reason=ctx.tasks.INTERRUPTED_REASON)
    state = {"asked": 600, "minutes_used": 245.5, "work_log": ["✓ Wrote store.py", "✗ Ran tests (problem #1)"],
             "problems": [{"step": "Ran tests", "tool": "code.run_tests", "target": "", "error": "terminal",
                           "kind": "retry", "attempts": 2}]}
    resume.save(ctx.settings.resolved_data_dir, old.id, state)
    new = ctx.tasks.continue_interrupted(old.id, resume=resume.load(ctx.settings.resolved_data_dir, old.id))
    from deskagent.orchestration.engine import requested_minutes

    assert new.instruction.startswith("Work for 354 minutes") and requested_minutes(new.instruction) == 354
    assert "RULE: unittest only." in new.instruction and "✓ Wrote store.py" in new.instruction
    llm = ScriptedLLM(plan(("Look", "files.list_dir", {"path": "Documents"})), "Carried on.")
    done = make_engine(ctx, home, llm).run_task(new.id)
    assert "#1 Ran tests" in llm.calls[0][1].content  # the fix-later list came along
    assert done.status == TaskStatus.COMPLETED


def test_closing_deskagent_interrupts_a_task_instead_of_cancelling_it(ctx, home):  # noqa: F811
    llm = ScriptedLLM(plan(("Read", "files.read_text", {"path": "Documents/sales.csv"}), more=True))
    engine = make_engine(ctx, home, llm)
    task = ctx.tasks.create_task("read", "desktop")
    real_step = engine._run_step

    def close_during_step(*args, **kwargs):
        engine._stop.set()  # DeskAgent is closing…
        from deskagent.core.errors import OperationCancelled

        raise OperationCancelled("DeskAgent is closing")
    engine._run_step = close_during_step
    done = engine.run_task(task.id)
    engine._run_step = real_step
    assert done.status == TaskStatus.PAUSED and task.id in [t.id for t in ctx.tasks.interrupted()]


def test_a_locked_screen_pauses_the_job_and_it_carries_on_when_unlocked(ctx, home):  # noqa: F811
    llm = ScriptedLLM(plan(("List windows", "desktop.list_windows", {})), "Listed.")
    engine, fake = screen_engine(ctx, home, llm)
    engine.SCREEN_POLL = 0
    fake.screen = "locked"
    checks = []

    def unlock_after_three():
        checks.append(fake.screen)
        if len(checks) >= 3:
            fake.screen = "ok"
        return fake.screen
    fake.screen_state = unlock_after_three
    events = []
    ctx.bus.subscribe("task.screen_blocked", lambda e: events.append("blocked"))
    ctx.bus.subscribe("task.screen_back", lambda e: events.append("back"))
    done = engine.run_task(ctx.tasks.create_task("list windows", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.COMPLETED and events == ["blocked", "back"]
    assert not engine._problems.items  # waiting is not a failure
