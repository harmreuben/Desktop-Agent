"""Authorised Telegram accounts. Only these numeric IDs may control the agent."""

from __future__ import annotations

from dataclasses import dataclass

from deskagent.database.connection import Database


@dataclass(frozen=True)
class TelegramUser:
    id: int
    telegram_user_id: int
    display_name: str | None
    is_authorised: bool
    can_approve: bool
    last_seen_at: str | None


def parse_telegram_id(value: str | int) -> int:
    text = str(value).strip()
    if not text.isdigit():
        raise ValueError("A Telegram user ID is a number, e.g. 123456789 (get it from @userinfobot).")
    number = int(text)
    if not 1 <= number < 10**13:
        raise ValueError("That does not look like a Telegram user ID.")
    return number


class TelegramUserRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def list(self) -> list[TelegramUser]:
        with self._db.connection() as conn:
            rows = conn.execute("SELECT * FROM telegram_users ORDER BY id").fetchall()
        return [TelegramUser(r["id"], r["telegram_user_id"], r["display_name"],
                             bool(r["is_authorised"]), bool(r["can_approve"]), r["last_seen_at"])
                for r in rows]

    def authorised_ids(self) -> set[int]:
        with self._db.connection() as conn:
            rows = conn.execute(
                "SELECT telegram_user_id FROM telegram_users WHERE is_authorised = 1").fetchall()
        return {r["telegram_user_id"] for r in rows}

    def add(self, telegram_user_id: str | int, display_name: str | None = None,
            can_approve: bool = True) -> int:
        tid = parse_telegram_id(telegram_user_id)
        name = (display_name or "").strip()[:60] or None
        with self._db.connection() as conn:
            if conn.execute("SELECT 1 FROM telegram_users WHERE telegram_user_id = ?",
                            (tid,)).fetchone():
                raise ValueError(f"Telegram ID {tid} is already on the list.")
            cur = conn.execute(
                "INSERT INTO telegram_users (telegram_user_id, display_name, is_authorised, "
                "can_approve) VALUES (?, ?, 1, ?)", (tid, name, int(can_approve)),
            )
        return int(cur.lastrowid)

    def set_flags(self, row_id: int, *, is_authorised: bool, can_approve: bool) -> None:
        with self._db.connection() as conn:
            cur = conn.execute(
                "UPDATE telegram_users SET is_authorised = ?, can_approve = ? WHERE id = ?",
                (int(is_authorised), int(can_approve and is_authorised), row_id),
            )
        if cur.rowcount == 0:
            raise LookupError(f"Telegram user {row_id} does not exist.")

    def remove(self, row_id: int) -> bool:
        with self._db.connection() as conn:
            cur = conn.execute("DELETE FROM telegram_users WHERE id = ?", (row_id,))
        return cur.rowcount > 0

    # ── lookups and the message log ──
    def by_telegram_id(self, telegram_user_id: int) -> TelegramUser | None:
        with self._db.connection() as conn:
            r = conn.execute("SELECT * FROM telegram_users WHERE telegram_user_id = ?",
                             (telegram_user_id,)).fetchone()
        if r is None:
            return None
        return TelegramUser(r["id"], r["telegram_user_id"], r["display_name"], bool(r["is_authorised"]),
                            bool(r["can_approve"]), r["last_seen_at"])

    def touch(self, row_id: int, username: str | None = None) -> None:
        with self._db.connection() as conn:
            conn.execute("UPDATE telegram_users SET last_seen_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), "
                         "username = COALESCE(?, username) WHERE id = ?", (username, row_id))

    def log_message(self, *, telegram_user_id: int, chat_id: int | None, direction: str, message_type: str,
                    content: str | None, authorised: bool, user_ref: int | None = None,
                    task_id: int | None = None) -> int:
        with self._db.connection() as conn:
            cur = conn.execute(
                "INSERT INTO telegram_messages (telegram_user_id, telegram_user_ref, chat_id, direction, "
                "message_type, content, task_id, was_authorised) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (telegram_user_id, user_ref, chat_id, direction, message_type,
                 (content or "")[:2000] or None, task_id, int(authorised)))
        return int(cur.lastrowid)

    def chat_for_task(self, task_id: int) -> tuple[int, int] | None:
        """(chat_id, telegram_user_id) of the authorised message that started a task."""
        current = task_id
        with self._db.connection() as conn:
            for _ in range(100):  # follow-up milestones report to the chat that started the job
                r = conn.execute(
                    "SELECT chat_id, telegram_user_id FROM telegram_messages WHERE task_id = ? AND direction = "
                    "'inbound' AND was_authorised = 1 AND chat_id IS NOT NULL ORDER BY id LIMIT 1",
                    (current,)).fetchone()
                if r:
                    return r["chat_id"], r["telegram_user_id"]
                parent = conn.execute("SELECT parent_task_id FROM tasks WHERE id = ?", (current,)).fetchone()
                if parent is None or parent["parent_task_id"] is None:
                    return None
                current = parent["parent_task_id"]
        return None
