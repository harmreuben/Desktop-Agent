"""3.1: the Dashboard shows the job in progress: progress for a timed job, its latest steps, its fix-later list."""

import time
from types import SimpleNamespace

from deskagent.app.pages.dashboard import DashboardPage
from deskagent.orchestration.issues import ProblemList
from deskagent.orchestration.task_service import StepSpec


def test_the_current_job_is_shown_live(qapp, ctx):
    task = ctx.tasks.create_task("Work for 60 minutes on the ledger", "telegram")
    ids = ctx.tasks.add_steps(task.id, [StepSpec("Write store.py", "desktop.write_file", {}, "write"),
                                        StepSpec("Run the tests", "code.run_tests", {}, "write")])
    ctx.tasks.update_step(ids[0], "succeeded", "ok")
    ctx.tasks.update_step(ids[1], "failed", "terminal")
    problems = ProblemList()
    problems.add("Run the tests", "code.run_tests", {}, "The terminal window did not open")
    engine = SimpleNamespace(current_task=task.id, job_started=time.monotonic() - 15 * 60, job_asked=60.0,
                             _problems=problems, paused=False, running=True, pause_reason=None)
    page = DashboardPage(ctx, lambda name: None, engine=engine)
    assert page.job_eyebrow.text().endswith(f"TASK #{task.id}") and page.job_title.text() == task.title
    assert 24 <= page.job_progress.value() <= 26 and "15 of 60 minutes" in page.job_time.text()
    assert [page.job_steps.item(i).text() for i in range(2)] == ["✓ Write store.py", "✗ Run the tests"]
    assert "#1  Run the tests" in page.job_problems.text()
    engine.current_task = None
    page.refresh()
    assert page.job_title.text() == "Nothing running" and page.job_steps.count() == 0
