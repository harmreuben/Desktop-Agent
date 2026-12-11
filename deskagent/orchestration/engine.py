"""The agent engine: takes queued tasks and carries them out.

    queued → planning → running → (each step: run tool → verify → checkpoint)
           → report → completed          (or failed / cancelled)

A step only counts as done when its verifier passes. Steps whose risk level
needs approval are refused until the approval workflow exists (Phase 10).
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path

from deskagent.ai.base import LLMClient
from deskagent.ai.planner import MAX_ROUNDS, SCREEN_MAX_ROUNDS, Planner, summarise
from deskagent.bootstrap import AppContext
from deskagent.core.cancellation import CancellationToken, PauseGate
from deskagent.core.errors import (
    AgentError, ApprovalDenied, ApprovalRequired,
    EmergencyStopActive, EnvironmentProblem, OperationCancelled, TaskLimitReached, TransientError,
    VerificationFailed, classify,
)
from deskagent.core.task_state import TERMINAL, TaskStatus
from deskagent.orchestration.task_service import StepSpec, TaskRecord
from deskagent.security.file_access import FileAccessPolicy, default_policy
from deskagent.tools.base import APPROVAL_REQUIRED, ToolContext, ToolRegistry
from deskagent.tools.builtin import default_registry

log = logging.getLogger("deskagent.engine")

MAX_RECOVERIES = 3  # failed steps the agent may work around per task
MAX_MINUTES_KEY, MAX_MINUTES_DEFAULT = "agent.max_task_minutes", 120  # a task never runs longer than this
CLOSE_APPS_KEY = "agent.close_opened_apps"  # on by default: the desktop is left clean when a task ends
MAX_REPLY_KEY = "ai.max_tokens"  # longest AI reply; lower it (e.g. 1200) for free or low-credit services
AI_WAIT_MINUTES = 10   # when every AI service is busy mid-task, wait this long (checking each minute) before failing
LONGEST_ASKED_MINUTES = 12 * 60  # "work for N hours" is honoured up to 12 hours
WRAP_UP_MINUTES = 2    # with a time asked for in the message, start finishing this long before it is up
GRACE_MINUTES = 3      # ...and stop for certain this long after it


def requested_minutes(instruction: str) -> float | None:
    """“Work for 20 minutes”, “for 2 hours”, “for 1.5 hrs”, “for 90 min” → minutes; None if no time is asked."""
    import re

    match = re.search(r"\bfor\s+(?:about\s+|around\s+|exactly\s+)?(\d+(?:\.\d+)?)\s*"
                      r"(minutes?|mins?|hours?|hrs?|h)\b", instruction, re.IGNORECASE)
    if not match:
        return None
    value, unit = float(match.group(1)), match.group(2).lower()
    minutes = value * 60 if unit.startswith("h") else value
    return minutes if 1 <= minutes <= 24 * 60 else None
MAX_STEPS_KEY, MAX_STEPS_DEFAULT = "agent.max_task_steps", 1000       # nor takes more steps than this
# Screen mode: after these, the cursor glides to the window that was opened, so the user sees where work is.
POINTER_FOLLOWS = {"desktop.open_app", "desktop.open_file", "desktop.open_in"}
STEP_ATTEMPTS = 2  # transient tool failures are retried once
PAUSE_ON_INPUT_KEY = "speed.pause_on_user_input"
MAX_OBSERVATION = 8000

LLMFactory = Callable[[], LLMClient]


class AgentEngine:
    def __init__(self, ctx: AppContext, llm_factory: LLMFactory, registry: ToolRegistry | None = None,
                 policy: FileAccessPolicy | None = None, home: Path | None = None, desktop=None) -> None:
        self.ctx = ctx
        self.llm_factory = llm_factory
        self.quick_factory = None  # optional: a cheaper model for short jobs such as the final summary
        self.current_step: str | None = None
        self.desktop = desktop
        if registry is None:
            from deskagent.tools.office import register_office_tools

            registry = default_registry()
            register_office_tools(registry)
            if desktop is not None:
                from deskagent.tools.desktop import register_desktop_tools
                from deskagent.tools.screen import register_screen_tools
                from deskagent.tools.visible_code import register_visible_code_tools
                from deskagent.tools.visible_files import register_visible_file_tools

                register_desktop_tools(registry)
                register_screen_tools(registry)
                register_visible_file_tools(registry)
                register_visible_code_tools(registry)
            from deskagent.tools.coding import register_coding_tools
            from deskagent.tools.memory import register_memory_tools

            from deskagent.tools.browser import register_browser_tools

            register_coding_tools(registry)
            register_memory_tools(registry)
            register_browser_tools(registry)
            from deskagent.tools.files_risky import register_risky_file_tools

            register_risky_file_tools(registry)
        self.registry = registry
        self.screenshots = ctx.settings.resolved_data_dir / "screenshots"
        from deskagent.humanspeed.activity import AgentActivity

        self.pause_gate = PauseGate()
        self.pause_reason: str | None = None
        self.activity = AgentActivity()
        self.home = (home or Path.home()).resolve()
        self.workspace = ctx.settings.resolved_workspace_dir
        self.policy = policy or default_policy(self.home, self.workspace, ctx.settings.resolved_data_dir)
        from deskagent.coding.project import CodeSpace
        from deskagent.coding.roots import CodeRoots

        data_dir = ctx.settings.resolved_data_dir
        from deskagent.memory.store import MemoryStore

        self.memory = MemoryStore(ctx.db, ctx.redactor)
        from deskagent.browser.session import BrowserManager

        self.browser = BrowserManager(ctx)
        from deskagent.approvals.service import ApprovalService

        self.approvals = ApprovalService(ctx)
        self.hold_reason: str | None = None  # set during a "finish the task" break: no new tasks start
        self.code = CodeSpace(CodeRoots(ctx.preferences, self.workspace, data_dir, self.home),
                              backups=self.workspace / ".backups" / "code", servers_dir=data_dir / "servers",
                              redact=ctx.redactor.redact)
        self._tokens: dict[int, CancellationToken] = {}
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.current_task: int | None = None

    # ───────────── background loop ─────────────
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="deskagent-engine", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        with self._lock:
            for token in self._tokens.values():
                token.cancel("DeskAgent is closing")
        if self._thread:
            self._thread.join(timeout)
        if self.code.servers is not None:
            self.code.servers.stop_all()

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def wake(self) -> None:
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            if self.pause_gate.paused or self.hold_reason:  # paused or on a break: start nothing new
                self._wake.wait(1.0)
                self._wake.clear()
                continue
            task = self.ctx.tasks.next_queued()
            if task is None:
                self._wake.wait(2.0)
                self._wake.clear()
                continue
            try:
                self.run_task(task.id)
            except Exception:  # never let one task kill the engine
                log.exception("Engine error on task %s", task.id)

    def _speed(self, process: str | None):
        from deskagent.humanspeed.params import params_for

        return params_for(self.ctx.db, process)

    def _typing_note(self) -> str:
        """Tell the planner how slow typing is, so it sizes files to the time (task #60: one small file took 15 minutes)."""
        try:
            per_1000 = self._speed("code.exe").seconds_to_type(1000) / 60
        except Exception:  # noqa: BLE001
            return ""
        if per_1000 <= 0:
            return ""
        return (f"\nTyping speed: every key is pressed by hand like a person, so 1,000 characters take about "
                f"{per_1000:.0f} minutes (a 30-line file is about {per_1000 * 0.9:.0f}). Plan files to fit the time "
                "left: short, no long comments, a few files at a time; a file that cannot be finished in the time "
                "left is refused.")

    def release_inputs(self) -> None:
        """Let go of every mouse button and modifier key DeskAgent might be holding."""
        if self.desktop is None:
            return
        try:
            self.desktop.release_all()
        except Exception:  # noqa: BLE001 - releasing must never raise
            log.warning("Could not release held keys/buttons", exc_info=True)

    def emergency_stop(self, actor: str = "user", source: str = "desktop") -> list[int]:
        """Take mouse and keyboard away from every task at once and cancel them."""
        previous_owner = self.ctx.desktop_lock.emergency_stop()
        self.release_inputs()
        if self.pause_gate.paused:  # cancelled tasks must not stay parked behind a pause
            self.pause_gate.resume()
            self.pause_reason = None
            self.ctx.bus.publish("agent.paused", paused=False, reason=None)
        with self._lock:
            stopped = list(self._tokens)
            for token in self._tokens.values():
                token.cancel("emergency stop")
        self.ctx.audit.record("agent.emergency_stop", actor=actor, source=source,
                              details={"tasks": stopped, "had_control": previous_owner})
        self.ctx.bus.publish("agent.emergency_stop", tasks=stopped, active=True)
        log.warning("EMERGENCY STOP by %s: cancelled tasks %s", actor, stopped)
        return stopped

    def resume_control(self, actor: str = "user") -> None:
        self.ctx.desktop_lock.reset_emergency()
        self.ctx.audit.record("agent.resume_control", actor=actor, source="desktop")
        self.ctx.bus.publish("agent.emergency_stop", tasks=[], active=False)

    @property
    def emergency_stopped(self) -> bool:
        return self.ctx.desktop_lock.emergency_stopped

    def _task_parked(self, task_id: int, parked: bool) -> None:
        """Runs in the task's own thread at the moment it stops for a pause, and again when it goes on, so the
        task's recorded state is always what it is really doing (PAUSED while it waits)."""
        tasks = self.ctx.tasks
        try:
            status = tasks.get(task_id).status
            if parked and status == TaskStatus.RUNNING:
                tasks.transition(task_id, TaskStatus.PAUSED, reason=self.pause_reason or "paused")
                self.release_inputs()
            elif not parked and status == TaskStatus.PAUSED:
                tasks.transition(task_id, TaskStatus.RUNNING, reason="resumed")
        except Exception:  # noqa: BLE001 - recording the state must never break the task
            log.warning("Could not record pause state for task %s", task_id, exc_info=True)

    # ───────────── pause / resume ─────────────
    @property
    def paused(self) -> bool:
        return self.pause_gate.paused

    def pause(self, reason: str = "paused by you", actor: str = "user") -> None:
        """Running tasks stop at their next safe point and wait; nothing is cancelled."""
        if self.pause_gate.paused:
            return
        self.pause_gate.pause()
        self.pause_reason = reason
        self.ctx.audit.record("agent.pause", actor=actor, source="desktop", details={"reason": reason})
        self.ctx.bus.publish("agent.paused", paused=True, reason=reason)
        log.info("Agent paused: %s", reason)

    def resume(self, actor: str = "user") -> None:
        if not self.pause_gate.paused:
            return
        self.pause_gate.resume()
        self.pause_reason = None
        self.ctx.audit.record("agent.resume", actor=actor, source="desktop")
        self.ctx.bus.publish("agent.paused", paused=False, reason=None)

    TAKEN_REASON = "you took control"

    def take_control(self, actor: str = "user") -> None:
        """You have the mouse and keyboard: nothing more is typed or clicked, held keys are released, and the
        task waits (with its place kept) until you give control back. Moving the mouse alone never resumes it."""
        self.pause(self.TAKEN_REASON, actor=actor)
        self.release_inputs()

    def give_back_control(self, actor: str = "user") -> None:
        if self.pause_gate.paused:
            self.resume(actor=actor)

    def user_input_detected(self, kind: str) -> None:
        """You touched the mouse or keyboard while a task had control."""
        if self.ctx.preferences.get(PAUSE_ON_INPUT_KEY, True):
            self.pause(f"you used the {kind}", actor="you")

    def takeover_monitor(self):
        """Background watcher that pauses tasks when you take over (None without desktop control)."""
        if self.desktop is None:
            return None
        from deskagent.humanspeed.activity import TakeoverMonitor

        lock = self.ctx.desktop_lock
        return TakeoverMonitor(
            activity=self.activity, cursor=self.desktop.cursor,
            last_input=getattr(self.desktop, "last_input_tick", None) or (lambda: None),
            task_in_control=lambda: (lock.owner or "").startswith("task:") and not self.paused
            and not lock.emergency_stopped,
            enabled=lambda: bool(self.ctx.preferences.get(PAUSE_ON_INPUT_KEY, True)),
            on_takeover=self.user_input_detected)

    def cancel(self, task_id: int, actor: str = "user") -> None:
        """Cancel a running task (stops at the next safe point) or a queued one."""
        with self._lock:
            token = self._tokens.get(task_id)
        if token is not None:
            token.cancel(f"cancelled by {actor}")
            return
        task = self.ctx.tasks.get(task_id)
        if task.status not in TERMINAL:
            self.ctx.tasks.transition(task_id, TaskStatus.CANCELLED, actor=actor, reason="cancelled")

    VISIBLE_KEY = "agent.screen_default"

    def visible_only(self) -> bool:
        """Screen mode for every task: on by default wherever desktop control exists (Windows)."""
        return self.desktop is not None and bool(self.ctx.preferences.get(self.VISIBLE_KEY, True))

    # ───────────── one task ─────────────
    def run_task(self, task_id: int) -> TaskRecord:
        tasks, bus = self.ctx.tasks, self.ctx.bus
        token = CancellationToken()
        with self._lock:
            self._tokens[task_id] = token
        self.current_task = task_id
        task = tasks.get(task_id)
        self.pause_gate.on_park = lambda parked: self._task_parked(task_id, parked)
        if not task.on_screen and task.mode == "auto" and self.visible_only():
            # Visible-only (the default on Windows): every task that does anything runs on screen, from every
            # source (Chat, Telegram, the command line, the local API, follow-up milestones).
            with self.ctx.db.connection() as conn:
                conn.execute("UPDATE tasks SET on_screen = 1 WHERE id = ?", (task_id,))
            task = tasks.get(task_id)
        try:
            tasks.transition(task_id, TaskStatus.PLANNING)
            from deskagent.ai.demo import DemoLLM, is_demo

            llm = DemoLLM() if is_demo(task.instruction) else self.llm_factory()
            if task.on_screen and self.desktop is None:
                raise EnvironmentProblem("Screen mode needs desktop control, which is only available on Windows.")
            if task.mode != "auto":
                registry = self.registry.read_only()
            elif task.on_screen:
                registry = self.registry.screen_only()
            else:
                registry = self.registry
            planner = Planner(llm, registry, self.home, self.workspace)
            planner.max_tokens = int(self.ctx.preferences.get(MAX_REPLY_KEY, 2000) or 2000)
            tool_ctx = ToolContext(policy=self.policy, workspace=self.workspace, home=self.home, token=token,
                                   desktop=self.desktop, desktop_lock=self.ctx.desktop_lock,
                                   owner=f"task:{task_id}", artifacts=self.screenshots,
                                   speed=self._speed, pause_gate=self.pause_gate, activity=self.activity,
                                   on_user_input=self.user_input_detected, code=self.code,
                                   memory=self.memory, browser=self.browser, images=[],
                                   visible_pointer=task.on_screen, made_files=set(), launched={})
            self._task_ctx = tool_ctx
            notes = self.memory.planner_notes(task.instruction) + self._recent_context(task)
            results: list[tuple[str, str]] = []
            executed = 0
            only_reply = True
            rounds = SCREEN_MAX_ROUNDS if task.on_screen else MAX_ROUNDS
            recoveries = 0.0  # failures the agent may still work around; two good steps earn one back
            started = time.monotonic()
            max_minutes = float(self.ctx.preferences.get(MAX_MINUTES_KEY, MAX_MINUTES_DEFAULT) or MAX_MINUTES_DEFAULT)
            asked = requested_minutes(task.instruction)
            if asked is not None:  # the time you asked for in the message is this task's limit (even above Settings)
                max_minutes = min(asked + GRACE_MINUTES, LONGEST_ASKED_MINUTES)
            tool_ctx.deadline = started + (asked if asked is not None else max_minutes) * 60
            self._window_handles()  # to list, if it fails, the windows this task opened
            max_steps = int(self.ctx.preferences.get(MAX_STEPS_KEY, MAX_STEPS_DEFAULT) or MAX_STEPS_DEFAULT)
            unresolved: list[tuple[str, AgentError, int]] = []  # failed steps not yet redone successfully
            for round_no in range(1, rounds + 1):
                shots = list(tool_ctx.images)
                tool_ctx.images.clear()  # each round sees only the screenshots taken since the last plan
                used = (time.monotonic() - started) / 60
                if asked is not None and used >= asked - WRAP_UP_MINUTES:
                    clock = (f"\n\nTIME IS UP: the user asked for {asked:g} minutes and {used:.0f} have passed. "
                             "Do not start anything new: at most finish the piece you are on, then stop now "
                             "(continue_after false) with a short summary of what was done and what is left.")
                elif asked is not None:
                    clock = (f"\n\nTime: the user asked for {asked:g} minutes; {used:.0f} have passed "
                             f"({asked - used:.0f} left). Keep working in small finished pieces (continue_after "
                             f"true) until {asked - WRAP_UP_MINUTES:g} minutes, then wrap up. {executed} steps so far.")
                else:
                    clock = (f"\n\nTime: you have been working {used:.0f} of at most {max_minutes:g} minutes on "
                             f"this task ({max_minutes - used:.0f} left) and taken {executed} of at most {max_steps} "
                             "steps. When the job is done, stop (continue_after false).")
                if task.on_screen:
                    clock += self._typing_note()
                plan = self._plan_waiting_for_ai(planner, task, token, results, round_no, notes + clock, shots)
                token.raise_if_cancelled()
                specs = [StepSpec(s.description, s.tool, s.arguments, registry.get(s.tool).risk,
                                  s.verification or None) for s in plan.steps]
                step_ids = tasks.add_steps(task_id, specs)
                bus.publish("task.plan", task_id=task_id, goal=plan.goal, round=round_no,
                            steps=[s.description for s in plan.steps])
                if round_no == 1:
                    tasks.transition(task_id, TaskStatus.RUNNING)
                else:
                    tasks.log(task_id, "INFO", "task.replan", f"Round {round_no}: {len(specs)} more step(s).")

                failed_round = False
                for position, (step, step_id) in enumerate(zip(plan.steps, step_ids)):
                    self.pause_gate.checkpoint(token)  # waits here while paused
                    if executed >= max_steps:
                        raise TaskLimitReached(f"Stopped: this task reached its limit of {max_steps} steps. "
                                               "Nothing more was done. Ask again to continue.")
                    if time.monotonic() - started > max_minutes * 60:
                        raise TaskLimitReached(f"Stopped: this task reached its time limit of {max_minutes:g} "
                                               "minutes. Nothing more was done. Ask again to continue.")
                    try:
                        observation, commit = self._run_step(task_id, executed, step, step_id, tool_ctx)
                    except (OperationCancelled, EmergencyStopActive, ApprovalDenied):
                        raise  # you stopped it or said no: never work around that
                    except AgentError as exc:
                        recoveries += 1.0
                        allowed = MAX_RECOVERIES if asked is None else max(MAX_RECOVERIES, int(asked / 20))
                        if recoveries > allowed or round_no >= rounds:
                            raise
                        unresolved.append((step.tool, exc, step_id))
                        # like a person: look at what went wrong and try another way
                        tasks.update_step(step_id, "skipped", f"Failed: {exc}. The agent tried another way.")
                        for later in step_ids[position + 1:]:
                            tasks.update_step(later, "skipped", "Not run: an earlier step failed.")
                        tasks.log(task_id, "WARNING", "task.recover", f"Step failed, re-planning: {exc}")
                        results.append((step.description, f"FAILED: {exc}\nFind the cause, then fix it or take "
                                                          "another approach. Do not repeat the same step unchanged."))
                        failed_round = True
                        break
                    results.append((step.description, observation))
                    recoveries = max(0.0, recoveries - 0.5)
                    unresolved = [u for u in unresolved if u[0] != step.tool]  # the same kind of action worked: fixed
                    executed += 1
                    only_reply = only_reply and step.tool == "agent.reply"
                    tasks.add_checkpoint(task_id, list(range(executed)), [],
                                         {"last_observation": observation[:1000], "round": round_no},
                                         verified=True, git_commit=commit)
                if failed_round:
                    continue
                if not plan.continue_after:
                    break
            else:
                tasks.log(task_id, "WARNING", "task.rounds", f"Stopped after {rounds} planning rounds.")

            if unresolved:  # gave up on a failed step: never report that as done
                for _tool, err, failed_step in unresolved:
                    tasks.update_step(failed_step, "failed", str(err))
                raise unresolved[0][1]
            if only_reply and len(results) == 1:
                summary = results[0][1]
            else:
                quick = None
                if self.quick_factory is not None and not isinstance(llm, DemoLLM):
                    try:
                        quick = self.quick_factory()
                    except AgentError:
                        quick = None
                summary = summarise(quick or llm, task.instruction, results, token)
            token.raise_if_cancelled()
            followup, why_not = (self._queue_followup(task, plan.next_task, token) if task.mode == "auto"
                                 else (None, None))
            if followup is not None:
                summary = f"{summary}\n\nYou said yes: the next part is task #{followup.id}: {followup.title}"
            elif why_not == "declined":
                summary = (f"{summary}\n\nStopped here, as you chose. Not started: {plan.next_task[:300]}. "
                           "Ask again whenever you want to continue.")
            elif why_not == "limit":
                summary = (f"{summary}\n\nNot started (the follow-up limit was reached): {plan.next_task[:300]}. "
                           "Ask again to continue.")
            summary += self._close_opened_apps()
            done = tasks.complete(task_id, summary)
            bus.publish("task.result", task_id=task_id, summary=summary, ok=True)
            return done
        except OperationCancelled as exc:
            if isinstance(exc, EmergencyStopActive) and not self.ctx.desktop_lock.emergency_stopped:
                self.emergency_stop(actor="fail-safe corner", source="fail-safe")
            self._finish_cancelled(task_id, str(exc))
        except Exception as exc:  # noqa: BLE001 — every failure is recorded and reported
            self._finish_failed(task_id, exc)
        finally:
            self._task_ctx = None
            self.pause_gate.on_park = None
            self.release_inputs()  # no key or mouse button is ever left held down after a task
            self.browser.close()  # one browser per task; its profile (cookies) stays for next time
            with self._lock:
                self._tokens.pop(task_id, None)
            self.current_task = None
            lock = self.ctx.desktop_lock
            while lock.owner == f"task:{task_id}":
                lock.release(f"task:{task_id}")
        return tasks.get(task_id)

    def _run_step(self, task_id: int, index: int, step, step_id: int, tool_ctx: ToolContext) -> str:
        self.current_step = f"{step.description} ({step.tool})"  # shown on the Live panel and in /status
        tool = self.registry.get(step.tool)
        args = tool.parse_args(step.arguments)
        tool_ctx.approved = False
        if tool.risk in APPROVAL_REQUIRED:  # risky by nature: ask before running it at all
            self._get_approval(task_id, step_id, tool.risk, f"{step.description} ({step.tool})",
                               {"tool": step.tool, "arguments": args.model_dump()}, tool_ctx.token)
            tool_ctx.approved = True
        try:
            return self._attempt_step(task_id, index, step, step_id, tool, args, tool_ctx)
        finally:
            tool_ctx.approved = False  # a yes covers this one step only

    CONTEXT_MINUTES = 60

    def _recent_context(self, task) -> str:
        """What happened in your previous task in the same conversation, so "why?" or "try again" make sense."""
        from datetime import datetime, timedelta, timezone

        with self.ctx.db.connection() as conn:
            me = conn.execute("SELECT telegram_user_ref, parent_task_id FROM tasks WHERE id = ?", (task.id,)).fetchone()
            if me is None or me["parent_task_id"] is not None:
                return ""  # follow-up milestones carry their own context
            row = conn.execute(
                "SELECT id, instruction, status, result_summary, error_message, finished_at FROM tasks "
                "WHERE id < ? AND source = ? AND COALESCE(telegram_user_ref, -1) = COALESCE(?, -1) "
                "AND status IN ('completed', 'failed', 'cancelled') ORDER BY id DESC LIMIT 1",
                (task.id, task.source, me["telegram_user_ref"])).fetchone()
            if row is None or not row["finished_at"]:
                return ""
            finished = datetime.fromisoformat(row["finished_at"].replace("Z", "+00:00"))
            if datetime.now(timezone.utc) - finished > timedelta(minutes=self.CONTEXT_MINUTES):
                return ""
            steps = conn.execute("SELECT description, status, observation FROM task_steps WHERE task_id = ? "
                                 "ORDER BY step_index", (row["id"],)).fetchall()
        lines = [f"- {s['description']}: {s['status']}" + (f" ({(s['observation'] or '')[:200]})"
                                                           if s["status"] in ("failed", "skipped") else "")
                 for s in steps[:12]]
        outcome = row["result_summary"] or row["error_message"] or ""
        text = (f"\n\nEarlier in this conversation (context only; the new message above is what to do now): task "
                f"#{row['id']} “{row['instruction'][:300]}” ended {row['status']}. Result: {outcome[:600]}\nIts steps:\n"
                + "\n".join(lines))
        return self.ctx.redactor.redact(text)[:2500]

    FOLLOWUP_KEY = "agent.max_followups"

    def _queue_followup(self, task, next_task: str | None, token=None):
        """Big jobs continue as follow-up tasks (milestones), but only when you say yes to each one, and never
        more than the limit you set. Returns (task or None, None | "limit" | "declined")."""
        if not next_task or not next_task.strip():
            return None, None
        tasks = self.ctx.tasks
        chain = tasks.chain(task.id)
        limit = int(self.ctx.preferences.get(self.FOLLOWUP_KEY, 3) or 0)
        if len(chain) > limit:
            tasks.log(task.id, "WARNING", "task.followup_limit",
                      f"Reached the limit of {limit} follow-up milestones; not continuing.")
            return None, "limit"
        try:  # this part is done; the next one starts only if you say yes
            self._get_approval(task.id, None, "write", f"Continue with the next part: {next_task.strip()[:300]}",
                               {"next_part": next_task.strip()[:1500], "part": len(chain) + 1}, token)
        except ApprovalDenied:
            # This part itself is finished; only the next part was declined, so the task completes normally.
            if tasks.get(task.id).status == TaskStatus.WAITING_FOR_APPROVAL:
                tasks.transition(task.id, TaskStatus.RUNNING, reason="next part declined")
            tasks.log(task.id, "INFO", "task.followup_declined", "You chose not to continue to the next part.")
            return None, "declined"
        root = tasks.get(chain[0])
        instruction = (f"{next_task.strip()}\n\n(This continues the job you asked for: “{root.instruction[:600]}”. "
                       f"Milestone {len(chain) + 1}.)")
        followup = tasks.create_task(instruction, task.source, title=next_task.strip()[:120], mode="auto",
                                     on_screen=task.on_screen, parent_task_id=task.id)
        tasks.log(task.id, "INFO", "task.followup", f"Queued the next milestone as task #{followup.id}.")
        self.ctx.bus.publish("task.followup", task_id=task.id, followup_id=followup.id, title=followup.title)
        return followup, None

    def _get_approval(self, task_id: int, step_id: int | None, action: str, summary: str, details: dict,
                      token) -> None:
        tasks = self.ctx.tasks
        tasks.transition(task_id, TaskStatus.WAITING_FOR_APPROVAL, reason=summary[:200])
        tasks.log(task_id, "INFO", "approval.wait", f"Waiting for your approval: {summary}")
        approval = self.approvals.ask(task_id, action, summary, token=token, step_id=step_id, details=details)
        if approval.status == "approved":
            tasks.transition(task_id, TaskStatus.RUNNING, reason=f"approved by {approval.decided_by}")
            tasks.log(task_id, "INFO", "approval.yes", f"Approved by {approval.decided_by} ({approval.channel}).")
            return
        if approval.status == "rejected":
            raise ApprovalDenied(f"You said no to: {summary}. That was not done.")
        raise ApprovalDenied(f"No answer within {self.approvals.timeout_min} minutes, so this was not done: "
                               f"{summary}.")

    def _attempt_step(self, task_id: int, index: int, step, step_id: int, tool, args, tool_ctx: ToolContext):
        tasks, bus = self.ctx.tasks, self.ctx.bus
        asked = False
        for attempt in range(1, STEP_ATTEMPTS + 2):
            tasks.update_step(step_id, "running")
            bus.publish("task.step", task_id=task_id, index=index, description=step.description,
                        status="running", observation="")
            try:
                from deskagent.coding.runner import visible_commands
                from deskagent.tools.desktop import console_typist

                typist = console_typist(tool_ctx) if tool_ctx.visible_pointer and self.desktop is not None else None
                with visible_commands(tool_ctx.visible_pointer, typist):  # Screen mode: typed into a terminal
                    result = tool.run(args, tool_ctx)
                verified = tool.verify(args, result, tool_ctx)
                if tool_ctx.visible_pointer and result.ok and tool.name in POINTER_FOLLOWS:
                    from deskagent.tools.desktop import point_at_window

                    point_at_window(tool_ctx, (result.data or {}).get("handle") or (result.data or {}).get("hwnd"))
            except ApprovalRequired as exc:
                if asked or tool_ctx.approved:
                    tasks.update_step(step_id, "failed", str(exc))
                    raise
                # discovered while running (e.g. the button says "Pay now"): ask, then try once more
                asked = True
                self._get_approval(task_id, step_id, exc.action_type, exc.summary, exc.details, tool_ctx.token)
                tool_ctx.approved = True
                continue
            except TransientError as exc:
                if attempt < STEP_ATTEMPTS:
                    tasks.record_retry(task_id)
                    tool_ctx.token.sleep(1.0)
                    continue
                tasks.update_step(step_id, "failed", str(exc))
                raise
            except Exception as exc:  # any tool error marks the step failed, then the task fails
                tasks.update_step(step_id, "failed", str(exc))
                bus.publish("task.step", task_id=task_id, index=index, description=step.description,
                            status="failed", observation=str(exc))
                raise
            observation = result.observation[:MAX_OBSERVATION]
            status = "succeeded" if verified else "failed"
            if verified and result.data.get("output_path"):
                self._record_file(task_id, result.data["output_path"], "output")
                if result.data.get("backup_path"):
                    self._record_file(task_id, result.data["backup_path"], "backup")
            tasks.update_step(step_id, status, observation)
            bus.publish("task.step", task_id=task_id, index=index, description=step.description,
                        status=status, observation=observation)
            if not verified:
                raise VerificationFailed(f"Step {index + 1} ({step.description}) did not succeed: "
                                         f"{observation[:300]}")
            return observation, result.data.get("git_commit")
        raise AssertionError("unreachable")

    def _record_file(self, task_id: int, path: str, role: str) -> None:
        try:
            self.ctx.tasks.record_file(task_id, Path(path), role)
        except Exception:
            log.exception("Could not record file %s", path)

    def _finish_cancelled(self, task_id: int, reason: str) -> None:
        task = self.ctx.tasks.get(task_id)
        if task.status not in TERMINAL:
            self.ctx.tasks.transition(task_id, TaskStatus.CANCELLED, reason=reason)
        self.ctx.bus.publish("task.result", task_id=task_id, summary=f"Cancelled: {reason}", ok=False)

    def _finish_failed(self, task_id: int, exc: BaseException) -> None:
        log.warning("Task %s failed (%s): %s", task_id, classify(exc).value, exc)
        task = self.ctx.tasks.get(task_id)
        if task.status not in TERMINAL:
            self.ctx.tasks.fail(task_id, exc)
        note = self._close_opened_apps()
        left = [] if note else self._windows_left_open()
        if left:
            note = ("\n\nLeft open by this task (nothing was closed for you; Notepad or VS Code may hold unsaved "
                    "text): " + "; ".join(left[:8]))
        self.ctx.bus.publish("task.result", task_id=task_id, ok=False,
                             summary=f"Failed ({classify(exc).value}): {self.ctx.redactor.redact(str(exc))}{note}")

    # ───────────── helpers for long, visible work ─────────────
    def _window_handles(self) -> set[int]:
        self._windows_at_start: set[int] = set()
        if self.desktop is None:
            return self._windows_at_start
        try:
            self._windows_at_start = {w.handle for w in self.desktop.list_windows()}
        except Exception:  # noqa: BLE001
            pass
        return self._windows_at_start

    def _close_opened_apps(self) -> str:
        """When a task ends, close (on screen) the apps it opened, so the desktop is left clean. Windows that were open
        before the task are never touched; an app that asks to save keeps its window. Returns a line for the report."""
        ctx = getattr(self, "_task_ctx", None)
        if (ctx is None or not ctx.launched or self.desktop is None or not ctx.visible_pointer
                or self.paused or self.ctx.desktop_lock.emergency_stopped
                or not self.ctx.preferences.get(CLOSE_APPS_KEY, True)):
            return ""
        try:
            from deskagent.tools.visible_close import close_opened_apps

            closed, kept = close_opened_apps(ctx, getattr(self, "_windows_at_start", set()))
        except Exception:  # noqa: BLE001 - tidying up must never change how the task ended
            log.warning("Could not close the apps this task opened", exc_info=True)
            return ""
        parts = []
        if closed:
            parts.append("Closed what it opened: " + "; ".join(closed[:8]) + ".")
        if kept:
            parts.append("Left open: " + "; ".join(kept[:8]) + ".")
        return ("\n\n" + " ".join(parts)) if parts else ""

    def _windows_left_open(self) -> list[str]:
        before = getattr(self, "_windows_at_start", None)
        if self.desktop is None or before is None:
            return []
        try:
            return [w.title for w in self.desktop.list_windows()
                    if w.handle not in before and w.title and w.title.lower() not in ("taskbar", "program manager")]
        except Exception:  # noqa: BLE001
            return []

    def _plan_waiting_for_ai(self, planner, task, token, results, round_no, notes, shots):
        """Ask for the next plan. If every AI service is busy, wait (checking each minute, up to AI_WAIT_MINUTES)
        and carry on from the same place, instead of failing a task that was going well."""
        waited = 0.0
        while True:
            try:
                return planner.make_plan(task.instruction, token, history=results, round_no=round_no,
                                         mode=task.mode, notes=notes, on_screen=task.on_screen, images=shots)
            except TransientError as exc:
                if waited >= AI_WAIT_MINUTES * 60:
                    raise
                if waited == 0:
                    self.ctx.tasks.log(task.id, "WARNING", "task.waiting_for_ai",
                                       f"The AI is busy; waiting up to {AI_WAIT_MINUTES} minutes and then carrying "
                                       f"on: {str(exc)[:200]}")
                    self.ctx.bus.publish("task.waiting_for_ai", task_id=task.id, minutes=AI_WAIT_MINUTES)
                token.sleep(60)
                waited += 60


def create_engine(ctx: AppContext, desktop=None) -> AgentEngine:
    from deskagent.ai.factory import default_client, quick_client

    engine = AgentEngine(ctx, llm_factory=lambda: default_client(ctx), desktop=desktop)
    engine.quick_factory = lambda: quick_client(ctx)
    expired = engine.approvals.expire_all_pending()  # nobody is waiting for requests from a previous run
    if expired:
        log.info("Expired %d approval request(s) left from the previous run", expired)
    return engine
