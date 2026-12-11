import json
import threading

import pytest
from fastapi.testclient import TestClient

from deskagent.api.server import create_api, ensure_token
from deskagent.core.errors import PermissionDenied
from deskagent.core.task_state import TaskStatus
from deskagent.orchestration.engine import AgentEngine
from deskagent.security.file_access import default_policy
from deskagent.security.secrets import KnownSecret
from deskagent.tools.base import Tool, ToolArgs, ToolResult
from deskagent.tools.builtin import default_registry
from tests.integration.test_tools_and_planner import ScriptedLLM


def plan(*steps):
    return json.dumps({"goal": "g", "steps": [
        {"description": d, "tool": t, "arguments": a, "verification": "checked"} for d, t, a in steps]})


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "home"
    (h / "Documents").mkdir(parents=True)
    (h / "Documents" / "sales.csv").write_text("item,amount\nA,10\nB,32\n", encoding="utf-8")
    return h


def make_engine(ctx, home, llm, registry=None, answer="reject"):
    """answer: how approval requests are answered in tests ("reject", "approve" or None = nobody answers)."""
    ws = ctx.settings.resolved_workspace_dir
    engine = AgentEngine(ctx, llm_factory=lambda: llm, registry=registry,
                         policy=default_policy(home, ws, ctx.settings.resolved_data_dir), home=home)
    if answer is not None:
        def respond(event, service=engine.approvals):
            if service.get(event.payload["approval_id"]).status == "pending":
                service.decide(event.payload["approval_id"], answer == "approve", actor="test", channel="desktop")

        ctx.bus.subscribe("approval.requested", respond)
    return engine


def test_end_to_end_read_and_report(ctx, home):
    llm = ScriptedLLM(plan(("Read the sales file", "files.read_text", {"path": "Documents/sales.csv"})),
                      "Total sales are 42 (A 10, B 32).")
    events = []
    ctx.bus.subscribe("*", lambda e: events.append(e.topic))
    task = ctx.tasks.create_task("Total my sales csv", "desktop")
    done = make_engine(ctx, home, llm).run_task(task.id)
    assert done.status == TaskStatus.COMPLETED
    assert done.result_summary == "Total sales are 42 (A 10, B 32)."
    [step] = ctx.tasks.steps(task.id)
    assert step["status"] == "succeeded" and "B,32" in step["observation"]
    assert ctx.tasks.latest_verified_checkpoint(task.id)["completed_steps"] == [0]
    summary_prompt = llm.calls[1][1].content
    assert "<untrusted_data>" in summary_prompt and "B,32" in summary_prompt
    assert events.count("task.plan") == 1 and "task.result" in events


def test_reply_only_task_uses_one_call(ctx, home):
    llm = ScriptedLLM(plan(("Say hi", "agent.reply", {"text": "Hello Johnson!"})))
    task = ctx.tasks.create_task("hello", "desktop")
    done = make_engine(ctx, home, llm).run_task(task.id)
    assert done.status == TaskStatus.COMPLETED and done.result_summary == "Hello Johnson!"
    assert len(llm.calls) == 1


def test_write_task_creates_file_in_workspace(ctx, home):
    llm = ScriptedLLM(plan(("Write note", "files.write_text", {"path": "note.md", "content": "# Hi"})),
                      "Created note.md in your workspace.")
    task = ctx.tasks.create_task("make a note", "desktop")
    assert make_engine(ctx, home, llm).run_task(task.id).status == TaskStatus.COMPLETED
    assert (ctx.settings.resolved_workspace_dir / "note.md").read_text(encoding="utf-8") == "# Hi"


def test_failed_step_fails_task_and_never_claims_success(ctx, home):
    llm = ScriptedLLM(plan(("Read missing", "files.read_text", {"path": "Documents/none.csv"}),
                           ("Reply", "agent.reply", {"text": "done"})))
    task = ctx.tasks.create_task("read", "desktop")
    done = make_engine(ctx, home, llm).run_task(task.id)
    assert done.status == TaskStatus.FAILED and done.error_class == "logic"
    steps = ctx.tasks.steps(task.id)
    assert steps[0]["status"] == "failed" and steps[1]["status"] == "skipped"  # never ran: an earlier step failed
    assert "completed" not in [s["status"] for s in steps[:1]]


def test_access_outside_home_is_refused(ctx, home, tmp_path):
    llm = ScriptedLLM(plan(("Read", "files.read_text", {"path": str(tmp_path / "x.txt")})))
    task = ctx.tasks.create_task("read", "desktop")
    done = make_engine(ctx, home, llm).run_task(task.id)
    assert done.status == TaskStatus.FAILED and done.error_class == "permission"


def test_no_provider_fails_with_clear_message(ctx, home):
    def no_llm():
        from deskagent.core.errors import EnvironmentProblem
        raise EnvironmentProblem("No AI provider is set up.")

    engine = AgentEngine(ctx, llm_factory=no_llm, home=home)
    task = ctx.tasks.create_task("x", "desktop")
    done = engine.run_task(task.id)
    assert done.status == TaskStatus.FAILED and "No AI provider" in done.error_message


class DangerArgs(ToolArgs):
    pass


