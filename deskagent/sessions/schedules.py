"""Scheduled jobs (4.1): tasks that start by themselves at times you set, from Telegram.

OFF until you switch them on (/schedule on): your rule is that nothing starts unless you start it, so a schedule
you add does nothing until then. Times are this PC's local time, and only while DeskAgent is open; a time missed
while the PC was off is not made up later.

    /schedule add daily 07:30 Check my Downloads folder and list new files
    /schedule add every monday 08:00 Build this week's sales report in Excel
    /schedule add weekdays 17:45 Tidy the desktop
    /schedule add once 2026-12-20 09:00 Remind me (agent.reply) to pay rent
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta

ON_KEY = "schedules.enabled"
ITEMS_KEY = "schedules.items"
WINDOW_MINUTES = 10  # a job runs if DeskAgent notices it within this long after its time
MAX_ITEMS = 30
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


@dataclass(frozen=True)
class When:
    kind: str                 # daily | weekly | weekdays | once
    hour: int
    minute: int
    weekday: int | None = None  # 0 = Monday
    date: str | None = None     # YYYY-MM-DD for "once"

    def describe(self) -> str:
        clock = f"{self.hour:02d}:{self.minute:02d}"
        if self.kind == "daily":
            return f"every day at {clock}"
        if self.kind == "weekdays":
            return f"Monday to Friday at {clock}"
        if self.kind == "weekly":
            return f"every {DAYS[self.weekday].capitalize()} at {clock}"
        return f"once, on {self.date} at {clock}"

    def occurrence(self, now: datetime) -> datetime | None:
        """The most recent time this was due, at or before ``now`` (None if never yet)."""
        today = now.replace(hour=self.hour, minute=self.minute, second=0, microsecond=0)
        if self.kind == "once":
            when = datetime.strptime(f"{self.date} {self.hour:02d}:{self.minute:02d}", "%Y-%m-%d %H:%M")
            return when if when <= now else None
        for back in range(0, 8):
            candidate = today - timedelta(days=back)
            if candidate > now:
                continue
            if self.kind == "daily" or (self.kind == "weekdays" and candidate.weekday() < 5) or \
                    (self.kind == "weekly" and candidate.weekday() == self.weekday):
                return candidate
        return None


def parse(text: str) -> tuple[When, str]:
    """'every monday 08:00 Build the report' → (When, 'Build the report'). Raises ValueError with a hint."""
    words = (text or "").strip().split()
    lowered = [w.lower() for w in words]
    hint = ("Write it like: daily 07:30 <task>, every monday 08:00 <task>, weekdays 17:45 <task>, or once "
            "2026-12-20 09:00 <task>.")
    try:
        if lowered[:1] == ["every"] and len(lowered) > 1:
            lowered, words = lowered[1:], words[1:]
            if lowered[0] == "day":
                lowered[0] = "daily"
        kind, used, weekday, date = None, 1, None, None
        if lowered[0] in ("daily", "weekdays"):
            kind = lowered[0]
        elif lowered[0] in DAYS or lowered[0][:3] in [d[:3] for d in DAYS]:
            kind, weekday = "weekly", [d[:3] for d in DAYS].index(lowered[0][:3])
        elif lowered[0] == "once" or re.fullmatch(r"\d{4}-\d{2}-\d{2}", lowered[0]):
            kind = "once"
            if lowered[0] == "once":
                used = 2
                date = lowered[1]
            else:
                date = lowered[0]
            datetime.strptime(date, "%Y-%m-%d")
        if kind is None:
            raise ValueError(hint)
        clock = lowered[used]
        match = re.fullmatch(r"(\d{1,2})[:.](\d{2})", clock)
        if not match or int(match.group(1)) > 23 or int(match.group(2)) > 59:
            raise ValueError(f"“{clock}” is not a time like 08:00. {hint}")
        task = " ".join(words[used + 1:]).strip()
        if not task:
            raise ValueError(f"Say what to do after the time. {hint}")
        return When(kind, int(match.group(1)), int(match.group(2)), weekday, date), task
    except (IndexError, ValueError) as exc:
        message = str(exc)
        raise ValueError(message if message.startswith(("“", "Say", "Write")) else hint) from None


def due(item: dict, now: datetime) -> bool:
    """Run now? Its latest due time is within the window and it has not run for that time yet."""
    try:
        when, _ = parse(f"{item['when']} x")
    except (KeyError, ValueError):
        return False
    occurrence = when.occurrence(now)
    if occurrence is None or now - occurrence > timedelta(minutes=WINDOW_MINUTES):
        return False
    last = item.get("last_run")
    return not last or datetime.fromisoformat(last) < occurrence


def when_text(when: When) -> str:
    """The stored form, which parse() reads back."""
    clock = f"{when.hour:02d}:{when.minute:02d}"
    if when.kind == "weekly":
        return f"every {DAYS[when.weekday]} {clock}"
    if when.kind == "once":
        return f"once {when.date} {clock}"
    return f"{when.kind} {clock}"
