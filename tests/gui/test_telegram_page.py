"""Telegram page: start/stop the bot, test the token, auto-start setting."""

import time

import httpx

from deskagent.app.pages.telegram import TelegramPage
from deskagent.database.telegram_repository import TelegramUserRepository
from deskagent.security.secrets import KnownSecret
from deskagent.telegram.service import TelegramService
from tests.integration.test_telegram import ME, TOKEN, FakeTelegram


def _wait(predicate, seconds=5):
    deadline = time.time() + seconds
    while not predicate() and time.time() < deadline:
        time.sleep(0.05)
    return predicate()


def test_page_without_service_explains(qapp, ctx, yes):
    page = TelegramPage(ctx, yes)
    assert "only in the DeskAgent app" in page.gateway_status.text() and not page.run_btn.isEnabled()


def test_start_test_stop_and_autostart(qapp, ctx, yes):
    service = TelegramService(ctx, transport=httpx.MockTransport(FakeTelegram()))
    page = TelegramPage(ctx, yes, service)
    page.toggle_bot()
    assert "No Telegram bot token" in page.gateway_status.text() and page.gateway_status.tone == "danger"

    ctx.secrets.set(KnownSecret.TELEGRAM_BOT_TOKEN, TOKEN)
    TelegramUserRepository(ctx.db).add(ME)
    page.test_bot()
    assert "@desk_test_bot" in page.gateway_status.text() and page.gateway_status.tone == "success"

    page.toggle_bot()
    assert _wait(lambda: service.status().startswith("running"))
    page.refresh()
    assert page.run_btn.text() == "Stop bot" and "running as @desk_test_bot" in page.gateway_status.text()
    page.toggle_bot()
    assert not service.running and page.run_btn.text() == "Start bot"

    page.autostart.setChecked(True)
    assert ctx.preferences.get("telegram.enabled") is True and _wait(lambda: service.running)
    page.remove_token()
    assert not service.running
    page.autostart.setChecked(False)
    assert ctx.preferences.get("telegram.enabled") is False