class DeleteEverything(Tool):
    name = "files.delete_all"
    description = "dangerous"
    risk = "destructive"
    ran = False

    def run(self, args, ctx):
        DeleteEverything.ran = True
        return ToolResult(True, "deleted")


def test_risky_step_waits_for_approval_and_no_means_no(ctx, home):
    DeleteEverything.ran = False
    registry = default_registry()
    registry.register(DeleteEverything())
    llm = ScriptedLLM(plan(("List", "files.list_dir", {"path": "Documents"}),
                           ("Delete", "files.delete_all", {})))
    task = ctx.tasks.create_task("clean up", "desktop")
    done = make_engine(ctx, home, llm, registry, answer="reject").run_task(task.id)
    assert done.status == TaskStatus.FAILED and done.error_class == "permission"
    assert "You said no" in done.error_message and not DeleteEverything.ran
    assert [s["status"] for s in ctx.tasks.steps(task.id)] == ["succeeded", "pending"]
    with ctx.db.connection() as conn:
        row = conn.execute("SELECT status, decision_channel FROM approval_requests").fetchone()
    assert (row["status"], row["decision_channel"]) == ("rejected", "desktop")


def test_risky_step_runs_after_yes(ctx, home):
    DeleteEverything.ran = False
    registry = default_registry()
    registry.register(DeleteEverything())
    llm = ScriptedLLM(plan(("Delete", "files.delete_all", {})), "Deleted.")
    task = ctx.tasks.create_task("clean up", "desktop")
    done = make_engine(ctx, home, llm, registry, answer="approve").run_task(task.id)
    assert done.status == TaskStatus.COMPLETED and DeleteEverything.ran


class SlowTool(Tool):
    name = "test.slow"
    description = "waits"
    started = threading.Event()

    def run(self, args, ctx):
        SlowTool.started.set()
        ctx.token.sleep(10)
        return ToolResult(True, "finished")


def test_cancel_running_task_stops_promptly(ctx, home):
    registry = default_registry()
    registry.register(SlowTool())
    engine = make_engine(ctx, home, ScriptedLLM(plan(("Wait", "test.slow", {}))), registry)
    task = ctx.tasks.create_task("wait", "desktop")
    worker = threading.Thread(target=engine.run_task, args=(task.id,))
    worker.start()
    assert SlowTool.started.wait(5)
    engine.cancel(task.id)
    worker.join(3)
    assert not worker.is_alive()
    assert ctx.tasks.get(task.id).status == TaskStatus.CANCELLED


def test_background_loop_processes_queue(ctx, home):
    engine = make_engine(ctx, home, ScriptedLLM(plan(("Hi", "agent.reply", {"text": "hi"}))))
    done = threading.Event()
    ctx.bus.subscribe("task.result", lambda e: done.set())
    engine.start()
    try:
        ctx.tasks.create_task("hi", "desktop")
        engine.wake()
        assert done.wait(5)
    finally:
        engine.stop()
    assert not engine.running


def test_cancel_queued_task(ctx, home):
    engine = make_engine(ctx, home, ScriptedLLM())
    task = ctx.tasks.create_task("later", "desktop")
    engine.cancel(task.id)
    assert ctx.tasks.get(task.id).status == TaskStatus.CANCELLED

# ───────────── local API ─────────────


@pytest.fixture
def api(ctx, home):
    engine = make_engine(ctx, home, ScriptedLLM())
    token = ensure_token(ctx)
    client = TestClient(create_api(ctx, engine))
    return client, {"Authorization": f"Bearer {token}"}


def test_api_requires_token(api, ctx):
    client, _ = api
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/tasks").status_code == 401
    assert client.get("/tasks", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert ctx.audit.recent(action="api.auth")[0]["outcome"] == "denied"


def test_api_create_get_cancel(api, ctx):
    client, auth = api
    created = client.post("/tasks", json={"instruction": "List my Documents"}, headers=auth)
    assert created.status_code == 201 and created.json()["status"] == "queued"
    tid = created.json()["id"]
    assert ctx.tasks.get(tid).source == "api"
    assert client.get(f"/tasks/{tid}", headers=auth).json()["steps"] == []
    assert client.post(f"/tasks/{tid}/cancel", headers=auth).status_code == 200
    assert client.post(f"/tasks/{tid}/cancel", headers=auth).status_code == 409
    assert client.get("/tasks/999", headers=auth).status_code == 404
    assert client.post("/tasks", json={"instruction": ""}, headers=auth).status_code == 422


def test_token_is_created_once_and_kept(ctx):
    first = ensure_token(ctx)
    assert len(first) > 30 and ensure_token(ctx) == first
    assert ctx.secrets.get(KnownSecret.LOCAL_API_TOKEN) == first


def test_api_never_binds_outside_localhost():
    from deskagent.api import server
    assert server.HOST == "127.0.0.1"


def test_permission_denied_is_agent_error():
    assert PermissionDenied("x").error_class.value == "permission"


def test_real_server_binds_localhost_only(ctx, home):
    import socket
    import time

    import httpx

    from deskagent.api.server import LocalApiServer

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = LocalApiServer(create_api(ctx, None), port)
    server.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        assert server.started
        assert server.server.config.host == "127.0.0.1"
        assert httpx.get(f"http://127.0.0.1:{port}/health", timeout=5).json()["status"] == "ok"
    finally:
        server.stop()
