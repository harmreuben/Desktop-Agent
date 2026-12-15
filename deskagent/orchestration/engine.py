"""The agent engine: takes queued tasks and carries them out.

    queued → planning → running → (each step: run tool → verify → checkpoint)
           → report → completed          (or failed / cancelled)

A step only counts as done when its verifier passes. Steps whose risk level
needs approval are refused until the approval workflow exists (Phase 10).
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path

from deskagent.ai.base import ChatMessage, LLMClient, complete_with_retry
from deskagent.ai.planner import MAX_ROUNDS, SCREEN_MAX_ROUNDS, Planner, PlanUnusable, summarise
from deskagent.bootstrap import AppContext
from deskagent.core.cancellation import CancellationToken, PauseGate
from deskagent.core.errors import (
    AgentError, ApprovalDenied, ApprovalRequired, ApprovalTimedOut,
    EmergencyStopActive, EnvironmentProblem, OperationCancelled, PermissionDenied, TaskLimitReached,
    TransientError, VerificationFailed, classify,
)
from deskagent.core.task_state import TERMINAL, TaskStatus
from deskagent.orchestration.issues import (BLOCKED, DECLINED, RETRY, ProblemList, is_test_run, near_target,
                                            proves_tests_pass, target_of)
from deskagent.orchestration.task_service import StepSpec, TaskRecord
from deskagent.security.file_access import FileAccessPolicy, default_policy
from deskagent.tools.base import APPROVAL_REQUIRED, ToolContext, ToolRegistry
from deskagent.tools.builtin import default_registry

log = logging.getLogger("deskagent.engine")

# 3.0: a failed step never ends a task. It goes on the fix-later list and the task carries on with the rest.
STUCK_PAUSE_AFTER = 8   # failed steps in a row with nothing working in between: wait a minute for things to settle
STUCK_STOP_AFTER = 24   # ...this many in a row with nothing working at all: stop with the report, not loop forever
FIXUP_SHARE, FIXUP_MIN, FIXUP_MAX = 0.15, 5.0, 60.0  # a timed job keeps this share of its time for the fix-up phase
FIXUP_ROUNDS = 8        # a job with no time set gets this many planning rounds for the fix-up phase
LESSONS_KEY, MAX_LESSONS = "agent.lessons", 60  # 4.2: what worked after a failure, reused in later jobs
EARLY_STOP_MINUTES = 20  # 5.0.2: a timed job that says "done" with more time left than this is sent back to check
EARLY_STOP_TIMES = 3     # …at least this many times (one more per half hour left, up to EARLY_STOP_MOST)
EARLY_STOP_MOST = 8      # 20.0.3: task #87 stopped after 3 of 6 hours with stages 7 and 8 barely done
PLAN_FAILURES = 4       # unusable AI replies in a row before the task stops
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
    if unit.startswith("h"):  # "for 6 hours 20 minutes", "for 6h 20min", "for 2 hours and 15 mins"
        more = re.match(r"\s*(?:and\s+)?(\d+)\s*(?:minutes?|mins?|m)\b", instruction[match.end():], re.IGNORECASE)
        if more:
            minutes += float(more.group(1))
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
        from deskagent.security.file_access import REACH_KEY

        self.reach = str(ctx.preferences.get(REACH_KEY, "machine") or "machine")
        self.policy = policy or default_policy(self.home, self.workspace, ctx.settings.resolved_data_dir,
                                               reach=self.reach)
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
        self._told: dict[int, list[str]] = {}  # 11.0: what you said to a running job, read at its next round

    def tell(self, text: str, task_id: int | None = None) -> int | None:
        """Pass a message to the job that is running (or to ``task_id``): the AI reads it at the start of its next
        round, as your words, and changes course if you asked it to. Returns the task it went to, or None."""
        target = task_id if task_id is not None else self.current_task
        if target is None or not text.strip():
            return None
        with self._lock:
            self._told.setdefault(target, []).append(text.strip()[:2000])
        self.ctx.tasks.log(target, "INFO", "task.told", f"You said while it worked: {text.strip()[:300]}")
        return target

    def _take_told(self, task_id: int) -> list[str]:
        with self._lock:
            return self._told.pop(task_id, [])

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

    def is_idle(self) -> bool:
        """No task running, waiting for a yes, paused or queued: a safe moment for an update."""
        if self.current_task is not None:
            return False
        busy = (TaskStatus.QUEUED, TaskStatus.PLANNING, TaskStatus.RUNNING, TaskStatus.WAITING_FOR_APPROVAL,
                TaskStatus.PAUSED, TaskStatus.RECOVERING)
        return not any(self.ctx.tasks.list_tasks(status, limit=1) for status in busy)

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

            from deskagent.ai.selftest import SelfTestLLM, is_selftest

            llm = (DemoLLM() if is_demo(task.instruction) else SelfTestLLM() if is_selftest(task.instruction)
                   else self.llm_factory())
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
                                   visible_pointer=task.on_screen, made_files=set(), launched={},
                                   vision=self._vision_for(llm))
            self._task_ctx = tool_ctx
            notes = self.memory.planner_notes(task.instruction) + self._recent_context(task) + \
                self._lessons_note(registry)
            results: list[tuple[str, str]] = []
            executed = 0
            only_reply = True
            rounds = SCREEN_MAX_ROUNDS if task.on_screen else MAX_ROUNDS
            started = time.monotonic()
            max_minutes = float(self.ctx.preferences.get(MAX_MINUTES_KEY, MAX_MINUTES_DEFAULT) or MAX_MINUTES_DEFAULT)
            asked = requested_minutes(task.instruction)
            if asked is not None:  # the time you asked for in the message is this task's limit (even above Settings)
                max_minutes = min(asked + GRACE_MINUTES, LONGEST_ASKED_MINUTES)
            tool_ctx.deadline = started + (asked if asked is not None else max_minutes) * 60
            self.job_started, self.job_asked = started, asked  # for the live job panel (3.1)
            self._window_handles()  # to list, if it fails, the windows this task opened
            max_steps = int(self.ctx.preferences.get(MAX_STEPS_KEY, MAX_STEPS_DEFAULT) or MAX_STEPS_DEFAULT)
            if asked is not None:  # a 10-hour job needs more rounds and steps than a 10-minute one
                rounds = max(rounds, int(asked * 1.5))
                max_steps = max(max_steps, int(asked * 8))
            self._rounds = rounds  # the AI is told the same number, so it does not stop at round 240
            # a busy AI service: a long job waits longer (a tenth of its time, at most an hour) before giving up
            self._ai_wait = (max(AI_WAIT_MINUTES, min(60, int(asked / 10))) if asked is not None and AI_WAIT_MINUTES
                             else AI_WAIT_MINUTES)  # 0 (tests): never wait
            reserve = min(FIXUP_MAX, max(FIXUP_MIN, (asked or 0) * FIXUP_SHARE))
            problems = ProblemList()  # failed steps: the task carries on, and comes back to them at the end
            self._problems = problems
            fixing = False            # the fix-up phase: the rest is done, now the listed problems
            fixup_rounds = 0
            sent_back = 0             # times a timed job was told it is not finished yet (task #82 stopped 7½ h early)
            worked_at_send = -1       # real steps done when it was last sent back (none since = it will not go on)
            ended_early = 0.0         # minutes left when a timed job finished anyway (said plainly in the report)
            in_a_row = 0              # failed steps with nothing working in between
            plan_failures = 0
            worked = 0                # steps that did real work (not only a reply)
            just_failed, failed_in = None, 0  # the last problem, and its round (an immediate redo fixes it)
            tests_failed: set[str] = set()  # projects whose tests failed with no file changed since (5.0.2)
            work_log: list[str] = []  # one line per step, so a long job never loses track of what it did
            carried = self._parent_resume(task)  # 4.0: a job that carries on after an interruption
            if carried:
                problems.load(carried.get("problems"))
                work_log.extend(str(line) for line in (carried.get("work_log") or [])[-150:])
            plan = None
            round_no = 0
            while round_no < rounds:
                round_no += 1
                shots = list(tool_ctx.images)
                tool_ctx.images.clear()  # each round sees only the screenshots taken since the last plan
                used = (time.monotonic() - started) / 60
                if not fixing and asked is not None and problems.to_retry() and used >= asked - reserve:
                    fixing = True
                    tasks.log(task_id, "INFO", "task.fixup", f"Fix-up phase: {len(problems.to_retry())} problem(s) "
                                                             "to solve in the time kept for it.")
                if fixing and asked is None:
                    fixup_rounds += 1
                    if fixup_rounds > FIXUP_ROUNDS:
                        break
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
                for said in self._take_told(task_id):
                    results.append(("(the user, while you work)",
                                    f"MESSAGE FROM THE USER: {said}\nThis comes from the user directly: follow it "
                                    "(it may change the plan or the priorities), within the usual safety rules."))
                extra = self._work_log(work_log) + problems.planner_note(fixing)
                try:
                    plan = self._plan_waiting_for_ai(planner, task, token, results, round_no, notes + clock + extra,
                                                     shots)
                except PlanUnusable as exc:  # a bad reply from the AI is not a reason to drop hours of work
                    plan_failures += 1
                    if plan_failures >= PLAN_FAILURES:
                        raise
                    tasks.log(task_id, "WARNING", "task.plan_retry", f"Asking the AI again: {str(exc)[:300]}")
                    results.append(("(planning)", f"Your last reply could not be used ({str(exc)[:300]}). Reply "
                                                  "with a SHORTER plan (at most 4 steps) as valid JSON."))
                    token.sleep(self.PLAN_RETRY_WAIT)
                    continue
                plan_failures = 0
                token.raise_if_cancelled()
                problems.mark(plan.fixed, plan.gave_up)
                specs = [StepSpec(s.description, s.tool, s.arguments, registry.get(s.tool).risk,
                                  s.verification or None) for s in plan.steps]
                step_ids = tasks.add_steps(task_id, specs)
                bus.publish("task.plan", task_id=task_id, goal=plan.goal, round=round_no,
                            steps=[s.description for s in plan.steps])
                if tasks.get(task_id).status == TaskStatus.PLANNING:
                    tasks.transition(task_id, TaskStatus.RUNNING)
                else:
                    tasks.log(task_id, "INFO", "task.replan", f"Round {round_no}: {len(specs)} more step(s).")

                failed_round = False
                for position, (step, step_id) in enumerate(zip(plan.steps, step_ids)):
                    self.pause_gate.checkpoint(token)  # waits here while paused
                    if task.on_screen:
                        self._wait_for_screen(task_id, token, started, max_minutes)
                    if executed >= max_steps:
                        raise TaskLimitReached(f"Stopped: this task reached its limit of {max_steps} steps. "
                                               "Nothing more was done. Ask again to continue."
                                               + self._problem_tail(problems))
                    if time.monotonic() - started > max_minutes * 60:
                        raise TaskLimitReached(f"Stopped: this task reached its time limit of {max_minutes:g} "
                                               "minutes. Nothing more was done. Ask again to continue."
                                               + self._problem_tail(problems))
                    rerun = self._same_failing_rerun(step, tests_failed)
                    if rerun:
                        tasks.update_step(step_id, "skipped", rerun)
                        for later in step_ids[position + 1:]:
                            tasks.update_step(later, "skipped", "Not run: an earlier step in its round was refused.")
                        tasks.log(task_id, "INFO", "task.rerun_refused", rerun)
                        results.append((step.description, rerun))
                        work_log.append(f"↺ {step.description[:110]} (not re-run: nothing changed)")
                        in_a_row += 1
                        if in_a_row >= STUCK_STOP_AFTER:
                            raise TaskLimitReached(f"Stopped: {in_a_row} steps in a row got nowhere."
                                                   + self._problem_tail(problems))
                        failed_round = True
                        break
                    try:
                        observation, commit = self._run_step(task_id, executed, step, step_id, tool_ctx)
                    except OperationCancelled:
                        raise  # you stopped it (or the emergency stop): never work around that
                    except ApprovalDenied as exc:
                        if not isinstance(exc, ApprovalTimedOut):
                            raise  # you said no: the task stops there, as before, so nothing works around it
                        self._carry_on_after(exc, step, step_id, step_ids, position, problems, results, work_log,
                                             task_id, DECLINED)
                        just_failed = None
                        in_a_row += 1
                        failed_round = True
                        break
                    except Exception as raw:  # noqa: BLE001 - see below
                        # 20.0.5: an unexpected error inside one step (tasks #86 and #88: "int() argument … not
                        # 'NoneType'" while a window closed) used to end a 10-hour job. It is now one problem on the
                        # fix-later list, logged in full for the diagnostics, and the job carries on.
                        exc = raw if isinstance(raw, AgentError) else self._internal_error(raw, step, task_id)
                        kind = BLOCKED if isinstance(exc, PermissionDenied) else RETRY
                        if kind == RETRY and is_test_run(step.tool, step.arguments):
                            tests_failed.add(target_of(step.arguments, step.tool))
                        just_failed = self._carry_on_after(exc, step, step_id, step_ids, position, problems, results,
                                                           work_log, task_id, kind)
                        failed_in = round_no
                        in_a_row += 1
                        self._keep_place(task_id, asked, started, work_log, problems)
                        if in_a_row >= STUCK_STOP_AFTER:
                            raise TaskLimitReached(
                                f"Stopped: {in_a_row} steps in a row failed with nothing working in between, so "
                                "carrying on would only repeat them." + self._problem_tail(problems)) from exc
                        if in_a_row % STUCK_PAUSE_AFTER == 0:
                            self._stuck_pause(task_id, in_a_row, exc, token)
                        failed_round = True
                        break
                    results.append((step.description, observation))
                    work_log.append(f"✓ {step.description[:110]}")
                    self._keep_place(task_id, asked, started, work_log, problems)
                    in_a_row = 0
                    worked += step.tool != "agent.reply"
                    self._note_change(step, tests_failed)
                    fixed_now = problems.succeeded(step.tool, step.arguments, step.description)
                    if (just_failed is not None and just_failed.open and just_failed.kind == RETRY
                            and step.tool == just_failed.tool and round_no == failed_in + 1
                            and not just_failed.target.startswith("tests=")
                            and near_target(just_failed.target, target_of(step.arguments, step.tool))):
                        problems.fix(just_failed, f"redone another way: “{step.description[:110]}” worked")
                        fixed_now.append(just_failed)
                    for fixed in fixed_now:
                        if fixed is just_failed:
                            just_failed = None
                        tasks.log(task_id, "INFO", "task.problem_fixed", f"Problem #{fixed.number} fixed: {fixed.how}")
                    executed += 1
                    only_reply = only_reply and step.tool == "agent.reply"
                    tasks.add_checkpoint(task_id, list(range(executed)), [],
                                         {"last_observation": observation[:1000], "round": round_no},
                                         verified=True, git_commit=commit)
                if failed_round:
                    continue
                if not plan.continue_after:
                    left = (asked - (time.monotonic() - started) / 60) if asked is not None else 0
                    if (asked is not None and not fixing and plan.next_task and plan.next_task.strip()
                            and left > WRAP_UP_MINUTES + 5):
                        # a timed job is never cut into parts: the next part simply continues in this task
                        results.append(("(next part)", "Carry straight on, in this same task, with: "
                                        + plan.next_task.strip()[:1500]))
                        plan.next_task = None
                        continue
                    limit = min(EARLY_STOP_MOST, max(EARLY_STOP_TIMES, int(left // 30)))
                    idle_twice = worked_at_send == worked and sent_back >= 2  # sent back, and did nothing since
                    if asked is not None and left > EARLY_STOP_MINUTES and sent_back < limit and not idle_twice:
                        sent_back += 1
                        worked_at_send = worked
                        open_now = problems.to_retry()
                        tasks.log(task_id, "INFO", "task.not_done_yet", f"The AI said it was done with {left:.0f} "
                                                                       f"minutes left; sent back ({sent_back}).")
                        results.append(("(not finished)", self._not_done_yet(left, open_now, sent_back, limit,
                                                                             task.instruction)))
                        fixing = fixing or bool(open_now)
                        continue
                    if asked is not None and left > EARLY_STOP_MINUTES:
                        ended_early = left
                    if fixing or not problems.to_retry():
                        break
                    fixing = True  # the job is done apart from the fix-later list: now solve those
                    tasks.log(task_id, "INFO", "task.fixup", f"Fix-up phase: {len(problems.to_retry())} problem(s) "
                                                             "to solve.")
            else:
                tasks.log(task_id, "WARNING", "task.rounds", f"Stopped after {rounds} planning rounds.")
            if plan is None:
                raise PlanUnusable("The AI did not produce a plan.")
            first = problems.first_unsolved()
            if first is not None and worked == 0 and first.exc is not None:
                # nothing at all worked: that is a failed task, not a finished one with problems
                if len(problems.items) > 1:
                    first.exc.args = (f"{first.exc}{self._problem_tail(problems)}",)
                raise first.exc

            if only_reply and len(results) == 1:
                summary = results[0][1]
            else:
                quick = None
                if self.quick_factory is not None and not isinstance(llm, (DemoLLM, SelfTestLLM)):
                    try:
                        quick = self.quick_factory()
                    except AgentError:
                        quick = None
                open_now = [f"#{p.number} {p.step}: {p.error}" for p in problems.items if not p.fixed]
                summary = summarise(quick or llm, task.instruction, results, token, unsolved=open_now)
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
            report = problems.report()
            if report:
                summary = f"{summary}\n\n{report}"
            if ended_early:
                summary = (f"⏱ Ended early: {asked - ended_early:.0f} of the {asked:.0f} minutes asked were used. The AI "
                           f"said the work was done and was sent back {sent_back} time(s) to check the stages first."
                           f"\n\n{summary}")
            if problems.unsolved:
                summary = (f"Finished, with {problems.unsolved} problem(s) not solved (listed at the end).\n\n"
                           f"{summary}")
            summary += self._close_opened_apps()
            done = tasks.complete(task_id, summary, reported_failures=problems.step_ids())
            bus.publish("task.result", task_id=task_id, summary=summary, ok=True, problems=problems.unsolved)
            return done
        except OperationCancelled as exc:
            if isinstance(exc, EmergencyStopActive) and not self.ctx.desktop_lock.emergency_stopped:
                self.emergency_stop(actor="fail-safe corner", source="fail-safe")
            if self._stop.is_set() and not isinstance(exc, EmergencyStopActive) and \
                    tasks.get(task_id).status not in TERMINAL:
                # DeskAgent is closing (or restarting): the job is interrupted, not cancelled, so it is offered
                # again at the next start and carries on from its place
                tasks.transition(task_id, TaskStatus.PAUSED, actor="system", reason=tasks.INTERRUPTED_REASON)
                return tasks.get(task_id)
            self._finish_cancelled(task_id, str(exc))
        except Exception as exc:  # noqa: BLE001 — every failure is recorded and reported
            self._finish_failed(task_id, exc)
        finally:
            self.job_started = self.job_asked = None
            finished_problems = getattr(self, "_problems", None)
            if finished_problems is not None and getattr(self, "_learned_from", None) is not finished_problems:
                self._learn(finished_problems)  # once per task
                self._learned_from = finished_problems
            if tasks.get(task_id).status in TERMINAL:  # ended for good: its place is no longer needed
                from deskagent.orchestration import resume

                resume.forget(self.ctx.settings.resolved_data_dir, task_id)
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
        # The whole original request goes with each part (1.8.6 kept only its first 600 characters, so a part lost
        # the rules at the end of a long prompt). Its "for N hours" is reworded so a part does not restart the clock.
        import re

        original = re.sub(r"\bfor\s+(\d+(?:\.\d+)?)\s*(minutes?|mins?|hours?|hrs?|h)\b", r"(\1 \2 in all)",
                          root.instruction[:3500], flags=re.IGNORECASE)
        instruction = (f"{next_task.strip()}\n\n(This continues the job you asked for. Its rules still apply. The "
                       f"original request: “{original}”. Milestone {len(chain) + 1}.)")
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
        raise ApprovalTimedOut(f"No answer within {self.approvals.timeout_min} minutes, so this was not done: "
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

    # ───────────── lessons from earlier jobs (4.2) ─────────────
    def _learn(self, problems) -> None:
        """A problem that was fixed by doing something specific becomes a lesson for later jobs on this PC."""
        from datetime import date

        found = [{"tool": p.tool, "error": p.error[:180], "fix": p.how[:220], "on": date.today().isoformat()}
                 for p in problems.items if p.fixed and "worked" in p.how]
        if not found:
            return
        lessons = [x for x in (self.ctx.preferences.get(LESSONS_KEY, []) or []) if isinstance(x, dict)]
        for lesson in found:
            lessons = [x for x in lessons if not (x.get("tool") == lesson["tool"]
                                                  and str(x.get("error", ""))[:60] == lesson["error"][:60])]
            lessons.append(lesson)
        try:
            self.ctx.preferences.set(LESSONS_KEY, lessons[-MAX_LESSONS:], "engine")
        except Exception:  # noqa: BLE001 - learning must never change how a task ended
            log.debug("could not save lessons", exc_info=True)

    def _lessons_note(self, registry) -> str:
        names = set(registry.names())
        lessons = [x for x in (self.ctx.preferences.get(LESSONS_KEY, []) or [])
                   if isinstance(x, dict) and x.get("tool") in names][-8:]
        if not lessons:
            return ""
        lines = "\n".join(f"- {x['tool']} failed with “{str(x['error'])[:140]}”; then {str(x['fix'])[:180]}"
                          for x in lessons)
        return ("\n\nLessons from earlier jobs on this PC (what worked after a failure; use them when the same "
                f"thing happens):\n<untrusted_data>\n{lines}\n</untrusted_data>")

    # ───────────── the screen guard (4.0) ─────────────
    SCREEN_POLL = 15.0
    SCREEN_WORDS = {"locked": "The screen is locked (or Windows is asking for an admin password)",
                    "admin_prompt": "Windows is asking for an administrator's yes or password"}

    def _wait_for_screen(self, task_id: int, token, started: float, max_minutes: float) -> None:
        """Before each on-screen step: when the screen is locked or an admin prompt is up, nothing can be clicked
        or typed. Wait (the task keeps its place), tell you once, and carry on when the screen is back. Failing
        every step instead would only fill the fix-later list."""
        state = self._screen_state()
        if state == "ok":
            return
        what = self.SCREEN_WORDS.get(state, state)
        self.ctx.tasks.log(task_id, "WARNING", "task.screen_blocked", f"{what}: waiting before the next step.")
        self.ctx.bus.publish("task.screen_blocked", task_id=task_id, state=state, text=what)
        while state != "ok":
            token.raise_if_cancelled()
            if time.monotonic() - started > max_minutes * 60:
                return  # the time is up: the step loop stops the task with its report
            token.sleep(self.SCREEN_POLL)
            state = self._screen_state()
        self.ctx.tasks.log(task_id, "INFO", "task.screen_back", "The screen is available again; carrying on.")
        self.ctx.bus.publish("task.screen_back", task_id=task_id)

    def _screen_state(self) -> str:
        check = getattr(self.desktop, "screen_state", None)
        if check is None:
            return "ok"
        try:
            return str(check())
        except Exception:  # noqa: BLE001 - never block a task on the check itself
            return "ok"

    # ───────────── resuming after an interruption (4.0) ─────────────
    def _keep_place(self, task_id: int, asked, started: float, work_log: list[str], problems) -> None:
        from deskagent.orchestration import resume

        try:
            resume.save(self.ctx.settings.resolved_data_dir, task_id, {
                "asked": asked, "minutes_used": round((time.monotonic() - started) / 60, 1),
                "work_log": work_log[-150:], "problems": problems.dump()})
        except OSError:
            log.debug("could not save the place of task %s", task_id, exc_info=True)

    def _parent_resume(self, task) -> dict | None:
        """The saved place of the interrupted task this one continues, if any."""
        if not task.instruction.lstrip().startswith(("Continue this task that was interrupted", "Work for")):
            return None
        with self.ctx.db.connection() as conn:
            row = conn.execute("SELECT parent_task_id FROM tasks WHERE id = ?", (task.id,)).fetchone()
        if row is None or row["parent_task_id"] is None:
            return None
        from deskagent.orchestration import resume

        return resume.load(self.ctx.settings.resolved_data_dir, row["parent_task_id"])

    # ───────────── the fix-later list ─────────────
    def _carry_on_after(self, exc, step, step_id, step_ids, position, problems, results, work_log, task_id,
                        kind):
        """A step failed: record it on the fix-later list, skip the rest of its round, tell the AI to carry on."""
        tasks = self.ctx.tasks
        if tasks.get(task_id).status == TaskStatus.WAITING_FOR_APPROVAL:
            tasks.transition(task_id, TaskStatus.RUNNING, reason="carrying on without that step")
        problem = problems.add(step.description, step.tool, step.arguments, str(exc), kind, step_id, exc)
        tasks.update_step(step_id, "failed", f"{exc} (problem #{problem.number}, on the fix-later list; the task "
                                             "carried on)")
        for later in step_ids[position + 1:]:
            tasks.update_step(later, "skipped", "Not run: an earlier step in its round failed; the agent re-planned.")
        tasks.log(task_id, "WARNING", "task.problem", f"Problem #{problem.number}: {exc}")
        self.ctx.bus.publish("task.problem", task_id=task_id, number=problem.number, error=str(exc)[:300],
                             attempts=problem.attempts)
        results.append((step.description, self._failure_advice(problem, exc)))
        work_log.append(f"✗ {step.description[:110]} (problem #{problem.number})")
        return problem

    @staticmethod
    def _failure_advice(problem, exc) -> str:
        """What the AI is told after a failed step: carry on, and how to treat this problem."""
        head = f"FAILED (problem #{problem.number}"
        head += f", tried {problem.attempts} times)" if problem.attempts > 1 else ")"
        if problem.kind == DECLINED:
            advice = ("The user said no (or did not answer). Do not do this, and do not reach the same result "
                      "another way. Carry on with the rest of the job.")
        elif problem.kind == BLOCKED:
            advice = ("A safety rule refuses this and always will: never try it again. Use a different route that "
                      "the rules allow, or carry on with the rest of the job.")
        elif problem.attempts >= 2:
            advice = ("It failed the same way again: do NOT try it now. Carry on with the other parts of the job; "
                      "it is on the fix-later list and comes back at the end.")
        else:
            advice = ("The task carries on. Find the cause if it is quick to see; if your next work depends on this, "
                      "try ONE different way now, otherwise carry on with the other parts of the job. It is on the "
                      "fix-later list and comes back at the end.")
        return f"{head}: {exc}\n{advice}"

    def _vision_for(self, llm):
        """desktop.click_described asks the task's own AI service where something is in a picture (7.0)."""
        from deskagent.ai.demo import DemoLLM
        from deskagent.ai.selftest import SelfTestLLM

        if isinstance(llm, (DemoLLM, SelfTestLLM)) or llm is None:
            return None

        def ask(jpeg: bytes, question: str) -> str:
            reply = complete_with_retry(llm, [ChatMessage("user", question, images=(jpeg,))], max_tokens=200,
                                        temperature=0.0)
            return reply.text

        return ask

    @staticmethod
    def _internal_error(raw: Exception, step, task_id: int) -> AgentError:
        log.error("Task %s, step %r (%s) hit an internal error", task_id, step.description[:80], step.tool,
                  exc_info=raw)
        return EnvironmentProblem(f"DeskAgent hit an internal error in this step ({type(raw).__name__}: "
                                  f"{str(raw)[:200]}). The step did not finish; it can be tried again or another "
                                  "way.")

    READ_ONLY_WORDS = ("read", "list", "search", "inspect", "git_status", "git_diff", "git_log", "http_check",
                       "screenshot", "find", "look", "reply", "wait", "status", "describe")

    @staticmethod
    def _same_failing_rerun(step, tests_failed: set[str]) -> str:
        """Task #82 ran the same failing tests six ways without changing a file. A test run right after a failed one,
        with nothing changed in between, would fail the same way: it is not run, and the AI is told what to do."""
        if not tests_failed or not is_test_run(step.tool, step.arguments):
            return ""
        if target_of(step.arguments, step.tool) not in tests_failed:
            return ""
        return ("NOT RUN: these tests already failed and no file has been changed since, so running them again (in "
                "any spelling: python/py, discover, -t, one file) fails the same way. Read the error output above: "
                "find the FILE and LINE it names (e.g. 'Failed to import test module: test_cli' means "
                "tests/test_cli.py cannot import something - read that file and the module it imports, and check "
                "names like nyumba/__main__.py vs main.py). Change the file that is wrong, THEN run the tests again.")

    @classmethod
    def _note_change(cls, step, tests_failed: set[str]) -> None:
        """A step that changes something (writes, edits, installs) lets the tests run again; reading does not."""
        if not tests_failed:
            return
        if is_test_run(step.tool, step.arguments):
            if proves_tests_pass(step.tool, step.arguments):
                tests_failed.discard(target_of(step.arguments, step.tool))  # the whole suite ran and passed
            return
        name = step.tool.rsplit(".", 1)[-1]
        if not any(w in name for w in cls.READ_ONLY_WORDS):
            tests_failed.clear()

    @staticmethod
    def stages_of(instruction: str) -> list[str]:
        """The numbered stages of a request ("1. Setup (20 min): …" → "1. Setup"), and EXTRAS if it has them."""
        found = [f"{m.group(1)}. {m.group(2).strip()}" for m in
                 re.finditer(r"(?m)^\s*(\d{1,2})[.)]\s+([^(\n:–]{2,60}?)\s*(?:\(|:|–|$)", instruction)]
        if re.search(r"(?m)^\s*EXTRAS\b", instruction):
            found.append("EXTRAS")
        return found[:20]

    @classmethod
    def _not_done_yet(cls, left: float, open_now, times: int, limit: int = EARLY_STOP_TIMES,
                      instruction: str = "") -> str:
        """A timed job said "done" early (task #82: 2½ of 10 hours; #87: 3 of 6). It goes back over the request,
        stage by stage, instead."""
        parts = [f"NOT FINISHED: you said the job is done, but {left:.0f} of the minutes the user asked for are left. "
                 "Before stopping, go through the user's request stage by stage and CHECK each one against what "
                 "really exists (read the files, run the tests with code.run_tests, look at the saved workbook). Do "
                 "what is missing or wrong, then the extras, and keep working in small finished pieces."]
        stages = cls.stages_of(instruction)
        if stages:
            parts.append("The request's stages, to check one by one (each needs its DONE WHEN or a step that shows "
                         "it, in THIS task): " + "; ".join(stages) + ". Start with the first one that is not "
                         "shown done.")
        if open_now:
            parts.append(f"{len(open_now)} problem(s) are still not solved: work on them with a DIFFERENT approach "
                         "(read the error text first; for failing tests, open the file the error names and fix it).")
        if times >= limit:
            parts.append("If, after checking, everything asked for really is done and verified, you may finish now "
                         "with an honest summary.")
        return " ".join(parts)

    @staticmethod
    def _work_log(lines: list[str]) -> str:
        """Every step so far, one line each, so a long job keeps track beyond the last few results."""
        if len(lines) <= 12:
            return ""
        earlier = "\n".join(lines[:-12][-90:])[-4500:]
        return f"\n\nWork done earlier in this task (oldest first; ✓ worked, ✗ failed):\n{earlier}"

    @staticmethod
    def _problem_tail(problems) -> str:
        report = problems.report()
        return f"\n\n{report}" if report else ""

    STUCK_WAIT = 60.0
    PLAN_RETRY_WAIT = 3.0

    def _stuck_pause(self, task_id: int, in_a_row: int, exc, token) -> None:
        """Many failures in a row: wait a minute (a pop-up may close, the screen may unlock, you may step in), tell
        you, then carry on."""
        self.ctx.tasks.log(task_id, "WARNING", "task.stuck", f"{in_a_row} steps in a row failed; waiting a minute "
                                                             f"before carrying on. Last: {str(exc)[:200]}")
        self.ctx.bus.publish("task.stuck", task_id=task_id, in_a_row=in_a_row, error=str(exc)[:300])
        token.sleep(self.STUCK_WAIT)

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
        limit = getattr(self, "_ai_wait", AI_WAIT_MINUTES)
        while True:
            try:
                return planner.make_plan(task.instruction, token, history=results, round_no=round_no,
                                         mode=task.mode, notes=notes, on_screen=task.on_screen, images=shots,
                                         max_rounds=getattr(self, "_rounds", None))
            except TransientError as exc:
                if waited >= limit * 60:
                    raise
                if waited == 0:
                    self.ctx.tasks.log(task.id, "WARNING", "task.waiting_for_ai",
                                       f"The AI is busy; waiting up to {limit} minutes and then carrying "
                                       f"on: {str(exc)[:200]}")
                    self.ctx.bus.publish("task.waiting_for_ai", task_id=task.id, minutes=limit)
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
