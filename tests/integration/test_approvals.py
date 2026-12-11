"""Phase 10: approvals end to end (service, engine, desktop, files, git, browser, Telegram, page)."""

import json
import shutil
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from deskagent.approvals.service import ApprovalService
from deskagent.core.cancellation import CancellationToken
from deskagent.core.errors import OperationCancelled, PermissionDenied
from deskagent.core.task_state import TaskStatus
from deskagent.database.telegram_repository import TelegramUserRepository
from deskagent.orchestration.engine import AgentEngine
from deskagent.security.file_access import default_policy
from deskagent.security.secrets import KnownSecret
from deskagent.telegram.api import TelegramAPI
from deskagent.telegram.bot import TelegramBot
from tests.fakes import FakeDesktop
from tests.integration.test_engine_and_api import home, make_engine  # noqa: F401
from tests.integration.test_telegram import ME, TOKEN, FakeTelegram, message
from tests.integration.test_tools_and_planner import ScriptedLLM


def plan(*steps, more=False):
    return json.dumps({"goal": "g", "continue_after": more, "steps": [
        {"description": d, "tool": t, "arguments": a, "verification": "checked"} for d, t, a in steps]})


def answer_all(ctx, engine, approve, record=None):
    def respond(event):
        if record is not None:
            record.append(engine.ctx.tasks.get(event.payload["task_id"]).status)
        if engine.approvals.get(event.payload["approval_id"]).status == "pending":
            engine.approvals.decide(event.payload["approval_id"], approve, actor="test", channel="desktop")
    ctx.bus.subscribe("approval.requested", respond)


# ───────────── the service ─────────────

class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 2, 9, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now


def test_request_wait_and_answer_from_another_thread(ctx):
    task = ctx.tasks.create_task("t", "desktop")
    service = ApprovalService(ctx)
    approval = service.request(task.id, "destructive", "Delete old.pdf", details={"path": "old.pdf"})
    assert service.pending()[0].id == approval.id
    threading.Timer(0.3, lambda: service.decide(approval.id, True, actor="me", channel="desktop")).start()
    done = service.wait(approval.id, poll=0.05)
    assert done.status == "approved" and done.decided_by == "me" and done.channel == "desktop"
    with pytest.raises(PermissionDenied, match="already approved"):
        service.decide(approval.id, False, actor="me", channel="desktop")


def test_no_answer_in_time_means_no(ctx):
    task = ctx.tasks.create_task("t", "desktop")
    clock = Clock()
    service = ApprovalService(ctx, timeout_min=10, clock=clock)
    approval = service.request(task.id, "external", "Send the email")
    clock.now += timedelta(minutes=11)
    assert service.wait(approval.id, poll=0.01).status == "expired"
    with pytest.raises(PermissionDenied):
        service.decide(approval.id, True, actor="me", channel="desktop")


def test_cancel_while_waiting(ctx):
    task = ctx.tasks.create_task("t", "desktop")
    service = ApprovalService(ctx)
    approval = service.request(task.id, "external", "x")
    token = CancellationToken()
    token.cancel("stop")
    with pytest.raises(OperationCancelled):
        service.wait(approval.id, token, poll=0.01)
    assert service.get(approval.id).status == "cancelled"


def test_restart_expires_old_requests_and_secrets_are_masked(ctx):
    task = ctx.tasks.create_task("t", "desktop")
    service = ApprovalService(ctx)
    approval = service.request(task.id, "external", "Use key sk-abcdefghijklmnopqrstuvwxyz123456")
    assert "sk-abcdef" not in service.get(approval.id).summary
    assert service.expire_all_pending() == 1 and service.get(approval.id).status == "expired"


def test_pin_needed_for_money_on_telegram(ctx):
    task = ctx.tasks.create_task("t", "desktop")
    service = ApprovalService(ctx)
    pay = service.request(task.id, "financial", "Pay KES 500")
    with pytest.raises(PermissionDenied, match="no(ne)? is set|none is set"):
        service.decide(pay.id, True, actor="tg", channel="telegram")
    ctx.secrets.set(KnownSecret.APPROVAL_PIN, "2468")
    with pytest.raises(PermissionDenied, match="Wrong PIN"):
        service.decide(pay.id, True, actor="tg", channel="telegram", pin="1111")
    assert service.decide(pay.id, True, actor="tg", channel="telegram", pin="2468").status == "approved"
    other = service.request(task.id, "financial", "Pay again")
    assert service.decide(other.id, True, actor="me", channel="desktop").status == "approved"  # at the PC: no PIN


# ───────────── the engine ─────────────

