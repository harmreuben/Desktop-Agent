import pytest

from deskagent.core.errors import InvalidTransition
from deskagent.core.task_state import (
    ALLOWED_TRANSITIONS, TERMINAL, TaskStatus, can_transition, ensure_transition,
)


def test_all_nine_required_statuses_exist():
    assert {s.value for s in TaskStatus} == {
        "queued", "planning", "running", "waiting_for_approval", "paused",
        "recovering", "completed", "failed", "cancelled",
    }


def test_every_status_has_transition_rules():
    assert set(ALLOWED_TRANSITIONS) == set(TaskStatus)


@pytest.mark.parametrize("terminal", sorted(TERMINAL))
def test_terminal_states_are_final(terminal):
    for target in TaskStatus:
        assert not can_transition(terminal, target)


def test_cannot_jump_from_queued_to_completed():
    with pytest.raises(InvalidTransition):
        ensure_transition("queued", "completed")


def test_normal_lifecycle_is_allowed():
    path = ["queued", "planning", "running", "waiting_for_approval", "running", "completed"]
    for current, new in zip(path, path[1:]):
        ensure_transition(current, new)


def test_any_non_terminal_state_can_be_cancelled():
    for status in set(TaskStatus) - TERMINAL:
        assert can_transition(status, TaskStatus.CANCELLED)


def test_unknown_status_rejected():
    with pytest.raises(ValueError):
        ensure_transition("queued", "done")
