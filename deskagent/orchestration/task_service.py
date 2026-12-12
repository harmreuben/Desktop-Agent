"""Persistent task lifecycle: create, transition, steps, logs, checkpoints.

Every status change is validated against ``core.task_state``, written in a
single transaction with its log entry, audited, and published on the event bus.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any, Literal

from deskagent.core.clock import utc_now_iso
from deskagent.core.errors import InvalidTransition, VerificationFailed, classify
from deskagent.core.events import EventBus
from deskagent.core.task_state import ACTIVE, TERMINAL, TaskStatus, ensure_transition
from deskagent.database.connection import Database
from deskagent.security.audit import AuditLog
from deskagent.security.redaction import Redactor, default_redactor

Source = Literal["desktop", "telegram", "api", "scheduler", "cli"]
RiskLevel = Literal["read", "write", "destructive", "external", "financial", "security"]
StepStatus = Literal[
    "pending", "running", "succeeded", "failed", "skipped", "cancelled", "waiting_for_approval"
]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]

_DONE_STEP_STATES = {"succeeded", "skipped"}
TASK_MODES = ("auto", "plan", "review")


@dataclass(frozen=True)
class TaskRecord:
    id: int
    uuid: str
    title: str
    instruction: str
    status: TaskStatus
    priority: int
    source: str
    result_summary: str | None
    error_class: str | None
    error_message: str | None
    retry_count: int
    created_at: str
    updated_at: str
    started_at: str | None
    finished_at: str | None
    mode: str = "auto"
    on_screen: bool = False

    @classmethod
    def from_row(cls, row: Any) -> TaskRecord:
        return cls(
            id=row["id"],
            uuid=row["uuid"],
            title=row["title"],
            instruction=row["instruction"],
            status=TaskStatus(row["status"]),
            priority=row["priority"],
            source=row["source"],
            result_summary=row["result_summary"],
            error_class=row["error_class"],
            error_message=row["error_message"],
            retry_count=row["retry_count"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            started_at=row["started_at"],
            finished_at=row["finished_at"],
            mode=row["mode"] if "mode" in row.keys() else "auto",
            on_screen=bool(row["on_screen"]) if "on_screen" in row.keys() else False,
        )


@dataclass(frozen=True)
class StepSpec:
    description: str
    tool_name: str | None = None
    arguments: dict[str, Any] | None = None
    risk_level: RiskLevel = "read"
    verification: str | None = None


class TaskNotFound(LookupError):
    pass


class TaskService:
    def __init__(
        self,
        db: Database,
        audit: AuditLog,
        bus: EventBus | None = None,
        redactor: Redactor = default_redactor,
    ) -> None:
        self._db = db
        self._audit = audit
        self._bus = bus
        self._redactor = redactor

    # ───────────── creation & queries ─────────────
    def create_task(
        self,
        instruction: str,
        source: Source,
        *,
        title: str | None = None,
        priority: int = 5,
        requested_by: str = "user",
        session_id: int | None = None,
        timeout_seconds: int | None = None,
        max_retries: int = 3,
        mode: str = "auto",
        telegram_user_ref: int | None = None,
        on_screen: bool = False,
        parent_task_id: int | None = None,
    ) -> TaskRecord:
        instruction = (instruction or "").strip()
        if not instruction:
            raise ValueError("A task needs an instruction.")
        if not 1 <= priority <= 10:
            raise ValueError("Priority must be between 1 and 10.")
        if mode not in TASK_MODES:
            raise ValueError(f"Mode must be one of: {', '.join(TASK_MODES)}.")
        title = (title or instruction.splitlines()[0])[:120]
        with self._db.transaction() as conn:
            if session_id is None:  # tasks given during a work session belong to it
                active = conn.execute("SELECT id FROM automation_sessions WHERE status IN ('active', 'on_break') "
                                      "ORDER BY id DESC LIMIT 1").fetchone()
                session_id = active["id"] if active else None
            cur = conn.execute(
                "INSERT INTO tasks (uuid, title, instruction, priority, source, session_id, "
                "timeout_seconds, max_retries, mode, telegram_user_ref, on_screen, parent_task_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (str(uuid.uuid4()), title, instruction, priority, source, session_id,
                 timeout_seconds, max_retries, mode, telegram_user_ref, int(bool(on_screen)), parent_task_id),
            )
            task_id = int(cur.lastrowid)
            self._insert_log(conn, task_id, "INFO", "task.created", f"Task created from {source}.")
        self._audit.record("task.create", actor=requested_by, source=source, target=f"task:{task_id}")
        task = self.get(task_id)
        self._publish("task.created", task)
        return task

    def get(self, task_id: int) -> TaskRecord:
        with self._db.connection() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise TaskNotFound(f"Task {task_id} does not exist.")
        return TaskRecord.from_row(row)

    def list_tasks(self, status: TaskStatus | None = None, limit: int = 50) -> list[TaskRecord]:
        sql, params = "SELECT * FROM tasks", []
        if status is not None:
            sql += " WHERE status = ?"
            params.append(TaskStatus(status).value)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, min(limit, 500)))
        with self._db.connection() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [TaskRecord.from_row(row) for row in rows]

    def next_queued(self) -> TaskRecord | None:
        """Highest priority (1 = most urgent), then oldest."""
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM tasks WHERE status = 'queued' ORDER BY priority, id LIMIT 1"
            ).fetchone()
        return None if row is None else TaskRecord.from_row(row)

    # ───────────── status changes ─────────────
    def transition(
        self,
        task_id: int,
        new_status: TaskStatus,
        *,
        reason: str | None = None,
        actor: str = "engine",
        result_summary: str | None = None,
        error: BaseException | None = None,
    ) -> TaskRecord:
        new_status = TaskStatus(new_status)
        now = utc_now_iso()
        with self._db.transaction() as conn:
            row = conn.execute(
                "SELECT status, started_at FROM tasks WHERE id = ?", (task_id,)
            ).fetchone()
            if row is None:
                raise TaskNotFound(f"Task {task_id} does not exist.")
            old_status = TaskStatus(row["status"])
            ensure_transition(old_status, new_status)

            fields = {"status": new_status.value, "updated_at": now}
            if new_status == TaskStatus.RUNNING and row["started_at"] is None:
                fields["started_at"] = now
            if new_status in TERMINAL:
                fields["finished_at"] = now
            if result_summary is not None:
                fields["result_summary"] = self._redactor.redact(result_summary)
            if error is not None:
                fields["error_class"] = classify(error).value
                fields["error_message"] = self._redactor.redact(str(error))[:2000]
            assignments = ", ".join(f"{key} = ?" for key in fields)
            conn.execute(
                f"UPDATE tasks SET {assignments} WHERE id = ?", (*fields.values(), task_id)
            )
            message = f"{old_status} -> {new_status}" + (f": {reason}" if reason else "")
            level: LogLevel = "ERROR" if new_status == TaskStatus.FAILED else "INFO"
            self._insert_log(conn, task_id, level, "task.status", message,
                             {"from": old_status.value, "to": new_status.value})
        self._audit.record(
            "task.status", actor=actor, target=f"task:{task_id}",
            outcome="failure" if new_status == TaskStatus.FAILED else "success",
            details={"from": old_status.value, "to": new_status.value, "reason": reason},
        )
        task = self.get(task_id)
        self._publish("task.status", task, previous=old_status.value)
        return task

    def chain(self, task_id: int) -> list[int]:
        """The task and the tasks it continues, oldest first (follow-up milestones)."""
        ids, current = [], task_id
        with self._db.connection() as conn:
            while current is not None and len(ids) < 100:
                ids.append(current)
                row = conn.execute("SELECT parent_task_id FROM tasks WHERE id = ?", (current,)).fetchone()
                current = row["parent_task_id"] if row else None
        return list(reversed(ids))

    def complete(self, task_id: int, result_summary: str, actor: str = "engine",
                 reported_failures: set[int] | None = None) -> TaskRecord:
        """Mark completed ONLY if the task has steps and every one was verified, or failed and is listed in the
        report (3.0: a task carries on past a failed step and reports it as not solved; ``reported_failures`` are
        those steps' ids, and only a step that really failed can be excused this way)."""
        steps = self.steps(task_id)
        if not steps:
            raise VerificationFailed("A task with no recorded steps cannot be verified as complete.")
        excused = reported_failures or set()
        unfinished = [s["step_index"] for s in steps if s["status"] not in _DONE_STEP_STATES
                      and not (s["status"] == "failed" and s["id"] in excused)]
        if unfinished:
            raise VerificationFailed(
                f"Cannot complete task {task_id}: steps {unfinished} are not verified as done."
            )
        return self.transition(task_id, TaskStatus.COMPLETED, actor=actor,
                               result_summary=result_summary, reason="all steps verified")

    def fail(self, task_id: int, error: BaseException, actor: str = "engine") -> TaskRecord:
        return self.transition(task_id, TaskStatus.FAILED, actor=actor, error=error,
                               reason=classify(error).value)

    def record_retry(self, task_id: int) -> int:
        """Increments the retry counter; raises if the limit is reached."""
        with self._db.transaction() as conn:
            row = conn.execute(
                "SELECT retry_count, max_retries FROM tasks WHERE id = ?", (task_id,)
            ).fetchone()
            if row is None:
                raise TaskNotFound(f"Task {task_id} does not exist.")
            if row["retry_count"] >= row["max_retries"]:
                raise InvalidTransition(f"Task {task_id} has used all {row['max_retries']} retries.")
            conn.execute(
                "UPDATE tasks SET retry_count = retry_count + 1, updated_at = ? WHERE id = ?",
                (utc_now_iso(), task_id),
            )
            self._insert_log(conn, task_id, "WARNING", "task.retry",
                             f"Retry {row['retry_count'] + 1} of {row['max_retries']}.")
            return int(row["retry_count"]) + 1

    def recover_interrupted_tasks(self) -> list[int]:
        """Call at start-up. Tasks that were mid-work are paused, never assumed done."""
        placeholders = ",".join("?" for _ in ACTIVE)
        with self._db.connection() as conn:
            rows = conn.execute(
                f"SELECT id FROM tasks WHERE status IN ({placeholders})",
                [s.value for s in ACTIVE],
            ).fetchall()
        recovered = []
        for row in rows:
            self.transition(
                row["id"], TaskStatus.PAUSED, actor="system",
                reason=self.INTERRUPTED_REASON,
            )
            recovered.append(row["id"])
        return recovered

    INTERRUPTED_REASON = "interrupted by shutdown; verify last checkpoint before resuming"

    def interrupted(self) -> list[TaskRecord]:
        """Tasks paused because DeskAgent stopped while they were working, waiting for you to choose."""
        with self._db.connection() as conn:
            rows = conn.execute(
                "SELECT t.id FROM tasks t WHERE t.status = 'paused' AND EXISTS (SELECT 1 FROM task_logs l "
                "WHERE l.task_id = t.id AND l.event = 'task.status' AND l.message LIKE ?) ORDER BY t.id",
                (f"%{self.INTERRUPTED_REASON[:30]}%",)).fetchall()
        return [self.get(row["id"]) for row in rows]

    def recovery_summary(self, task_id: int) -> str:
        """What was finished and what was left, for deciding whether to go on."""
        task = self.get(task_id)
        steps = self.steps(task_id)
        done = [s["description"] for s in steps if s["status"] == "succeeded"]
        left = [f"{s['description']} ({s['status']})" for s in steps if s["status"] not in ("succeeded", "skipped")]
        text = f"Task #{task.id} “{task.instruction[:200]}” stopped when DeskAgent closed."
        text += "\nFinished: " + ("; ".join(done[-8:]) if done else "nothing yet")
        text += "\nNot finished: " + ("; ".join(left[:8]) if left else "nothing recorded")
        return text

    def continue_interrupted(self, task_id: int, actor: str = "user", resume: dict | None = None) -> TaskRecord:
        """Start a new task that picks up where the interrupted one stopped (nothing is repeated blindly: the AI
        is told what was already done and must check before redoing anything). With ``resume`` (4.0: saved while
        the task worked) it gets only the time that was left, the whole work log and the fix-later list."""
        from deskagent.orchestration.resume import continuation

        old = self.get(task_id)
        steps = self.steps(task_id)
        done = [s["description"] for s in steps if s["status"] == "succeeded"]
        instruction = continuation(old.instruction, resume, done)
        with self._db.connection() as conn:
            row = conn.execute("SELECT telegram_user_ref FROM tasks WHERE id = ?", (task_id,)).fetchone()
        new = self.create_task(instruction[:12000], old.source, title=f"Continue #{old.id}: {old.title}"[:200],
                               mode=old.mode, telegram_user_ref=row["telegram_user_ref"] if row else None,
                               on_screen=old.on_screen, parent_task_id=old.id)
        self.transition(task_id, TaskStatus.CANCELLED, actor=actor, reason=f"continued as task #{new.id}")
        return new

    def discard_interrupted(self, task_id: int, actor: str = "user") -> None:
        self.transition(task_id, TaskStatus.CANCELLED, actor=actor, reason="you chose not to continue it")

    # ───────────── steps ─────────────
    def add_steps(self, task_id: int, steps: list[StepSpec]) -> list[int]:
        if not steps:
            raise ValueError("At least one step is required.")
        ids: list[int] = []
        with self._db.transaction() as conn:
            if conn.execute("SELECT 1 FROM tasks WHERE id = ?", (task_id,)).fetchone() is None:
                raise TaskNotFound(f"Task {task_id} does not exist.")
            start = conn.execute(
                "SELECT COALESCE(MAX(step_index) + 1, 0) AS n FROM task_steps WHERE task_id = ?",
                (task_id,),
            ).fetchone()["n"]
            for offset, step in enumerate(steps):
                args = None
                if step.arguments is not None:
                    args = self._redactor.redact(json.dumps(step.arguments, default=str))
                cur = conn.execute(
                    "INSERT INTO task_steps (task_id, step_index, description, tool_name, "
                    "arguments_json, risk_level, verification) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (task_id, start + offset, step.description, step.tool_name, args,
                     step.risk_level, step.verification),
                )
                ids.append(int(cur.lastrowid))
            self._insert_log(conn, task_id, "INFO", "task.plan", f"{len(steps)} step(s) added.")
        return ids

    def update_step(self, step_id: int, status: StepStatus, observation: str | None = None) -> None:
        now = utc_now_iso()
        with self._db.transaction() as conn:
            row = conn.execute("SELECT task_id, started_at FROM task_steps WHERE id = ?",
                               (step_id,)).fetchone()
            if row is None:
                raise LookupError(f"Step {step_id} does not exist.")
            started = row["started_at"] or (now if status == "running" else None)
            finished = now if status in {"succeeded", "failed", "skipped", "cancelled"} else None
            attempt_inc = 1 if status == "running" else 0
            conn.execute(
                "UPDATE task_steps SET status = ?, observation = COALESCE(?, observation), "
                "started_at = ?, finished_at = ?, attempt = attempt + ? WHERE id = ?",
                (status, self._redactor.redact(observation) if observation else None,
                 started, finished, attempt_inc, step_id),
            )
            self._insert_log(conn, row["task_id"], "ERROR" if status == "failed" else "INFO",
                             "step.status", f"step {step_id} -> {status}", step_id=step_id)

    def steps(self, task_id: int) -> list[dict[str, Any]]:
        with self._db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM task_steps WHERE task_id = ? ORDER BY step_index", (task_id,)
            ).fetchall()
        return [dict(row) for row in rows]

    # ───────────── logs & checkpoints ─────────────
    def log(self, task_id: int, level: LogLevel, event: str, message: str,
            data: dict[str, Any] | None = None) -> None:
        with self._db.connection() as conn:
            self._insert_log(conn, task_id, level, event, message, data)

    def logs(self, task_id: int, limit: int = 200) -> list[dict[str, Any]]:
        with self._db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM task_logs WHERE task_id = ? ORDER BY id LIMIT ?", (task_id, limit)
            ).fetchall()
        return [dict(row) for row in rows]

    def add_checkpoint(
        self,
        task_id: int,
        completed_steps: list[int],
        pending_steps: list[int],
        context: dict[str, Any] | None = None,
        *,
        verified: bool,
        git_commit: str | None = None,
    ) -> int:
        with self._db.transaction() as conn:
            seq = conn.execute(
                "SELECT COALESCE(MAX(sequence), 0) + 1 AS n FROM task_checkpoints WHERE task_id = ?",
                (task_id,),
            ).fetchone()["n"]
            conn.execute(
                "INSERT INTO task_checkpoints (task_id, sequence, completed_steps_json, "
                "pending_steps_json, context_json, git_commit, is_verified) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (task_id, seq, json.dumps(completed_steps), json.dumps(pending_steps),
                 self._redactor.redact(json.dumps(context or {}, default=str)),
                 git_commit, 1 if verified else 0),
            )
            self._insert_log(conn, task_id, "INFO", "task.checkpoint",
                             f"Checkpoint {seq} saved ({'verified' if verified else 'unverified'}).")
        return int(seq)

    def latest_verified_checkpoint(self, task_id: int) -> dict[str, Any] | None:
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM task_checkpoints WHERE task_id = ? AND is_verified = 1 "
                "ORDER BY sequence DESC LIMIT 1", (task_id,),
            ).fetchone()
        if row is None:
            return None
        data = dict(row)
        data["completed_steps"] = json.loads(data.pop("completed_steps_json"))
        data["pending_steps"] = json.loads(data.pop("pending_steps_json"))
        data["context"] = json.loads(data.pop("context_json"))
        return data

    # ───────────── files ─────────────
    def record_file(self, task_id: int, path: Any, role: str, original_path: str | None = None) -> int:
        """Remember a file a task produced (so it can be listed, opened or sent back later)."""
        import hashlib
        import mimetypes
        from pathlib import Path

        path = Path(path)
        digest = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
        size = path.stat().st_size if path.is_file() else None
        with self._db.connection() as conn:
            cur = conn.execute(
                "INSERT INTO file_records (task_id, path, original_path, role, sha256, size_bytes, mime_type) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (task_id, str(path), original_path, role, digest, size, mimetypes.guess_type(path.name)[0]),
            )
        return int(cur.lastrowid)

    def files(self, task_id: int, role: str | None = None) -> list[dict[str, Any]]:
        sql, params = "SELECT * FROM file_records WHERE task_id = ?", [task_id]
        if role:
            sql += " AND role = ?"
            params.append(role)
        with self._db.connection() as conn:
            rows = conn.execute(sql + " ORDER BY id", params).fetchall()
        return [dict(r) for r in rows]

    # ───────────── internals ─────────────
    def _insert_log(self, conn: Any, task_id: int, level: LogLevel, event: str, message: str,
                    data: dict[str, Any] | None = None, step_id: int | None = None) -> None:
        conn.execute(
            "INSERT INTO task_logs (task_id, step_id, level, event, message, data_json) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (task_id, step_id, level, event, self._redactor.redact(message),
             self._redactor.redact(json.dumps(data, default=str)) if data else None),
        )

    def _publish(self, topic: str, task: TaskRecord, **extra: Any) -> None:
        if self._bus is not None:
            self._bus.publish(topic, task_id=task.id, status=task.status.value,
                              title=task.title, **extra)