def test_task_waits_with_status_and_runs_after_yes(ctx, home, tmp_path):  # noqa: F811
    doomed = home / "Documents" / "old notes.txt"
    doomed.write_text("old")
    statuses = []
    engine = make_engine(ctx, home, ScriptedLLM(plan(("Delete old notes", "files.delete",
                                                      {"path": "Documents/old notes.txt"})), "Done."), answer=None)
    answer_all(ctx, engine, True, statuses)
    task = ctx.tasks.create_task("delete my old notes", "desktop")
    done = engine.run_task(task.id)
    assert done.status == TaskStatus.COMPLETED and not doomed.exists()
    assert statuses == [TaskStatus.WAITING_FOR_APPROVAL]


def test_no_keeps_the_file(ctx, home):  # noqa: F811
    keep = home / "Documents" / "keep.txt"
    keep.write_text("keep")
    engine = make_engine(ctx, home, ScriptedLLM(plan(("Delete", "files.delete", {"path": "Documents/keep.txt"}))))
    done = engine.run_task(ctx.tasks.create_task("delete keep.txt", "desktop").id)
    assert done.status == TaskStatus.FAILED and "You said no" in done.error_message and keep.exists()


def test_replace_original_backs_up_first(ctx, home):  # noqa: F811
    original = home / "Documents" / "budget.csv"
    original.write_text("old,1\n")
    ws = ctx.settings.resolved_workspace_dir
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "budget fixed.csv").write_text("new,2\n")
    engine = make_engine(ctx, home, ScriptedLLM(plan(("Replace", "files.replace_original", {
        "new_file": "budget fixed.csv", "original": "Documents/budget.csv"})), "Replaced."), answer="approve")
    done = engine.run_task(ctx.tasks.create_task("put the fixed budget back", "desktop").id)
    assert done.status == TaskStatus.COMPLETED and original.read_text() == "new,2\n"
    backups = list((ws / ".backups" / "originals").iterdir())
    assert len(backups) == 1 and backups[0].read_text() == "old,1\n"


def test_replace_refuses_files_from_outside_the_workspace(ctx, home):  # noqa: F811
    (home / "Documents" / "a.csv").write_text("a")
    (home / "Documents" / "b.csv").write_text("b")
    engine = make_engine(ctx, home, ScriptedLLM(plan(("Replace", "files.replace_original", {
        "new_file": str(home / "Documents" / "a.csv"), "original": "Documents/b.csv"}))), answer="approve")
    done = engine.run_task(ctx.tasks.create_task("x", "desktop").id)
    assert done.status == TaskStatus.FAILED and "workspace" in done.error_message
    assert (home / "Documents" / "b.csv").read_text() == "b"


def _desktop_engine(ctx, home, llm, approve):
    fake = FakeDesktop()
    fake.add_window("Chat - WhatsApp", "whatsapp.exe", controls=[("Message", "Edit"), ("Send", "Button")])
    engine = AgentEngine(ctx, llm_factory=lambda: llm, desktop=fake, home=home, policy=default_policy(
        home, ctx.settings.resolved_workspace_dir, ctx.settings.resolved_data_dir))
    answer_all(ctx, engine, approve)
    return engine, fake


@pytest.mark.parametrize("approve", [True, False])
def test_send_button_in_a_desktop_app(ctx, home, approve):  # noqa: F811
    llm = ScriptedLLM(plan(("Send it", "desktop.click_control", {"window_title": "WhatsApp", "control_name": "Se"})),
                      "Sent.")
    engine, fake = _desktop_engine(ctx, home, llm, approve)
    done = engine.run_task(ctx.tasks.create_task("send the message", "desktop").id)
    assert (("invoke", "Send") in fake.log) is approve
    assert done.status == (TaskStatus.COMPLETED if approve else TaskStatus.FAILED)


@pytest.mark.skipif(shutil.which("git") is None, reason="Git is not installed")
def test_git_push_asks_and_no_means_it_does_not_run(ctx, home):  # noqa: F811
    from deskagent.coding import templates

    root = ctx.settings.resolved_workspace_dir / "projects"
    root.mkdir(parents=True, exist_ok=True)
    project, _ = templates.create(root, "pushy", "empty")
    subprocess.run(["git", "init", "-q"], cwd=project, check=True)
    engine = make_engine(ctx, home, ScriptedLLM(plan(("Push", "code.run", {"project": "pushy",
                                                                           "command": ["git", "push"]}))))
    done = engine.run_task(ctx.tasks.create_task("push my code", "desktop").id)
    assert done.status == TaskStatus.FAILED and "You said no" in done.error_message
    with ctx.db.connection() as conn:
        row = conn.execute("SELECT action_type, summary FROM approval_requests").fetchone()
    assert row["action_type"] == "external" and "git push" in row["summary"]


