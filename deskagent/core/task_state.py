"""Task statuses and the rules for moving between them."""

from __future__ import annotations

from enum import StrEnum

from deskagent.core.errors import InvalidTransition


class TaskStatus(StrEnum):
    QUEUED = "queued"
    PLANNING = "planning"
    RUNNING = "running"
    WAITING_FOR_APPROVAL = "waiting_for_approval"
    PAUSED = "paused"
    RECOVERING = "recovering"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


S = TaskStatus

TERMINAL: frozenset[TaskStatus] = frozenset({S.COMPLETED, S.FAILED, S.CANCELLED})

# States a task can be in while the process is actually working on it.
# If the app restarts and finds a task here, the work was interrupted.
ACTIVE: frozenset[TaskStatus] = frozenset({S.PLANNING, S.RUNNING, S.RECOVERING})

ALLOWED_TRANSITIONS: dict[TaskStatus, frozenset[TaskStatus]] = {
    S.QUEUED: frozenset({S.PLANNING, S.PAUSED, S.CANCELLED}),
    S.PLANNING: frozenset(
        {S.RUNNING, S.WAITING_FOR_APPROVAL, S.PAUSED, S.RECOVERING, S.FAILED, S.CANCELLED}
    ),
    S.RUNNING: frozenset(
        {S.WAITING_FOR_APPROVAL, S.PAUSED, S.RECOVERING, S.COMPLETED, S.FAILED, S.CANCELLED}
    ),
    S.WAITING_FOR_APPROVAL: frozenset({S.RUNNING, S.PLANNING, S.PAUSED, S.FAILED, S.CANCELLED}),
    # Resuming goes through RECOVERING (verify the checkpoint) or back to QUEUED.
    # PAUSED -> RUNNING is allowed only for an in-process pause where the
    # working context is still in memory.
    S.PAUSED: frozenset({S.QUEUED, S.RUNNING, S.RECOVERING, S.FAILED, S.CANCELLED}),
    S.RECOVERING: frozenset({S.PLANNING, S.RUNNING, S.PAUSED, S.FAILED, S.CANCELLED}),
    S.COMPLETED: frozenset(),
    S.FAILED: frozenset(),
    S.CANCELLED: frozenset(),
}


def can_transition(current: TaskStatus, new: TaskStatus) -> bool:
    return new in ALLOWED_TRANSITIONS[current]


def ensure_transition(current: TaskStatus | str, new: TaskStatus | str) -> None:
    current_s, new_s = TaskStatus(current), TaskStatus(new)
    if not can_transition(current_s, new_s):
        raise InvalidTransition(f"Task cannot move from '{current_s}' to '{new_s}'.")
