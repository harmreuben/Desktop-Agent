"""Phase 9: memory and work sessions with Safe Break Mode (with a fake clock)."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from deskagent.core.errors import PermissionDenied
from deskagent.core.task_state import TaskStatus
from deskagent.memory.store import MemoryStore
from deskagent.sessions.manager import SessionManager, SessionPlan, build_blocks
from tests.integration.test_engine_and_api import home, make_engine  # noqa: F401
from tests.integration.test_tools_and_planner import ScriptedLLM

T0 = datetime(2026, 12, 2, 6, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self):
        self.now = T0

    def __call__(self):
        return self.now

    def advance(self, minutes):
        self.now += timedelta(minutes=minutes)


class FakeEngine:
    def __init__(self):
        self.paused, self.pause_reason, self.hold_reason, self.current_task = False, None, None, None
        self.calls = []

    def pause(self, reason, actor="user"):
        self.paused, self.pause_reason = True, reason
        self.calls.append(("pause", actor))

    def resume(self, actor="user"):
        self.paused, self.pause_reason = False, None
        self.calls.append(("resume", actor))

    def wake(self):
        self.calls.append("wake")

    def cancel(self, task_id, actor="user"):
        self.calls.append(("cancel", task_id, actor))


# ───────────── memory ─────────────

def test_memory_add_search_update_delete(ctx):
    store = MemoryStore(ctx.db, ctx.redactor)
    a = store.add("My invoices are in Documents\\Invoices and amounts are in KES", importance=4)
    store.add("Prefer reports as PDF", scope="user_preference")
    store.add("calc uses pytest", scope="project", project_key="calc")
    assert store.add("my invoices are in documents\\invoices and amounts are in kes").id == a.id  # no duplicates
    found = store.relevant("make a report of unpaid invoices")
    assert found[0].id == a.id and any("PDF" in m.content for m in found)
    assert [m.id for m in store.relevant("something unrelated entirely zebra")] == [
        m.id for m in store.list() if m.scope == "user_preference"]  # preferences always come along
    assert store.get(a.id).last_used_at is not None
    store.update(a.id, content="Invoices are in Documents\\Billing")
    assert "Billing" in store.get(a.id).content
    assert store.delete(a.id) and not store.delete(a.id)
    with pytest.raises(PermissionDenied):
        store.get(a.id)


def test_memory_refuses_secrets_and_junk(ctx):
    store = MemoryStore(ctx.db, ctx.redactor)
    for bad in ("my key is sk-abcdefghijklmnopqrstuvwxyz123456", "  ", "x" * 1001):
        with pytest.raises(PermissionDenied):
            store.add(bad)
    with pytest.raises(PermissionDenied):
        store.add("ok", scope="everything")


def test_planner_gets_relevant_memories_and_agent_can_remember(ctx, home):  # noqa: F811
    MemoryStore(ctx.db).add("Sales figures are in Kenyan shillings (KES)")
    plan = json.dumps({"goal": "g", "steps": [
        {"description": "Remember", "tool": "memory.remember", "arguments": {"content": "Johnson likes PDF reports",
                                                                             "scope": "user_preference"}}]})
    llm = ScriptedLLM(plan, "Saved.")
    task = ctx.tasks.create_task("Summarise sales figures. Remember that I like PDF reports.", "desktop")
    assert make_engine(ctx, home, llm).run_task(task.id).status == TaskStatus.COMPLETED
    assert "Kenyan shillings" in llm.calls[0][1].content and "out of date" in llm.calls[0][1].content
    assert any("PDF reports" in m.content for m in MemoryStore(ctx.db).list(scope="user_preference"))


# ───────────── sessions ─────────────

def test_blocks_are_laid_out():
    blocks = build_blocks(T0, SessionPlan(total_min=130, work_block_min=50, break_min=10))
    assert [(k, int((b - a).total_seconds() // 60)) for k, a, b in blocks] == [
        ("work", 50), ("break", 10), ("work", 50), ("break", 10), ("work", 10)]


@pytest.mark.parametrize("bad", [dict(total_min=1), dict(work_block_min=2), dict(break_min=-1),
                                 dict(resume_mode="later"), dict(schedule_start="8am", schedule_end="17:00"),
                                 dict(schedule_start="08:00")])
def test_bad_plans_refused(bad):
    with pytest.raises(PermissionDenied):
        SessionPlan(**bad).check()


def make_manager(ctx):
    clock, engine = Clock(), FakeEngine()
    return SessionManager(ctx, engine, clock=clock), clock, engine


def test_session_breaks_safely_and_resumes(ctx):
    manager, clock, engine = make_manager(ctx)
    events = []
    ctx.bus.subscribe("session.break", lambda e: events.append(e.payload))
    sid = manager.start(SessionPlan(total_min=130, work_block_min=50, break_min=10))
    task = ctx.tasks.create_task("during the session", "desktop")
    assert ctx.tasks.get(task.id).status == TaskStatus.QUEUED
    with ctx.db.connection() as conn:
        assert conn.execute("SELECT session_id FROM tasks WHERE id = ?", (task.id,)).fetchone()[0] == sid
    clock.advance(51)
    manager.tick()
    assert engine.paused and engine.pause_reason.startswith("Safe break until") and engine.hold_reason
    assert manager.state().status == "on_break" and events[-1]["active"] is True
    clock.advance(10)
    manager.tick()
    assert not engine.paused and engine.hold_reason is None and manager.state().status == "active"
    assert ("resume", "session") in engine.calls
    clock.advance(50)   # 111 min: second break
    manager.tick()
    assert engine.paused
    clock.advance(30)   # 141 min: past the end
    manager.tick()
    assert not engine.paused
    state = manager.history()[0]
    assert state["status"] == "completed" and manager.active_id() is None
    report = manager.report(sid)
    assert "2 break(s)" in report and "1 queued" in report


def test_break_never_undoes_your_own_pause(ctx):
    manager, clock, engine = make_manager(ctx)
    manager.start(SessionPlan(total_min=60, work_block_min=20, break_min=10))
    engine.pause("paused by you")
    clock.advance(21)
    manager.tick()
    clock.advance(10)
    manager.tick()
    assert engine.paused and engine.pause_reason == "paused by you"


def test_manual_resume_waits_for_you(ctx):
    manager, clock, engine = make_manager(ctx)
    manager.start(SessionPlan(total_min=120, work_block_min=30, break_min=10, resume_mode="manual"))
    clock.advance(31)
    manager.tick()
    clock.advance(10)
    manager.tick()
    manager.tick()
    assert engine.paused  # still waiting
    assert manager.end_break("telegram:1")
    assert not engine.paused and manager.state().status == "active"


def test_finish_task_mode_only_holds_new_tasks(ctx):
    manager, clock, engine = make_manager(ctx)
    manager.start(SessionPlan(total_min=60, work_block_min=20, break_min=10, break_mode="finish_task"))
    clock.advance(21)
    manager.tick()
    assert not engine.paused and engine.hold_reason
    clock.advance(10)
    manager.tick()
    assert engine.hold_reason is None


def test_break_now_without_a_session(ctx):
    manager, clock, engine = make_manager(ctx)
    until = manager.break_now(15)
    assert engine.paused and until == T0 + timedelta(minutes=15)
    clock.advance(14)
    manager.tick()
    assert engine.paused
    clock.advance(2)
    manager.tick()
    assert not engine.paused and manager.manual_break_until is None
    manager.break_now(5)
    assert manager.end_break() and not engine.paused
    with pytest.raises(PermissionDenied):
        manager.break_now(0)


def test_task_time_limit(ctx):
    manager, clock, engine = make_manager(ctx)
    manager.start(SessionPlan(total_min=120, work_block_min=60, break_min=5, max_task_min=10))
    task = ctx.tasks.create_task("long job", "desktop")
    ctx.tasks.transition(task.id, TaskStatus.PLANNING)
    engine.current_task = task.id
    with ctx.db.connection() as conn:
        conn.execute("UPDATE tasks SET started_at = ? WHERE id = ?",
                     ((T0 - timedelta(minutes=11)).strftime("%Y-%m-%dT%H:%M:%S.000Z"), task.id))
    manager.tick()
    assert ("cancel", task.id, "session time limit") in engine.calls


def test_only_one_session_and_stop_report(ctx):
    manager, clock, engine = make_manager(ctx)
    manager.start(SessionPlan(total_min=60, work_block_min=30, break_min=5))
    with pytest.raises(PermissionDenied, match="already running"):
        manager.start(SessionPlan())
    clock.advance(31)
    manager.tick()
    report = manager.stop()
    assert "Session report" in report and not engine.paused and manager.active_id() is None
    assert manager.history()[0]["status"] == "stopped"


def test_working_hours(ctx, monkeypatch):
    manager, clock, engine = make_manager(ctx)
    local = T0.astimezone()
    start = (local + timedelta(hours=1)).strftime("%H:%M")
    end = (local + timedelta(hours=3)).strftime("%H:%M")
    manager.start(SessionPlan(total_min=600, work_block_min=600, break_min=0, schedule_start=start, schedule_end=end))
    assert engine.paused and "working hours" in engine.pause_reason
    clock.advance(61)
    manager.tick()
    assert not engine.paused


def test_real_engine_holds_new_tasks_while_paused(ctx, home):  # noqa: F811
    engine = make_engine(ctx, home, ScriptedLLM())
    engine.pause("Safe break until 10:00", actor="session")
    task = ctx.tasks.create_task("wait for the break", "desktop")
    engine.start()
    try:
        import time

        time.sleep(1.5)
        assert ctx.tasks.get(task.id).status == TaskStatus.QUEUED
    finally:
        engine.stop()
