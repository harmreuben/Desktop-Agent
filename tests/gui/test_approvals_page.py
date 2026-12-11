"""Approvals page and the window coming forward when a request arrives."""

from deskagent.app.main_window import MainWindow
from deskagent.app.pages.approvals import ApprovalsPage
from deskagent.approvals.service import ApprovalService


class EngineStub:
    def __init__(self, ctx):
        self.approvals = ApprovalService(ctx)
        self.paused = False
        self.emergency_stopped = False
        self.pause_reason = None
        self.current_task = None
        self.running = True

    def wake(self):
        pass


def test_page_without_service(qapp, ctx, yes):
    page = ApprovalsPage(ctx, yes)
    assert not page.approve_btn.isEnabled() and "where the agent runs" in page.msg.text()


def test_approve_and_reject_from_the_page(qapp, ctx, yes):
    service = ApprovalService(ctx)
    task = ctx.tasks.create_task("t", "desktop")
    a = service.request(task.id, "destructive", "Delete old.pdf")
    b = service.request(task.id, "external", "Send the report")
    page = ApprovalsPage(ctx, yes, service)
    assert page.pending.rowCount() == 2 and page.approve_btn.isEnabled()
    page.answer(True)
    assert page.msg.tone == "warning"  # two waiting: choose one
    page.pending.selectRow(0)
    assert "Delete old.pdf" in page.details.toPlainText()
    page.answer(True)
    assert service.get(a.id).status == "approved" and service.get(a.id).channel == "desktop"
    page.answer(False)  # only one left: answered without selecting
    assert service.get(b.id).status == "rejected"
    assert page.pending.rowCount() == 0 and page.history.rowCount() == 2


def test_confirm_dialog_for_money(qapp, ctx):
    service = ApprovalService(ctx)
    pay = service.request(ctx.tasks.create_task("t", "desktop").id, "financial", "Pay KES 500")
    page = ApprovalsPage(ctx, lambda *_: False, service)  # you click "No" in the "Are you sure?" box
    page.answer(True)
    assert service.get(pay.id).status == "pending"


def test_window_comes_forward_on_request(qapp, ctx, yes, tmp_path):
    engine = EngineStub(ctx)
    window = MainWindow(ctx, confirm=yes, startup_dir=tmp_path / "Startup", engine=engine)
    try:
        engine.approvals.request(ctx.tasks.create_task("t", "desktop").id, "external", "Send it")
        qapp.processEvents()
        assert window.current_key() == "approvals"
        row = [k for k, _ in __import__("deskagent.app.main_window", fromlist=["PAGES"]).PAGES].index("approvals")
        assert window.nav.item(row).text() == "Approvals (1)"
        engine.approvals.decide(engine.approvals.pending()[0].id, False, actor="me", channel="desktop")
        qapp.processEvents()
        assert window.nav.item(row).text() == "Approvals"
    finally:
        window.timer.stop()
        window.close()
