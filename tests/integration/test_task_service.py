import pytest

from deskagent.bootstrap import build_context
from deskagent.core.errors import InvalidTransition, VerificationFailed
from deskagent.core.task_state import TaskStatus
from deskagent.orchestration.task_service import StepSpec, TaskNotFound
from deskagent.security.secrets import MemorySecretBackend

S = TaskStatus


def _run_to_running(tasks, instruction="Open Excel and total sales"):
    task = tasks.create_task(instruction, "desktop")
    tasks.transition(task.id, S.PLANNING)
    return tasks.transition(task.id, S.RUNNING)


def test_create_task_defaults_and_validation(ctx):
    task = ctx.tasks.create_task("Open Excel\nthen total column C", "telegram", priority=2)
    assert task.status == S.QUEUED and task.title == "Open Excel" and task.priority == 2
    with pytest.raises(ValueError):
        ctx.tasks.create_task("   ", "desktop")
    with pytest.raises(ValueError):
        ctx.tasks.create_task("x", "desktop", priority=0)


def test_full_lifecycle_sets_timestamps_logs_audit_and_events(ctx):
    events = []
    ctx.bus.subscribe("task.status", lambda e: events.append(e.payload["status"]))
    task = _run_to_running(ctx.tasks)
    assert task.started_at is not None and task.finished_at is None
    [step_id] = ctx.tasks.add_steps(task.id, [StepSpec("Create workbook", "excel.create", {"path": "out.xlsx"},
                                                      "write", "file exists")])
    ctx.tasks.update_step(step_id, "running")
    ctx.tasks.update_step(step_id, "succeeded", observation="out.xlsx created, 1 sheet")
    done = ctx.tasks.complete(task.id, "Report created")
    assert done.status == S.COMPLETED and done.finished_at and done.result_summary == "Report created"
    assert events == ["planning", "running", "completed"]
    assert any(l["event"] == "task.status" for l in ctx.tasks.logs(task.id))
    assert ctx.audit.recent(action="task.status")
    assert ctx.tasks.steps(task.id)[0]["attempt"] == 1


def test_illegal_transition_is_rejected_and_nothing_changes(ctx):
    task = ctx.tasks.create_task("x", "cli")
    with pytest.raises(InvalidTransition):
        ctx.tasks.transition(task.id, S.COMPLETED)
    assert ctx.tasks.get(task.id).status == S.QUEUED


def test_completion_requires_verified_steps(ctx):
    task = _run_to_running(ctx.tasks)
    with pytest.raises(VerificationFailed, match="no recorded steps"):
        ctx.tasks.complete(task.id, "done?")
    ids = ctx.tasks.add_steps(task.id, [StepSpec("a"), StepSpec("b")])
    ctx.tasks.update_step(ids[0], "succeeded")
    with pytest.raises(VerificationFailed, match=r"\[1\]"):
        ctx.tasks.complete(task.id, "done?")
    ctx.tasks.update_step(ids[1], "skipped")
    assert ctx.tasks.complete(task.id, "ok").status == S.COMPLETED


def test_fail_records_classified_and_redacted_error(ctx):
    ctx.redactor.register("tok-1234567890")
    task = _run_to_running(ctx.tasks)
    failed = ctx.tasks.fail(task.id, PermissionError("access denied using tok-1234567890"))
    assert failed.status == S.FAILED and failed.error_class == "permission"
    assert "tok-1234567890" not in failed.error_message


def test_retry_limit(ctx):
    task = ctx.tasks.create_task("x", "cli", max_retries=2)
    assert ctx.tasks.record_retry(task.id) == 1
    assert ctx.tasks.record_retry(task.id) == 2
    with pytest.raises(InvalidTransition):
        ctx.tasks.record_retry(task.id)


def test_queue_order_is_priority_then_age(ctx):
    low = ctx.tasks.create_task("low", "cli", priority=8)
    urgent = ctx.tasks.create_task("urgent", "cli", priority=1)
    ctx.tasks.create_task("urgent too", "cli", priority=1)
    assert ctx.tasks.next_queued().id == urgent.id
    assert low.id != urgent.id


