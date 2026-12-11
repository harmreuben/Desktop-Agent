"""Work sessions and Memory pages."""

from deskagent.app.pages.memory import MemoryPage
from deskagent.app.pages.sessions import SessionsPage
from deskagent.memory.store import MemoryStore
from deskagent.sessions.manager import SessionManager
from tests.integration.test_memory_and_sessions import Clock, FakeEngine


def test_sessions_page_without_manager(qapp, ctx):
    page = SessionsPage(ctx)
    assert "only in the DeskAgent app" in page.status.text() and not page.start_btn.isEnabled()


def test_sessions_page_start_break_stop(qapp, ctx):
    clock, engine = Clock(), FakeEngine()
    manager = SessionManager(ctx, engine, clock=clock)
    page = SessionsPage(ctx, manager)
    assert "No session running" in page.status.text()
    page.total.setValue(120)
    page.work.setValue(30)
    page.rest.setValue(10)
    page.start_session()
    assert page.msg.tone == "success" and "working" in page.status.text()
    assert page.timeline.rowCount() == 6 and not page.start_btn.isEnabled()
    page.break_minutes.setValue(5)
    page.take_break()
    assert engine.paused and page.end_break_btn.isEnabled() and "safe break" in page.status.text().lower()
    page.end_break()
    assert not engine.paused
    page.stop_session()
    assert "Session report" in page.report.toPlainText() and page.history.rowCount() == 1
    page.hours.setChecked(True)
    page.hours_from.setText("8am")
    page.start_session()
    assert page.msg.tone == "danger" and "HH:MM" in page.msg.text()


def test_memory_page_add_edit_search_delete(qapp, ctx, yes):
    page = MemoryPage(ctx, yes)
    page.content.setPlainText("Reports go to my manager Wanjiru")
    page.save()
    assert page.msg.tone == "success" and page.table.rowCount() == 1
    page.table.selectRow(0)
    assert page.editing is not None and "Wanjiru" in page.content.toPlainText()
    page.content.setPlainText("Reports go to my manager Wanjiru every Friday")
    page.save()
    assert "Friday" in MemoryStore(ctx.db).list()[0].content
    page.scope.setCurrentIndex(page.scope.findData("project"))
    page.content.setPlainText("Uses pytest")
    page.save()
    assert page.msg.tone == "warning"  # project memories need a project
    page.project.setText("calc")
    page.save()
    page.search.setText("pytest")
    assert page.table.rowCount() == 1
    page.search.setText("")
    page.content.setPlainText("password is hunter2 sk-abcdefghijklmnopqrstuvwxyz1234")
    page.scope.setCurrentIndex(0)
    page.save()
    assert page.msg.tone == "danger"
    page.table.selectRow(0)
    page.delete_selected()
    assert page.table.rowCount() == 1
