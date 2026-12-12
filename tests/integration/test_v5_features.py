"""4.2 and 5.0: lessons from earlier jobs, voice notes into tasks, email from Gmail after a yes."""

import time

import httpx
import pytest

from deskagent.core.errors import ApprovalRequired, EnvironmentProblem, PermissionDenied
from tests.integration.test_engine_and_api import home, make_engine  # noqa: F401
from tests.integration.test_screen_mode import plan
from tests.integration.test_tools_and_planner import ScriptedLLM


# ───────────── lessons ─────────────
def test_what_fixed_a_problem_is_remembered_and_offered_next_time(ctx, home):  # noqa: F811
    (home / "Documents" / "notes.txt").write_text("hi")
    llm = ScriptedLLM(plan(("Read the notes", "files.read_text", {"path": "Documents/note.txt"})),
                      plan(("Read notes.txt (the real name)", "files.read_text", {"path": "Documents/notes.txt"})),
                      "Read.")
    make_engine(ctx, home, llm).run_task(ctx.tasks.create_task("read my notes", "desktop").id)
    lessons = ctx.preferences.get("agent.lessons")
    assert lessons and lessons[0]["tool"] == "files.read_text" and "notes.txt (the real name)" in lessons[0]["fix"]
    later = ScriptedLLM(plan(("List", "files.list_dir", {"path": "Documents"})), "Listed.")
    make_engine(ctx, home, later).run_task(ctx.tasks.create_task("list my documents", "desktop").id)
    assert "Lessons from earlier jobs on this PC" in later.calls[0][1].content


# ───────────── voice notes ─────────────
def test_voice_notes_need_gemini(ctx):
    from deskagent.ai import voice

    with pytest.raises(EnvironmentProblem, match="Gemini"):
        voice.gemini_client(ctx)


def test_the_gemini_request_carries_the_sound():
    from deskagent.ai.adapters import _gemini_parts
    from deskagent.ai.base import ChatMessage

    parts = _gemini_parts(ChatMessage("user", "Write it out", audio=((b"OggS", "audio/ogg"),)))
    assert parts[0]["inline_data"]["mime_type"] == "audio/ogg" and parts[-1] == {"text": "Write it out"}


def test_a_voice_note_becomes_a_task_after_showing_what_was_heard(ctx, monkeypatch):
    from deskagent.ai import voice
    from deskagent.database.telegram_repository import TelegramUserRepository
    from deskagent.telegram.api import TelegramAPI
    from deskagent.telegram.bot import TelegramBot
    from tests.integration.test_telegram import ME, TOKEN, FakeTelegram, StubEngine

    fake = FakeTelegram()
    fake.files["v1"] = b"OggS-sound"
    TelegramUserRepository(ctx.db).add(ME, "Johnson")
    bot = TelegramBot(ctx, TelegramAPI(TOKEN, transport=httpx.MockTransport(fake), redactor=ctx.redactor),
                      StubEngine(), background=False)
    heard = []
    monkeypatch.setattr(voice, "transcribe", lambda c, sound, mime="audio/ogg", **k: heard.append((sound, mime))
                        or "Open Excel and make a budget for December")
    update = {"update_id": 9, "message": {"message_id": 4, "date": int(time.time()),
                                          "from": {"id": ME, "first_name": "Johnson", "is_bot": False},
                                          "chat": {"id": ME, "type": "private"},
                                          "voice": {"file_id": "v1", "duration": 6, "mime_type": "audio/ogg"}}}
    bot.handle_update(update)
    assert heard == [(b"OggS-sound", "audio/ogg")]
    assert any("🎙 I heard: “Open Excel and make a budget for December”" in t for t in fake.texts())
    task = ctx.tasks.list_tasks()[0]
    assert task.instruction == "Open Excel and make a budget for December"
    assert not list((ctx.settings.resolved_data_dir / "voice").glob("*"))  # the sound is not kept


# ───────────── email ─────────────
def _email_ctx(home, tmp_path, desktop=None, approved=False):
    from tests.integration.test_v3_features import _tool_ctx

    ctx = _tool_ctx(home, tmp_path, desktop=desktop, approved=approved)
    ctx.visible_pointer = True
    return ctx


