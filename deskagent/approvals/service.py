"""Approval requests.

When a step would delete, overwrite an original, send, pay, submit a form or change security
settings, the task waits here (status "waiting for approval") until you answer on the Approvals
page or in Telegram. No answer within the time limit counts as "no".

* Financial and security actions approved from Telegram also need your approval PIN.
* Approvals are per step: a yes covers that one action, not the rest of the task.
* Requests left from a previous run (DeskAgent closed) expire at start-up.
"""

from __future__ import annotations

import hmac
import json
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from deskagent.core.cancellation import CancellationToken
from deskagent.core.errors import OperationCancelled, PermissionDenied

DEFAULT_TIMEOUT_MIN = 10
PIN_REQUIRED = frozenset({"financial", "security"})
ACTION_WORDS = {"write": "change something", "destructive": "delete or overwrite something",
                "external": "send or submit something", "financial": "pay or buy something",
                "security": "change a security setting"}


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def _parse(text: str | None) -> datetime | None:
    return datetime.fromisoformat(text.replace("Z", "+00:00")) if text else None


def _replace(approval, **changes):
    from dataclasses import replace

    return replace(approval, **changes)


@dataclass(frozen=True)
class Approval:
    id: int
    task_id: int
    step_id: int | None
    action_type: str
    summary: str
    details: dict
    status: str
    requested_at: str
    expires_at: str | None
    decided_at: str | None
    decided_by: str | None
    channel: str | None

    @property
    def needs_pin_on_telegram(self) -> bool:
        return self.action_type in PIN_REQUIRED

    def describe(self) -> str:
        return f"#{self.id} (task #{self.task_id}) wants to {ACTION_WORDS.get(self.action_type, 'act')}: {self.summary}"