def test_browser_order_happens_only_after_yes(ctx, home):  # noqa: F811
    from deskagent.browser.session import BrowserManager, BrowserOptions, BrowserSession
    from tests.integration.test_browser import Shop

    options = BrowserOptions(profile_dir=ctx.settings.resolved_data_dir / "bp", downloads_dir=home, headless=True)
    probe = BrowserSession(options)
    try:
        probe.start()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"no browser: {exc}")
    finally:
        probe.close()
    from http.server import ThreadingHTTPServer

    server = ThreadingHTTPServer(("127.0.0.1", 0), Shop)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    site = f"http://127.0.0.1:{server.server_address[1]}"
    Shop.posts.clear()
    try:
        llm = ScriptedLLM(plan(("Open", "browser.open", {"url": site}),
                               ("Name", "browser.fill", {"target": "Full name", "text": "Johnson"}),
                               ("Order", "browser.click", {"target": "Place order"})), "Ordered.")
        engine = make_engine(ctx, home, llm, answer="approve")
        engine.browser = BrowserManager(ctx, options=options)
        done = engine.run_task(ctx.tasks.create_task("order", "desktop").id)
        assert done.status == TaskStatus.COMPLETED, done.error_message
        assert Shop.posts == ["/order"]
    finally:
        server.shutdown()


# ───────────── Telegram ─────────────

@pytest.fixture
def tg(ctx, home):  # noqa: F811
    repo = TelegramUserRepository(ctx.db)
    repo.add(ME, "Johnson", can_approve=True)
    repo.touch(repo.by_telegram_id(ME).id)
    fake = FakeTelegram()
    engine = make_engine(ctx, home, ScriptedLLM(), answer=None)
    bot = TelegramBot(ctx, TelegramAPI(TOKEN, transport=httpx.MockTransport(fake)), engine, background=False)
    bot._subscribe()
    return bot, fake, engine


def _buttons(fake):
    return [b for m, b in fake.calls if m == "sendMessage" and "reply_markup" in b]


def test_telegram_buttons_approve(ctx, tg):
    bot, fake, engine = tg
    task = ctx.tasks.create_task("t", "desktop")
    approval = engine.approvals.request(task.id, "destructive", "Delete old.pdf")
    [sent] = _buttons(fake)
    data = [b["callback_data"] for b in sent["reply_markup"]["inline_keyboard"][0]]
    assert data == [f"ap:{approval.id}:y", f"ap:{approval.id}:n"] and "Delete old.pdf" in sent["text"]
    bot.handle_update({"update_id": 2, "callback_query": {
        "id": "cb1", "data": data[0], "from": {"id": ME}, "message": {"message_id": 9, "chat": {"id": ME}}}})
    assert engine.approvals.get(approval.id).status == "approved"
    assert engine.approvals.get(approval.id).channel == "telegram"
    assert any(m == "editMessageText" for m, _ in fake.calls)


def test_telegram_strangers_cannot_press_buttons(ctx, tg):
    bot, fake, engine = tg
    approval = engine.approvals.request(ctx.tasks.create_task("t", "desktop").id, "destructive", "x")
    bot.handle_update({"update_id": 3, "callback_query": {
        "id": "cb2", "data": f"ap:{approval.id}:y", "from": {"id": 999}, "message": {"chat": {"id": 999}}}})
    assert engine.approvals.get(approval.id).status == "pending"


def test_telegram_money_needs_pin(ctx, tg):
    bot, fake, engine = tg
    ctx.secrets.set(KnownSecret.APPROVAL_PIN, "2468")
    approval = engine.approvals.request(ctx.tasks.create_task("t", "desktop").id, "financial", "Pay KES 500")
    [sent] = _buttons(fake)
    assert [b["text"] for b in sent["reply_markup"]["inline_keyboard"][0]] == ["❌ Reject"]
    bot.handle_update(message(f"/approve {approval.id}"))
    assert "Wrong PIN" in fake.texts()[-1] and engine.approvals.get(approval.id).status == "pending"
    bot.handle_update(message("/approvals"))
    assert "needs PIN" in fake.texts()[-1]
    bot.handle_update(message(f"/approve {approval.id} 2468"))
    assert engine.approvals.get(approval.id).status == "approved"
    assert ("deleteMessage" in [m for m, _ in fake.calls])
    with ctx.db.connection() as conn:
        assert not any("2468" in (r["content"] or "") for r in conn.execute("SELECT content FROM telegram_messages"))