def test_email_asks_first_showing_who_and_what(home, tmp_path):  # noqa: F811
    from deskagent.tools.visible_email import SendEmail

    tool = SendEmail()
    args = tool.parse_args({"to": ["dana@example.com"], "subject": "Ledger ready", "body": "Hi Dana,\nIt is done."})
    with pytest.raises(ApprovalRequired) as asked:
        tool.run(args, _email_ctx(home, tmp_path))
    assert "dana@example.com" in asked.value.summary and "Ledger ready" in asked.value.summary
    assert asked.value.action_type == "external"
    with pytest.raises(PermissionDenied, match="Not an email address"):
        tool.run(tool.parse_args({"to": ["not-an-address"], "subject": "x", "body": "y"}), _email_ctx(home, tmp_path))


def test_the_compose_address_carries_the_email(home, tmp_path):  # noqa: F811
    from deskagent.tools.visible_email import SendEmail, compose_url

    args = SendEmail().parse_args({"to": ["a@b.co"], "subject": "Hi & bye", "body": "Line 1\nLine 2"})
    url = compose_url(args)
    assert url.startswith("https://mail.google.com/mail/?view=cm&fs=1&to=a@b.co")
    assert "su=Hi%20%26%20bye" in url and "body=Line%201%0ALine%202" in url


def test_after_the_yes_gmail_is_opened_on_screen_and_sent(home, tmp_path):  # noqa: F811
    from deskagent.tools.visible_email import SendEmail
    from tests.fakes import FakeDesktop

    fake = FakeDesktop()
    fake.add_window("Inbox - Gmail - Google Chrome", "chrome.exe")
    tool = SendEmail()
    args = tool.parse_args({"to": ["dana@example.com"], "subject": "Ledger", "body": "Done."})
    result = tool.run(args, _email_ctx(home, tmp_path, desktop=fake, approved=True))
    typed = "".join(entry[1] for entry in fake.log if entry[0] == "type")
    assert "mail.google.com/mail/?view=cm" in typed and ("press", ("ctrl", "enter")) in fake.log
    assert result.ok and "Pressed Send in Gmail" in result.observation


def test_email_without_screen_mode_is_refused_after_the_yes(home, tmp_path):  # noqa: F811
    from deskagent.tools.visible_email import SendEmail

    ctx = _email_ctx(home, tmp_path, approved=True)
    ctx.visible_pointer = False
    with pytest.raises(EnvironmentProblem, match="Screen mode"):
        SendEmail().run(SendEmail().parse_args({"to": ["a@b.co"], "subject": "s", "body": "b"}), ctx)


# ───────────── 3.2: Excel on screen ─────────────
def _excel(home, tmp_path):
    from tests.fakes import FakeDesktop

    fake = FakeDesktop()
    fake.add_window("Book1 - Excel", "excel.exe")
    return fake, _email_ctx(home, tmp_path, desktop=fake)


@pytest.mark.parametrize("action,expected", [
    ("freeze_top_row", ("type", "wfr")), ("filter", ("press", ("ctrl", "shift", "l"))),
    ("sort_ascending", ("type", "asa")), ("currency_format", ("press", ("ctrl", "shift", "4"))),
    ("autosum", ("press", ("alt", "="))), ("new_sheet", ("press", ("shift", "f11"))),
])
def test_more_excel_jobs_use_excels_own_keys(home, tmp_path, action, expected):  # noqa: F811
    from deskagent.tools.visible_code import ExcelAction

    fake, ctx = _excel(home, tmp_path)
    tool = ExcelAction()
    result = tool.run(tool.parse_args({"cells": "A1:D9", "action": action}), ctx)
    typed = "".join(e[1] for e in fake.log if e[0] == "type")
    pressed = [e[1] for e in fake.log if e[0] == "press"]
    kind, what = expected
    assert result.ok and (typed.endswith(what) and ("alt",) in pressed if kind == "type" else what in pressed)


def test_a_sheet_is_renamed_and_bad_names_are_refused(home, tmp_path):  # noqa: F811
    from deskagent.tools.visible_code import ExcelAction

    fake, ctx = _excel(home, tmp_path)
    tool = ExcelAction()
    tool.run(tool.parse_args({"cells": "A1", "action": "rename_sheet", "text": "Summary"}), ctx)
    assert "".join(e[1] for e in fake.log if e[0] == "type").endswith("A1horSummary")
    with pytest.raises(EnvironmentProblem):
        tool.run(tool.parse_args({"cells": "A1", "action": "rename_sheet", "text": "a/b"}), ctx)