class ApprovalService:
    def __init__(self, ctx, *, timeout_min: int = DEFAULT_TIMEOUT_MIN, clock=None) -> None:
        self.ctx = ctx
        self.timeout_min = timeout_min
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._events: dict[int, threading.Event] = {}
        # Answers given through this process (the app or the bot). wait() trusts ONLY these, so a script
        # that writes "approved" into the database cannot approve anything.
        self._answers: dict[int, str] = {}
        self._lock = threading.Lock()
        self._decision_lock = threading.Lock()  # a decision's database write and in-memory answer, as one step

    # ── reading ──
    @staticmethod
    def _from_row(r) -> Approval:
        return Approval(r["id"], r["task_id"], r["step_id"], r["action_type"], r["summary"],
                        json.loads(r["details_json"] or "{}"), r["status"], r["requested_at"], r["expires_at"],
                        r["decided_at"], r["decided_by"], r["decision_channel"])

    def get(self, approval_id: int) -> Approval:
        with self.ctx.db.connection() as conn:
            row = conn.execute("SELECT * FROM approval_requests WHERE id = ?", (approval_id,)).fetchone()
        if row is None:
            raise PermissionDenied(f"There is no approval #{approval_id}.")
        return self._from_row(row)

    def pending(self) -> list[Approval]:
        self.expire_overdue()
        with self.ctx.db.connection() as conn:
            rows = conn.execute("SELECT * FROM approval_requests WHERE status = 'pending' ORDER BY id").fetchall()
        return [self._from_row(r) for r in rows]

    def history(self, limit: int = 50) -> list[Approval]:
        with self.ctx.db.connection() as conn:
            rows = conn.execute("SELECT * FROM approval_requests ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [self._from_row(r) for r in rows]

    # ── asking ──
    def request(self, task_id: int, action_type: str, summary: str, *, step_id: int | None = None,
                details: dict | None = None) -> Approval:
        if action_type not in ACTION_WORDS:
            action_type = "external"
        now = self.clock()
        with self.ctx.db.connection() as conn:
            cur = conn.execute(
                "INSERT INTO approval_requests (task_id, step_id, action_type, summary, details_json, expires_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (task_id, step_id, action_type, self.ctx.redactor.redact(summary)[:500],
                 self.ctx.redactor.redact(json.dumps(details or {}, default=str))[:4000],
                 _iso(now + timedelta(minutes=self.timeout_min))))
        approval = self.get(int(cur.lastrowid))
        with self._lock:
            self._events[approval.id] = threading.Event()
        self.ctx.audit.record("approval.requested", actor="engine", source="engine", target=f"task:{task_id}",
                              details={"approval": approval.id, "type": action_type, "summary": approval.summary})
        self.ctx.bus.publish("approval.requested", approval_id=approval.id, task_id=task_id,
                             action_type=action_type, summary=approval.summary)
        return approval

    def wait(self, approval_id: int, token: CancellationToken | None = None, *, poll: float = 0.5) -> Approval:
        """Blocks until the request is decided, expires or the task is cancelled."""
        with self._lock:
            event = self._events.setdefault(approval_id, threading.Event())
        while True:
            # Our own answer and the database row are read together, while no decision can be half-written.
            with self._decision_lock:
                with self._lock:
                    answer = self._answers.get(approval_id)
                approval = self.get(approval_id)
            if answer is not None:
                if approval.status != answer:  # the database was changed behind DeskAgent's back
                    self.ctx.audit.record("approval.tampered", actor="unknown", source="engine",
                                          target=str(approval_id), outcome="denied",
                                          details={"database_said": approval.status, "real_answer": answer})
                return approval if approval.status == answer else _replace(approval, status=answer)
            if approval.status != "pending":
                # changed in the database, but not by this process: not trusted
                self.ctx.audit.record("approval.tampered", actor="unknown", source="engine",
                                      target=str(approval_id), outcome="denied",
                                      details={"database_said": approval.status})
                return _replace(approval, status="rejected")
            if token is not None and token.cancelled:
                self._close(approval_id, "cancelled", "engine", None)
                raise OperationCancelled("The task was cancelled while waiting for approval.")
            if self.clock() >= _parse(approval.expires_at):
                self._close(approval_id, "expired", "timeout", None)
                return self.get(approval_id)
            event.wait(poll)

    def ask(self, task_id: int, action_type: str, summary: str, *, token: CancellationToken | None = None,
            step_id: int | None = None, details: dict | None = None) -> Approval:
        return self.wait(self.request(task_id, action_type, summary, step_id=step_id, details=details).id, token)

    # ── answering ──
    def decide(self, approval_id: int, approve: bool, *, actor: str, channel: str, pin: str | None = None) -> Approval:
        approval = self.get(approval_id)
        if approval.status != "pending":
            raise PermissionDenied(f"Approval #{approval_id} was already {approval.status}.")
        if self.clock() >= _parse(approval.expires_at):
            self._close(approval_id, "expired", "timeout", None)
            raise PermissionDenied(f"Approval #{approval_id} expired before the answer arrived.")
        if approve and channel == "telegram" and approval.needs_pin_on_telegram:
            from deskagent.security.secrets import KnownSecret

            saved = self.ctx.secrets.get(KnownSecret.APPROVAL_PIN) if self.ctx.secrets is not None else None
            if not saved:
                raise PermissionDenied("This needs your approval PIN, and none is set. Approve it on the computer, "
                                       "or set a PIN in Settings → Security.")
            if not pin or not hmac.compare_digest(pin.strip().encode(), str(saved).encode()):
                self.ctx.audit.record("approval.pin_failed", actor=actor, source=channel, outcome="denied",
                                      target=str(approval_id))
                raise PermissionDenied("Wrong PIN.")
        self._close(approval_id, "approved" if approve else "rejected", actor, channel)
        return self.get(approval_id)

    def _close(self, approval_id: int, status: str, actor: str, channel: str | None) -> None:
        # The database row and this process's own record of the answer change together, under one lock,
        # so wait() can never see one without the other (that gap made real answers look like tampering).
        with self._decision_lock:
            with self.ctx.db.connection() as conn:
                changed = conn.execute(
                    "UPDATE approval_requests SET status = ?, decided_at = ?, decided_by = ?, decision_channel = ? "
                    "WHERE id = ? AND status = 'pending'",
                    (status, _iso(self.clock()), actor, channel, approval_id)).rowcount
            if not changed:
                return
            with self._lock:
                self._answers[approval_id] = status
        self.ctx.audit.record(f"approval.{status}", actor=actor, source=channel or "engine",
                              target=str(approval_id), outcome="success" if status == "approved" else "denied")
        self.ctx.bus.publish("approval.decided", approval_id=approval_id, status=status, by=actor, channel=channel)
        with self._lock:
            event = self._events.pop(approval_id, None)
        if event is not None:
            event.set()

    def expire_overdue(self) -> int:
        now = _iso(self.clock())
        with self.ctx.db.connection() as conn:
            ids = [r["id"] for r in conn.execute(
                "SELECT id FROM approval_requests WHERE status = 'pending' AND expires_at <= ?", (now,)).fetchall()]
        for approval_id in ids:
            self._close(approval_id, "expired", "timeout", None)
        return len(ids)

    def expire_all_pending(self, reason: str = "DeskAgent restarted") -> int:
        """At start-up: nobody is waiting for requests from a previous run."""
        with self.ctx.db.connection() as conn:
            ids = [r["id"] for r in conn.execute("SELECT id FROM approval_requests WHERE status = 'pending'")]
        for approval_id in ids:
            self._close(approval_id, "expired", "startup", None)
        return len(ids)