def test_telegram_reject_and_cannot_approve_account(ctx, tg):
    bot, fake, engine = tg
    approval = engine.approvals.request(ctx.tasks.create_task("t", "desktop").id, "external", "Send email")
    repo = TelegramUserRepository(ctx.db)
    repo.set_flags(repo.by_telegram_id(ME).id, is_authorised=True, can_approve=False)
    bot.handle_update(message(f"/approve {approval.id}"))
    assert "may not approve" in fake.texts()[-1]
    repo.set_flags(repo.by_telegram_id(ME).id, is_authorised=True, can_approve=True)
    bot.handle_update(message(f"/reject {approval.id}"))
    assert engine.approvals.get(approval.id).status == "rejected"


def test_whole_flow_task_waits_then_telegram_yes(ctx, tg, home):  # noqa: F811
    bot, fake, engine = tg
    doomed = home / "Documents" / "tmp.txt"
    doomed.write_text("x")
    engine.llm_factory = lambda: ScriptedLLM(plan(("Delete", "files.delete", {"path": "Documents/tmp.txt"})), "Done.")
    task = ctx.tasks.create_task("delete tmp", "desktop")
    runner = threading.Thread(target=engine.run_task, args=(task.id,))
    runner.start()
    deadline = time.time() + 5
    while not _buttons(fake) and time.time() < deadline:
        time.sleep(0.05)
    assert ctx.tasks.get(task.id).status == TaskStatus.WAITING_FOR_APPROVAL
    data = _buttons(fake)[0]["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
    bot.handle_update({"update_id": 4, "callback_query": {"id": "c", "data": data, "from": {"id": ME},
                                                          "message": {"message_id": 1, "chat": {"id": ME}}}})
    runner.join(10)
    assert ctx.tasks.get(task.id).status == TaskStatus.COMPLETED and not doomed.exists()


# ───────────── security review fixes ─────────────

def test_database_tampering_does_not_approve(ctx):
    """A script (running with the user's rights) writes 'approved' into the database: it is not trusted."""
    task = ctx.tasks.create_task("t", "desktop")
    service = ApprovalService(ctx)
    approval = service.request(task.id, "destructive", "Delete everything")
    with ctx.db.connection() as conn:
        conn.execute("UPDATE approval_requests SET status = 'approved' WHERE id = ?", (approval.id,))
    assert service.wait(approval.id, poll=0.01).status == "rejected"
    with ctx.db.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM audit_logs WHERE action = 'approval.tampered'").fetchone()[0] == 1


def test_agent_cannot_reach_where_approvals_are_answered():
    from deskagent.browser.session import check_url
    from deskagent.computer import protection

    for url in ("https://web.telegram.org/k/", "t.me/desk_bot", "http://127.0.0.1:8765/approvals"):
        with pytest.raises(PermissionDenied):
            check_url(url)
    with pytest.raises(PermissionDenied):
        protection.check_window("Telegram.exe", "Telegram")


def test_answer_landing_between_reads_is_not_called_tampering(ctx):
    task = ctx.tasks.create_task("t", "desktop")
    service = ApprovalService(ctx)
    approval = service.request(task.id, "destructive", "Delete old.pdf", details={"path": "old.pdf"})
    real_get, calls = service.get, []

    def get_then_answer(approval_id):
        row = real_get(approval_id)
        if not calls:  # the user answers right in the middle of the agent's look at the row
            calls.append(1)
            threading.Thread(target=lambda: service.decide(approval_id, True, actor="me",
                                                           channel="desktop")).start()
            time.sleep(0.05)
        return row

    service.get = get_then_answer
    done = service.wait(approval.id, poll=0.01)
    assert done.status == "approved" and done.decided_by == "me"
    with ctx.db.connection() as conn:
        assert not conn.execute("SELECT 1 FROM audit_logs WHERE action = 'approval.tampered'").fetchall()


def test_answer_saved_but_not_yet_remembered_is_not_called_tampering(ctx):
    """The other half of the timing gap: the row says approved a moment before the answer is remembered."""
    task = ctx.tasks.create_task("t", "desktop")
    service = ApprovalService(ctx)
    approval = service.request(task.id, "destructive", "Delete old.pdf", details={"path": "old.pdf"})
    gap = threading.Event()
    real_lock = service._lock

    class SlowLock:  # pauses between the database write and remembering the answer
        def __enter__(self):
            if threading.current_thread().name == "decider":
                gap.set()
                time.sleep(0.3)
            return real_lock.__enter__()

        def __exit__(self, *exc):
            return real_lock.__exit__(*exc)

    service._lock = SlowLock()
    decider = threading.Thread(target=lambda: service.decide(approval.id, True, actor="me", channel="desktop"),
                               name="decider")
    decider.start()
    gap.wait(5)
    done = service.wait(approval.id, poll=0.01)
    decider.join(5)
    assert done.status == "approved" and done.decided_by == "me"
    with ctx.db.connection() as conn:
        assert not conn.execute("SELECT 1 FROM audit_logs WHERE action = 'approval.tampered'").fetchall()
