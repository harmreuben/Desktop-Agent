"""6.0–16.0 (Windows): click by description, WhatsApp after a yes, recipes, watching the screen from the phone."""

import time

import httpx
import pytest

from deskagent.core.errors import ApprovalRequired, EnvironmentProblem, PermissionDenied
from tests.integration.test_engine_and_api import home  # noqa: F401


def _ctx(home, tmp_path, desktop=None, approved=False):  # noqa: F811
    from tests.integration.test_v3_features import _tool_ctx

    ctx = _tool_ctx(home, tmp_path, desktop=desktop, approved=approved)
    ctx.visible_pointer = True
    return ctx


# ───────────── 7.0: click by description ─────────────
def test_click_by_description_clicks_where_the_picture_shows_it(home, tmp_path):  # noqa: F811
    from deskagent.tools.visible_vision import ClickDescribed
    from tests.fakes import FakeDesktop

    fake = FakeDesktop()
    fake.add_window("main.py - nyumba - Visual Studio Code", "code.exe")
    ctx = _ctx(home, tmp_path, desktop=fake)
    asked = []
    ctx.vision = lambda jpeg, q: asked.append((jpeg, q)) or '{"found": true, "x": 30, "y": 120, "seen": "files icon"}'
    tool = ClickDescribed()
    result = tool.run(tool.parse_args({"window_title": "Visual Studio Code", "what": "the Explorer icon"}), ctx)
    assert result.ok and "(30, 120)" in result.observation and "files icon" in result.observation
    assert asked[0][0][:2] == b"\xff\xd8" and "the Explorer icon" in asked[0][1]  # a JPEG and the description
    assert any(entry[0] == "click" for entry in fake.log)


def test_click_by_description_refuses_a_spot_outside_the_window(home, tmp_path):  # noqa: F811
    from deskagent.tools.visible_vision import ClickDescribed
    from tests.fakes import FakeDesktop

    fake = FakeDesktop()
    fake.add_window("Book1 - Excel", "excel.exe")
    ctx = _ctx(home, tmp_path, desktop=fake)
    ctx.vision = lambda jpeg, q: '{"found": true, "x": 99999, "y": 5}'
    tool = ClickDescribed()
    with pytest.raises(EnvironmentProblem, match="outside"):
        tool.run(tool.parse_args({"window_title": "Excel", "what": "cell A1"}), ctx)
    assert not any(entry[0] == "click" for entry in fake.log)


def test_click_by_description_says_when_it_is_not_there_or_cannot_see(home, tmp_path):  # noqa: F811
    from deskagent.tools.visible_vision import ClickDescribed
    from tests.fakes import FakeDesktop

    fake = FakeDesktop()
    fake.add_window("Book1 - Excel", "excel.exe")
    ctx = _ctx(home, tmp_path, desktop=fake)
    tool = ClickDescribed()
    args = tool.parse_args({"window_title": "Excel", "what": "the green Share button"})
    with pytest.raises(EnvironmentProblem, match="cannot"):
        tool.run(args, ctx)                                   # no AI that sees pictures
    ctx.vision = lambda jpeg, q: '{"found": false, "seen": "a ribbon with no Share button"}'
    with pytest.raises(EnvironmentProblem, match="was not found.*no Share button"):
        tool.run(args, ctx)


# ───────────── 8.0: WhatsApp ─────────────
def test_whatsapp_asks_first_showing_the_number_and_message(home, tmp_path):  # noqa: F811
    from deskagent.tools.visible_email import SendWhatsApp, whatsapp_url

    tool = SendWhatsApp()
    args = tool.parse_args({"phone": "+254 712 345 678", "text": "Rent for December is ready & paid."})
    with pytest.raises(ApprovalRequired) as asked:
        tool.run(args, _ctx(home, tmp_path))
    assert "+254 712 345 678" in asked.value.summary and "Rent for December" in asked.value.summary
    assert asked.value.action_type == "external"
    assert whatsapp_url(args) == ("https://web.whatsapp.com/send?phone=254712345678&text=Rent%20for%20December%20"
                                  "is%20ready%20%26%20paid.")
    with pytest.raises(PermissionDenied, match="international"):
        tool.run(tool.parse_args({"phone": "call me", "text": "x"}), _ctx(home, tmp_path))