def test_checkpoints_only_verified_ones_are_used_for_resume(ctx):
    task = _run_to_running(ctx.tasks)
    assert ctx.tasks.latest_verified_checkpoint(task.id) is None
    ctx.tasks.add_checkpoint(task.id, [0], [1, 2], {"file": "a.xlsx"}, verified=True, git_commit="abc123")
    ctx.tasks.add_checkpoint(task.id, [0, 1], [2], {"file": "a.xlsx"}, verified=False)
    cp = ctx.tasks.latest_verified_checkpoint(task.id)
    assert cp["sequence"] == 1 and cp["completed_steps"] == [0] and cp["pending_steps"] == [1, 2]
    assert cp["context"] == {"file": "a.xlsx"} and cp["git_commit"] == "abc123"


def test_interrupted_tasks_are_paused_on_restart_never_assumed_done(settings):
    first = build_context(settings, secret_backend=MemorySecretBackend(), configure_logs=False)
    running = _run_to_running(first.tasks)
    planning = first.tasks.create_task("plan me", "cli")
    first.tasks.transition(planning.id, S.PLANNING)
    queued = first.tasks.create_task("waiting", "cli")
    finished = _run_to_running(first.tasks, "finish me")
    first.tasks.transition(finished.id, S.CANCELLED)

    # Simulate the app being closed and started again.
    second = build_context(settings, secret_backend=MemorySecretBackend(), configure_logs=False)
    assert second.tasks.get(running.id).status == S.PAUSED
    assert second.tasks.get(planning.id).status == S.PAUSED
    assert second.tasks.get(queued.id).status == S.QUEUED
    assert second.tasks.get(finished.id).status == S.CANCELLED
    assert "interrupted" in second.tasks.logs(running.id)[-1]["message"]


def test_paused_task_resumes_through_recovery(ctx):
    task = _run_to_running(ctx.tasks)
    ctx.tasks.transition(task.id, S.PAUSED, reason="scheduled break")
    ctx.tasks.transition(task.id, S.RECOVERING, reason="verifying checkpoint")
    assert ctx.tasks.transition(task.id, S.RUNNING).status == S.RUNNING


def test_missing_task(ctx):
    with pytest.raises(TaskNotFound):
        ctx.tasks.get(12345)
    with pytest.raises(TaskNotFound):
        ctx.tasks.transition(12345, S.PLANNING)


def test_list_tasks_filters_by_status(ctx):
    a = ctx.tasks.create_task("a", "cli")
    ctx.tasks.create_task("b", "cli")
    ctx.tasks.transition(a.id, S.CANCELLED)
    assert [t.id for t in ctx.tasks.list_tasks(S.CANCELLED)] == [a.id]
    assert len(ctx.tasks.list_tasks()) == 2


def test_interrupted_task_shows_done_and_left_and_can_continue(ctx):
    from deskagent.core.task_state import TaskStatus
    from deskagent.orchestration.task_service import StepSpec

    task = ctx.tasks.create_task("Build the report", "telegram")
    ctx.tasks.transition(task.id, TaskStatus.PLANNING)
    ctx.tasks.transition(task.id, TaskStatus.RUNNING)
    first, second = ctx.tasks.add_steps(task.id, [StepSpec("Open Excel", "desktop.open_app", {}, "write"),
                                                  StepSpec("Type the data", "desktop.type_table", {}, "write")])
    ctx.tasks.update_step(first, "running")
    ctx.tasks.update_step(first, "succeeded", "ok")
    assert ctx.tasks.recover_interrupted_tasks() == [task.id]          # DeskAgent restarted
    assert [t.id for t in ctx.tasks.interrupted()] == [task.id]
    summary = ctx.tasks.recovery_summary(task.id)
    assert "Finished: Open Excel" in summary and "Type the data" in summary
    new = ctx.tasks.continue_interrupted(task.id)
    assert ctx.tasks.get(task.id).status == TaskStatus.CANCELLED and ctx.tasks.interrupted() == []
    # 4.0: the original request and the work already done go with it (without a saved place, the finished steps)
    assert "Work already done (✓ worked, ✗ failed):\n✓ Open Excel" in new.instruction
    assert "The original request:" in new.instruction and new.status == TaskStatus.QUEUED
