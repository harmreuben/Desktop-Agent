"""Work sessions and Safe Break Mode.

A work session is a time budget for running your queued tasks, for example 4 hours as 50-minute work
blocks with 10-minute breaks, and no task allowed to run longer than 30 minutes.

During a break the agent does not start new tasks:
* break_mode "safe": a running task stops at its next safe point (between steps, never in the middle of
  typing or a click) and waits; the mouse and keyboard are left to you.
* break_mode "finish_task": the running task is allowed to finish first.
When a break ends the agent continues by itself (resume_mode "automatic") or waits for you ("manual").
A break the agent started never undoes a pause or an emergency stop that you started.

You can also take a break at any time ("Take a break now"), with or without a session.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from deskagent.core.errors import PermissionDenied

log = logging.getLogger("deskagent.sessions")

TICK_SECONDS = 10
SESSION_REASON = "Safe break"


def utc(now: datetime | None = None) -> datetime:
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc)


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def parse(text: str | None) -> datetime | None:
    if not text:
        return None
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def local_hm(moment: datetime) -> str:
    return moment.astimezone().strftime("%H:%M")


@dataclass(frozen=True)
class SessionPlan:
    name: str = "Work session"
    total_min: int = 240
    work_block_min: int = 50
    break_min: int = 10
    max_task_min: int | None = 30
    resume_mode: str = "automatic"       # automatic | manual
    break_mode: str = "safe"             # safe | finish_task
    schedule_start: str | None = None    # "08:00" local time: only work inside this daily window
    schedule_end: str | None = None
    daily_report: bool = True

    def check(self) -> None:
        if not 5 <= self.total_min <= 24 * 60:
            raise PermissionDenied("A session lasts between 5 minutes and 24 hours.")
        if not 5 <= self.work_block_min <= self.total_min:
            raise PermissionDenied("A work block lasts at least 5 minutes and not longer than the session.")
        if not 0 <= self.break_min <= 240:
            raise PermissionDenied("A break lasts between 0 and 240 minutes.")
        if self.max_task_min is not None and not 1 <= self.max_task_min <= 24 * 60:
            raise PermissionDenied("The task time limit must be between 1 minute and 24 hours.")
        if self.resume_mode not in ("automatic", "manual") or self.break_mode not in ("safe", "finish_task"):
            raise PermissionDenied("Unknown resume or break mode.")
        for value in (self.schedule_start, self.schedule_end):
            if value is not None:
                try:
                    datetime.strptime(value, "%H:%M")
                except ValueError:
                    raise PermissionDenied("Working hours use HH:MM, e.g. 08:00.") from None
        if (self.schedule_start is None) != (self.schedule_end is None):
            raise PermissionDenied("Give both a start and an end for working hours, or neither.")


@dataclass(frozen=True)
class Block:
    id: int
    kind: str
    start: datetime
    end: datetime
    status: str


@dataclass(frozen=True)
class SessionState:
    id: int
    name: str
    status: str
    started_at: datetime | None
    ends_at: datetime | None
    plan: SessionPlan
    block: Block | None          # the block happening now
    next_change: datetime | None


def build_blocks(start: datetime, plan: SessionPlan) -> list[tuple[str, datetime, datetime]]:
    blocks, at, end = [], start, start + timedelta(minutes=plan.total_min)
    while at < end:
        work_end = min(at + timedelta(minutes=plan.work_block_min), end)
        blocks.append(("work", at, work_end))
        at = work_end
        if at >= end or plan.break_min == 0:
            continue
        break_end = min(at + timedelta(minutes=plan.break_min), end)
        blocks.append(("break", at, break_end))
        at = break_end
    return blocks


class SessionManager:
    def __init__(self, ctx, engine, *, clock: Callable[[], datetime] | None = None) -> None:
        self.ctx = ctx
        self.engine = engine
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.manual_break_until: datetime | None = None
        self._paused_by_me = False
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._waiting_for_user = False

    # ───────────── timer ─────────────
    def start_timer(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="deskagent-sessions", daemon=True)
        self._thread.start()

    def stop_timer(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(5)

    def _run(self) -> None:
        while not self._stop.wait(TICK_SECONDS):
            try:
                self.tick()
            except Exception:  # noqa: BLE001  - the timer must keep running
                log.exception("Session tick failed")

    # ───────────── reading ─────────────
    def _row(self, session_id: int):
        with self.ctx.db.connection() as conn:
            row = conn.execute("SELECT * FROM automation_sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            raise PermissionDenied(f"There is no session #{session_id}.")
        return row

    @staticmethod
    def _plan(row) -> SessionPlan:
        return SessionPlan(row["name"] or "Work session", row["total_duration_min"], row["work_block_min"],
                           row["break_min"] or 0, row["max_task_min"], row["resume_mode"], row["break_mode"],
                           row["schedule_start"], row["schedule_end"], bool(row["daily_report"]))

    def blocks(self, session_id: int) -> list[Block]:
        with self.ctx.db.connection() as conn:
            rows = conn.execute("SELECT * FROM break_schedules WHERE session_id = ? ORDER BY planned_start, id",
                                (session_id,)).fetchall()
        return [Block(r["id"], r["kind"], parse(r["planned_start"]), parse(r["planned_end"]), r["status"])
                for r in rows]

    def active_id(self) -> int | None:
        with self.ctx.db.connection() as conn:
            row = conn.execute("SELECT id FROM automation_sessions WHERE status IN ('active', 'on_break') "
                               "ORDER BY id DESC LIMIT 1").fetchone()
        return row["id"] if row else None

    def state(self, session_id: int | None = None) -> SessionState | None:
        session_id = session_id or self.active_id()
        if session_id is None:
            return None
        row = self._row(session_id)
        now = utc(self.clock())
        blocks = self.blocks(session_id)
        current = next((b for b in blocks if b.start <= now < b.end), None)
        started = parse(row["started_at"])
        ends = started + timedelta(minutes=row["total_duration_min"]) if started else None
        upcoming = [b.start for b in blocks if b.start > now]
        nxt = current.end if current else (upcoming[0] if upcoming else ends)
        return SessionState(row["id"], row["name"] or "Work session", row["status"], started, ends,
                            self._plan(row), current, nxt)

    def history(self, limit: int = 20) -> list[dict]:
        with self.ctx.db.connection() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM automation_sessions ORDER BY id DESC LIMIT ?",
                                                  (limit,)).fetchall()]

    # ───────────── changing ─────────────
    def start(self, plan: SessionPlan, actor: str = "user") -> int:
        plan.check()
        with self._lock:
            if self.active_id() is not None:
                raise PermissionDenied("A work session is already running. Stop it first.")
            now = utc(self.clock())
            with self.ctx.db.transaction() as conn:
                cur = conn.execute(
                    "INSERT INTO automation_sessions (name, status, total_duration_min, work_block_min, break_min, "
                    "max_task_min, schedule_start, schedule_end, resume_mode, break_mode, daily_report, started_at) "
                    "VALUES (?, 'active', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (plan.name, plan.total_min, plan.work_block_min, plan.break_min, plan.max_task_min,
                     plan.schedule_start, plan.schedule_end, plan.resume_mode, plan.break_mode,
                     int(plan.daily_report), iso(now)))
                session_id = int(cur.lastrowid)
                conn.executemany(
                    "INSERT INTO break_schedules (session_id, kind, planned_start, planned_end) VALUES (?, ?, ?, ?)",
                    [(session_id, kind, iso(a), iso(b)) for kind, a, b in build_blocks(now, plan)])
            self.ctx.audit.record("session.start", actor=actor, source="desktop", target=str(session_id),
                                  details={"total_min": plan.total_min, "work": plan.work_block_min,
                                           "break": plan.break_min})
            self._publish(session_id, "started")
        self.tick()
        return session_id

    def stop(self, actor: str = "user", *, completed: bool = False) -> str | None:
        """Ends the running session. Returns its report."""
        with self._lock:
            session_id = self.active_id()
            if session_id is None:
                return None
            self._leave_break(session_id)
            now = utc(self.clock())
            with self.ctx.db.transaction() as conn:
                conn.execute("UPDATE automation_sessions SET status = ?, ended_at = ? WHERE id = ?",
                             ("completed" if completed else "stopped", iso(now), session_id))
                conn.execute("UPDATE break_schedules SET status = 'skipped' WHERE session_id = ? AND "
                             "status = 'pending'", (session_id,))
                conn.execute("UPDATE break_schedules SET status = 'done', actual_end = ? WHERE session_id = ? AND "
                             "status = 'in_progress'", (iso(now), session_id))
            self.ctx.audit.record("session.complete" if completed else "session.stop", actor=actor,
                                  source="desktop", target=str(session_id))
            report = self.report(session_id)
            self._publish(session_id, "completed" if completed else "stopped", report=report)
            return report

    def break_now(self, minutes: int, actor: str = "user") -> datetime:
        """Safe Break Mode on demand, with or without a session."""
        if not 1 <= minutes <= 240:
            raise PermissionDenied("A break lasts between 1 and 240 minutes.")
        with self._lock:
            until = utc(self.clock()) + timedelta(minutes=minutes)
            self.manual_break_until = until
            self._enter_break(f"{SESSION_REASON} until {local_hm(until)}", "safe")
            session_id = self.active_id()
            if session_id is not None:
                with self.ctx.db.connection() as conn:
                    conn.execute("UPDATE automation_sessions SET status = 'on_break' WHERE id = ?", (session_id,))
            self.ctx.audit.record("session.break_now", actor=actor, source="desktop", details={"minutes": minutes})
            self.ctx.bus.publish("session.break", active=True, until=iso(until), reason="you asked for a break")
            return until

    def end_break(self, actor: str = "user") -> bool:
        """Ends a break now (a manual break, a scheduled break, or a 'manual resume' wait)."""
        with self._lock:
            session_id = self.active_id()
            on_break = self.manual_break_until is not None or self._paused_by_me or bool(self.engine.hold_reason)
            if session_id is not None:
                on_break = on_break or self._row(session_id)["status"] == "on_break"
            if not on_break:
                return False
            self.manual_break_until = None
            self._waiting_for_user = False
            if session_id is not None:
                now = utc(self.clock())
                block = next((b for b in self.blocks(session_id) if b.kind == "break" and b.start <= now < b.end), None)
                if block is not None:
                    with self.ctx.db.connection() as conn:
                        conn.execute("UPDATE break_schedules SET status = 'done', actual_end = ? WHERE id = ?",
                                     (iso(now), block.id))
                self._leave_break(session_id)
            else:
                self._resume_engine()
            self.ctx.audit.record("session.end_break", actor=actor, source="desktop")
            self.ctx.bus.publish("session.break", active=False, until=None, reason="break ended")
            return True

    # ───────────── the clock ─────────────
    def tick(self, now: datetime | None = None) -> None:
        with self._lock:
            now = utc(now or self.clock())
            if self.manual_break_until is not None:
                if now >= self.manual_break_until:
                    self.end_break(actor="session")
                return
            session_id = self.active_id()
            if session_id is None:
                return
            row = self._row(session_id)
            started = parse(row["started_at"])
            if now >= started + timedelta(minutes=row["total_duration_min"]):
                self.stop(actor="session", completed=True)
                return
            plan = self._plan(row)
            self._enforce_task_limit(plan, now)
            if self._waiting_for_user:
                return
            current = next((b for b in self.blocks(session_id) if b.start <= now < b.end), None)
            outside_hours = self._outside_hours(plan, now)
            want_break = outside_hours or (current is not None and current.kind == "break")
            if want_break and row["status"] == "active":
                if current is not None and current.kind == "break":
                    with self.ctx.db.connection() as conn:
                        conn.execute("UPDATE break_schedules SET status = 'in_progress', actual_start = ? WHERE id = ?",
                                     (iso(now), current.id))
                until = "working hours" if outside_hours else local_hm(current.end)
                with self.ctx.db.connection() as conn:
                    conn.execute("UPDATE automation_sessions SET status = 'on_break' WHERE id = ?", (session_id,))
                self._enter_break(f"{SESSION_REASON} until {until}", plan.break_mode)
                self.ctx.bus.publish("session.break", active=True, until=iso(current.end) if current else None,
                                     reason="outside working hours" if outside_hours else "scheduled break")
            elif not want_break and row["status"] == "on_break":
                with self.ctx.db.connection() as conn:
                    conn.execute("UPDATE break_schedules SET status = 'done', actual_end = ? WHERE session_id = ? "
                                 "AND kind = 'break' AND status = 'in_progress'", (iso(now), session_id))
                if plan.resume_mode == "manual":
                    self._waiting_for_user = True
                    self.ctx.bus.publish("session.break", active=True, until=None,
                                         reason="break over: waiting for you to resume")
                    return
                self._leave_break(session_id)
                self.ctx.bus.publish("session.break", active=False, until=None, reason="break over")
            if current is not None and current.kind == "work" and current.status == "pending":
                with self.ctx.db.connection() as conn:
                    conn.execute("UPDATE break_schedules SET status = 'in_progress', actual_start = ? WHERE id = ?",
                                 (iso(now), current.id))
                    conn.execute("UPDATE break_schedules SET status = 'done', actual_end = ? WHERE session_id = ? "
                                 "AND kind = 'work' AND status = 'in_progress' AND id != ?",
                                 (iso(now), session_id, current.id))

    @staticmethod
    def _outside_hours(plan: SessionPlan, now: datetime) -> bool:
        if not plan.schedule_start:
            return False
        local = now.astimezone().strftime("%H:%M")
        start, end = plan.schedule_start, plan.schedule_end
        inside = start <= local < end if start <= end else (local >= start or local < end)
        return not inside

    def _enforce_task_limit(self, plan: SessionPlan, now: datetime) -> None:
        task_id = self.engine.current_task
        if not plan.max_task_min or task_id is None:
            return
        task = self.ctx.tasks.get(task_id)
        started = parse(task.started_at)
        if started and now - started > timedelta(minutes=plan.max_task_min):
            self.ctx.tasks.log(task_id, "WARNING", "session.time_limit",
                               f"Stopped: longer than the session's {plan.max_task_min}-minute task limit.")
            self.engine.cancel(task_id, actor="session time limit")

    # ───────────── engine control ─────────────
    def _enter_break(self, reason: str, mode: str) -> None:
        if mode == "finish_task":
            self.engine.hold_reason = reason
            return
        if not self.engine.paused:
            self.engine.pause(reason, actor="session")
            self._paused_by_me = True
        self.engine.hold_reason = reason

    def _resume_engine(self) -> None:
        self.engine.hold_reason = None
        if self._paused_by_me:
            self._paused_by_me = False
            if self.engine.paused and (self.engine.pause_reason or "").startswith(SESSION_REASON):
                self.engine.resume(actor="session")
        self.engine.wake()

    def _leave_break(self, session_id: int) -> None:
        self._waiting_for_user = False
        self._resume_engine()
        with self.ctx.db.connection() as conn:
            conn.execute("UPDATE automation_sessions SET status = 'active' WHERE id = ? AND status = 'on_break'",
                         (session_id,))

    def _publish(self, session_id: int, what: str, **extra) -> None:
        self.ctx.bus.publish("session.changed", session_id=session_id, what=what, **extra)

    # ───────────── report ─────────────
    def report(self, session_id: int) -> str:
        row = self._row(session_id)
        with self.ctx.db.connection() as conn:
            tasks = conn.execute("SELECT id, title, status FROM tasks WHERE session_id = ? ORDER BY id",
                                 (session_id,)).fetchall()
        blocks = self.blocks(session_id)
        breaks = sum(1 for b in blocks if b.kind == "break" and b.status == "done")
        started, ended = parse(row["started_at"]), parse(row["ended_at"]) or utc(self.clock())
        minutes = int((ended - started).total_seconds() // 60) if started else 0
        counts: dict[str, int] = {}
        for t in tasks:
            counts[t["status"]] = counts.get(t["status"], 0) + 1
        lines = [f"Session report: {row['name'] or 'Work session'} (#{session_id})",
                 f"Ran {minutes} min with {breaks} break(s).",
                 "Tasks: " + (", ".join(f"{n} {s}" for s, n in sorted(counts.items())) or "none")]
        lines += [f"  #{t['id']} [{t['status']}] {t['title'][:60]}" for t in tasks[:20]]
        return "\n".join(lines)