def test_after_the_yes_whatsapp_web_is_opened_and_enter_sends(home, tmp_path, monkeypatch):  # noqa: F811
    from deskagent.computer import ocr
    from deskagent.tools.visible_email import SendWhatsApp
    from tests.fakes import FakeDesktop

    monkeypatch.setattr(ocr, "read_lines", lambda image: [])
    fake = FakeDesktop()
    fake.add_window("WhatsApp - Google Chrome", "chrome.exe")
    tool = SendWhatsApp()
    result = tool.run(tool.parse_args({"phone": "+254712345678", "text": "Hello"}),
                      _ctx(home, tmp_path, desktop=fake, approved=True))
    typed = "".join(entry[1] for entry in fake.log if entry[0] == "type")
    assert "web.whatsapp.com/send?phone=254712345678" in typed and ("press", ("enter",)) in fake.log
    assert result.ok


def test_whatsapp_not_linked_is_reported_and_nothing_is_sent(home, tmp_path, monkeypatch):  # noqa: F811
    from types import SimpleNamespace

    from deskagent.computer import ocr
    from deskagent.tools.visible_email import SendWhatsApp
    from tests.fakes import FakeDesktop

    monkeypatch.setattr(ocr, "read_lines", lambda image: [SimpleNamespace(text="Use WhatsApp on your computer")])
    fake = FakeDesktop()
    fake.add_window("WhatsApp - Google Chrome", "chrome.exe")
    tool = SendWhatsApp()
    with pytest.raises(EnvironmentProblem, match="not linked"):
        tool.run(tool.parse_args({"phone": "+254712345678", "text": "Hello"}),
                 _ctx(home, tmp_path, desktop=fake, approved=True))
    sends = [entry for entry in fake.log if entry == ("press", ("enter",))]
    assert len(sends) <= 1  # only the Enter that opened the address; Send was not pressed


# ───────────── Telegram: /recipe and /watch ─────────────
def _bot(ctx):
    from deskagent.database.telegram_repository import TelegramUserRepository
    from deskagent.telegram.api import TelegramAPI
    from deskagent.telegram.bot import TelegramBot
    from tests.integration.test_telegram import ME, TOKEN, FakeTelegram, StubEngine

    fake = FakeTelegram()
    TelegramUserRepository(ctx.db).add(ME, "Johnson", can_approve=True)
    bot = TelegramBot(ctx, TelegramAPI(TOKEN, transport=httpx.MockTransport(fake), redactor=ctx.redactor),
                      StubEngine(), background=False)
    return bot, fake, ME


_ids = iter(range(100, 10_000))


def _say(bot, me, text):
    n = next(_ids)
    bot.handle_update({"update_id": n, "message": {
        "message_id": n, "date": int(time.time()), "text": text,
        "from": {"id": me, "first_name": "Johnson", "is_bot": False}, "chat": {"id": me, "type": "private"},
        "entities": [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}]
        if text.startswith("/") else []}})


def test_a_recipe_is_saved_listed_run_and_removed(ctx):
    bot, fake, me = _bot(ctx)
    _say(bot, me, "/recipe save rent-report Open Excel and total the rent for this month by unit")
    assert any("Saved the recipe “rent-report”" in t for t in fake.texts())
    _say(bot, me, "/recipes")
    assert any("rent-report: Open Excel and total the rent" in t for t in fake.texts())
    _say(bot, me, "/recipe rent-report December only")
    task = ctx.tasks.list_tasks()[0]
    assert task.instruction.startswith("Open Excel and total the rent for this month by unit")
    assert task.instruction.endswith("For this run: December only")
    _say(bot, me, "/recipe remove rent-report")
    assert ctx.preferences.get("telegram.recipes") == {}
    _say(bot, me, "/recipe save bad! x")
    assert any("letters, digits and dashes" in t for t in fake.texts())


def test_watch_sends_pictures_for_a_while_and_stops_when_asked(ctx, tmp_path, monkeypatch):
    bot, fake, me = _bot(ctx)
    shot = tmp_path / "s.png"
    shot.write_bytes(b"\x89PNG")
    monkeypatch.setattr(bot, "_grab_screen", lambda source: shot)
    sent = []
    monkeypatch.setattr(bot, "send_file", lambda chat, path, caption, *a, **k: sent.append(caption))
    bot.watch_every = 0.05
    _say(bot, me, "/watch 1")
    deadline = time.time() + 5
    while len(sent) < 3 and time.time() < deadline:
        time.sleep(0.05)
    assert len(sent) >= 3 and sent[0].startswith("Screen 1")
    _say(bot, me, "/watch off")
    time.sleep(0.2)
    count = len(sent)
    time.sleep(0.3)
    assert len(sent) == count                                  # it stopped
    assert any("Stopped watching" in t for t in fake.texts())
