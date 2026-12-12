"""4.1: both PCs in one Telegram group, and scheduled jobs that start only when switched on."""

import time
from datetime import datetime

import httpx
import pytest

from deskagent.database.telegram_repository import TelegramUserRepository
from deskagent.sessions import schedules as sch
from deskagent.telegram.api import TelegramAPI
from deskagent.telegram.bot import TelegramBot
from tests.integration.test_telegram import ME, STRANGER, TOKEN, FakeTelegram, StubEngine

GROUP = -100123


def group_message(text, user=ME, reply_to_bot=None):
    msg = {"message_id": 7, "date": int(time.time()), "text": text,
           "from": {"id": user, "first_name": "Johnson", "is_bot": False},
           "chat": {"id": GROUP, "type": "supergroup"}}
    if reply_to_bot:
        msg["reply_to_message"] = {"message_id": 3, "from": {"id": reply_to_bot, "is_bot": True}}
    return {"update_id": 2, "message": msg}


@pytest.fixture
def fake():
    return FakeTelegram()


@pytest.fixture
def bot(ctx, fake):
    TelegramUserRepository(ctx.db).add(ME, "Johnson")
    bot = TelegramBot(ctx, TelegramAPI(TOKEN, transport=httpx.MockTransport(fake), redactor=ctx.redactor),
                      StubEngine(), background=False)
    bot.check()  # learns its own id (1) and name (desk_test_bot)
    ctx.preferences.set("telegram.pc_name", "pc2", "test")
    return bot


def test_a_group_is_used_only_after_usehere(bot, fake, ctx):
    bot.handle_update(group_message("/pc2 list my files"))
    assert ctx.tasks.list_tasks() == [] and fake.texts(GROUP) == []
    bot.handle_update(group_message("/usehere"))
    assert "[pc2] This PC (pc2) now works in this group" in fake.texts(GROUP)[-1]
    bot.handle_update(group_message("/pc2 list my files"))
    task = ctx.tasks.list_tasks()[0]
    assert task.instruction == "list my files" and fake.texts(GROUP)[-1].startswith(f"[pc2] Task #{task.id}")


def test_messages_for_the_other_pc_are_left_alone(bot, fake, ctx):
    bot.handle_update(group_message("/usehere"))
    for text in ("/pc1 tidy the desktop", "tidy the desktop", "pc1: do it"):
        bot.handle_update(group_message(text))
    assert ctx.tasks.list_tasks() == []
    bot.handle_update(group_message("thanks, now save it", reply_to_bot=1))  # a reply to this PC's message
    bot.handle_update(group_message("/all /status"))
    bot.handle_update(group_message("/pcs"))
    assert len(ctx.tasks.list_tasks()) == 1 and fake.texts(GROUP)[-1].startswith("[pc2] pc2: free")


def test_strangers_in_the_group_get_nothing(bot, fake, ctx):
    bot.handle_update(group_message("/usehere"))
    count = len(fake.texts(GROUP))
    bot.handle_update(group_message("/pc2 delete everything", user=STRANGER))
    assert ctx.tasks.list_tasks() == [] and len(fake.texts(GROUP)) == count


def test_the_pc_can_be_renamed(bot, fake, ctx):
    from tests.integration.test_telegram import message

    bot.handle_update(message("/pcname PC-1"))
    assert ctx.preferences.get("telegram.pc_name") == "pc1" and "/pc1" in fake.texts()[-1]


# ───────────── scheduled jobs ─────────────
def test_schedule_times_are_read_and_due_once():
    when, task = sch.parse("every monday 08:00 Build the weekly report")
    assert (when.kind, when.weekday, when.hour, task) == ("weekly", 0, 8, "Build the weekly report")
    assert sch.parse("weekdays 17:45 tidy")[0].kind == "weekdays"
    assert sch.parse("once 2026-12-20 09:00 pay rent")[0].date == "2026-12-20"
    with pytest.raises(ValueError, match="like"):
        sch.parse("sometime soon do it")
    item = {"when": "every monday 08:00", "text": "x", "last_run": None}
    monday = datetime(2026, 12, 14, 8, 3)
    assert sch.due(item, monday) and not sch.due(item, datetime(2026, 12, 14, 8, 30))  # missed: not made up
    item["last_run"] = monday.isoformat()
    assert not sch.due(item, datetime(2026, 12, 14, 8, 5))  # already ran for this time
    assert not sch.due(item, datetime(2026, 12, 15, 8, 2))  # Tuesday


def test_scheduled_jobs_start_only_when_switched_on(bot, fake, ctx):
    from tests.integration.test_telegram import message

    bot.handle_update(message("/schedule add daily 07:30 Check my Downloads folder"))
    assert "Scheduled jobs are OFF" in fake.texts()[-1]
    morning = datetime.now().replace(hour=7, minute=32, second=0, microsecond=0)
    assert bot.run_due_schedules(morning) == []  # off: nothing starts by itself
    bot.handle_update(message("/schedule on"))
    started = bot.run_due_schedules(morning)
    assert len(started) == 1 and ctx.tasks.get(started[0]).instruction == "Check my Downloads folder"
    assert "⏰ Scheduled job 1 started" in fake.texts()[-1]
    assert bot.run_due_schedules(morning) == []  # not twice
    bot.handle_update(message("/schedule remove 1"))
    assert ctx.preferences.get(sch.ITEMS_KEY) == []
