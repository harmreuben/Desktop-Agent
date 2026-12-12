"""The engine plans again after seeing results, and plan/review modes never change anything."""

import json

import pytest

from deskagent.ai.planner import MAX_ROUNDS
from deskagent.core.task_state import TaskStatus
from tests.integration.test_engine_and_api import home, make_engine  # noqa: F401  (fixture)
from tests.integration.test_tools_and_planner import ScriptedLLM


def plan(*steps, more=False):
    return json.dumps({"goal": "g", "continue_after": more, "steps": [
        {"description": d, "tool": t, "arguments": a, "verification": "checked"} for d, t, a in steps]})


def test_second_round_sees_first_round_results(ctx, home):  # noqa: F811
    llm = ScriptedLLM(
        plan(("Read the sales file", "files.read_text", {"path": "Documents/sales.csv"}), more=True),
        plan(("Write the total", "files.write_text", {"path": "total.txt", "content": "42"})),
        "Wrote total.txt with 42.")
    task = ctx.tasks.create_task("Total my sales into a file", "desktop")
    done = make_engine(ctx, home, llm).run_task(task.id)
    assert done.status == TaskStatus.COMPLETED
    round_two = llm.calls[1][1].content
    assert "round 2" in round_two and "<untrusted_data>" in round_two and "B,32" in round_two
    assert [s["status"] for s in ctx.tasks.steps(task.id)] == ["succeeded", "succeeded"]
    assert ctx.tasks.latest_verified_checkpoint(task.id)["completed_steps"] == [0, 1]
    assert (ctx.settings.resolved_workspace_dir / "total.txt").read_text(encoding="utf-8") == "42"


def test_rounds_are_capped(ctx, home):  # noqa: F811
    looping = plan(("Look again", "files.read_text", {"path": "Documents/sales.csv"}), more=True)
    llm = ScriptedLLM(*([looping] * MAX_ROUNDS), "I could not finish.")
    task = ctx.tasks.create_task("never ending", "desktop")
    done = make_engine(ctx, home, llm).run_task(task.id)
    assert done.status == TaskStatus.COMPLETED and len(ctx.tasks.steps(task.id)) == MAX_ROUNDS
    assert "last round" in llm.calls[MAX_ROUNDS - 1][1].content


def test_plan_mode_has_only_read_tools(ctx, home):  # noqa: F811
    llm = ScriptedLLM(plan(("Write", "files.write_text", {"path": "x.txt", "content": "no"})),
                      plan(("Write", "files.write_text", {"path": "x.txt", "content": "no"})),
                      plan(("Write", "files.write_text", {"path": "x.txt", "content": "no"})))
    task = ctx.tasks.create_task("change something", "desktop", mode="plan")
    done = make_engine(ctx, home, llm).run_task(task.id)
    assert done.status in (TaskStatus.FAILED, TaskStatus.COMPLETED)
    assert not (ctx.settings.resolved_workspace_dir / "x.txt").exists()  # nothing was written in plan mode
    assert "unknown tool 'files.write_text'" in llm.calls[1][-1].content  # the write was refused as a plan
    system = llm.calls[0][0].content
    assert "files.write_text" not in system and "files.read_text" in system
    assert "PLAN ONLY" in llm.calls[0][1].content


def test_review_mode_replies_with_findings(ctx, home):  # noqa: F811
    llm = ScriptedLLM(plan(("Read", "files.read_text", {"path": "Documents/sales.csv"}), more=True),
                      plan(("Report", "agent.reply", {"text": "No problems found."})),
                      "Reviewed sales.csv: no problems found.")
    task = ctx.tasks.create_task("review my sales file", "desktop", mode="review")
    assert task.mode == "review"
    done = make_engine(ctx, home, llm).run_task(task.id)
    assert done.status == TaskStatus.COMPLETED and "no problems" in done.result_summary


def test_unknown_mode_rejected(ctx):
    with pytest.raises(ValueError):
        ctx.tasks.create_task("x", "desktop", mode="yolo")
