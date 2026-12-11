"""Deletes old rows according to the configured retention periods."""

from __future__ import annotations

from deskagent.database.connection import Database

_CUTOFF = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now', ?)"


def apply_retention(
    db: Database, task_log_days: int, telegram_message_days: int, audit_days: int
) -> dict[str, int]:
    for name, days in (
        ("task_log_days", task_log_days),
        ("telegram_message_days", telegram_message_days),
        ("audit_days", audit_days),
    ):
        if not isinstance(days, int) or days < 1:
            raise ValueError(f"{name} must be a positive whole number of days.")

    deleted: dict[str, int] = {}
    with db.transaction() as conn:
        deleted["task_logs"] = conn.execute(
            f"DELETE FROM task_logs WHERE created_at < {_CUTOFF}", (f"-{task_log_days} days",)
        ).rowcount
        deleted["telegram_messages"] = conn.execute(
            f"DELETE FROM telegram_messages WHERE created_at < {_CUTOFF}",
            (f"-{telegram_message_days} days",),
        ).rowcount
        deleted["audit_logs"] = conn.execute(
            f"DELETE FROM audit_logs WHERE occurred_at < {_CUTOFF}", (f"-{audit_days} days",)
        ).rowcount
    return deleted
