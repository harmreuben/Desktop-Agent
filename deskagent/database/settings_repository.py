"""Persistent user preferences (``agent_settings``). Survive restarts."""

from __future__ import annotations

import json
from typing import Any

from deskagent.core.clock import utc_now_iso
from deskagent.database.connection import Database

_MISSING = object()


def _type_of(value: Any) -> str:
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "str"
    if isinstance(value, (dict, list)) or value is None:
        return "json"
    raise TypeError(f"Setting values must be JSON-compatible, got {type(value).__name__}.")


class SettingsRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def get(self, key: str, default: Any = None) -> Any:
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT value_json FROM agent_settings WHERE key = ?", (key,)
            ).fetchone()
        return default if row is None else json.loads(row["value_json"])

    def set(self, key: str, value: Any, updated_by: str = "system") -> None:
        if not key or len(key) > 128:
            raise ValueError("Setting key must be 1-128 characters.")
        value_type = _type_of(value)
        with self._db.connection() as conn:
            conn.execute(
                "INSERT INTO agent_settings (key, value_json, value_type, updated_at, updated_by) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT (key) DO UPDATE SET value_json = excluded.value_json, "
                "value_type = excluded.value_type, updated_at = excluded.updated_at, "
                "updated_by = excluded.updated_by",
                (key, json.dumps(value), value_type, utc_now_iso(), updated_by),
            )

    def delete(self, key: str) -> bool:
        with self._db.connection() as conn:
            cur = conn.execute("DELETE FROM agent_settings WHERE key = ?", (key,))
        return cur.rowcount > 0

    def all(self) -> dict[str, Any]:
        with self._db.connection() as conn:
            rows = conn.execute("SELECT key, value_json FROM agent_settings ORDER BY key").fetchall()
        return {row["key"]: json.loads(row["value_json"]) for row in rows}
