"""Human-Speed profiles and per-application overrides. Persist across restarts."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from deskagent.core.clock import utc_now_iso
from deskagent.database.connection import Database
from deskagent.database.settings_repository import SettingsRepository

ACTIVE_PROFILE_KEY = "speed.active_profile"
TYPING_MODES = ("auto", "type", "clipboard")
_PROCESS = re.compile(r"^[A-Za-z0-9 _.\-]{1,80}\.exe$", re.IGNORECASE)


@dataclass(frozen=True)
class SpeedProfile:
    name: str
    display_name: str
    mouse_smoothness: int
    typing_variation: int
    pause_intensity: int
    description: str | None

    @property
    def values(self) -> tuple[int, int, int]:
        return (self.mouse_smoothness, self.typing_variation, self.pause_intensity)


@dataclass(frozen=True)
class AppOverride:
    id: int
    app_name: str
    process_name: str
    speed_profile: str | None
    typing_mode: str
    extra_delay_ms: int


def _check_percent(label: str, value: int) -> int:
    if not isinstance(value, int) or not 0 <= value <= 100:
        raise ValueError(f"{label} must be a whole number from 0 to 100.")
    return value


class SpeedRepository:
    def __init__(self, db: Database) -> None:
        self._db = db
        self._settings = SettingsRepository(db)

    # ───────────── profiles ─────────────
    def profiles(self) -> list[SpeedProfile]:
        with self._db.connection() as conn:
            rows = conn.execute("SELECT * FROM speed_profiles ORDER BY id").fetchall()
        return [self._profile(r) for r in rows]

    def profile(self, name: str) -> SpeedProfile:
        with self._db.connection() as conn:
            row = conn.execute("SELECT * FROM speed_profiles WHERE name = ?", (name,)).fetchone()
        if row is None:
            raise LookupError(f"Speed profile '{name}' does not exist.")
        return self._profile(row)

    def active(self) -> SpeedProfile:
        name = self._settings.get(ACTIVE_PROFILE_KEY, "human")
        try:
            return self.profile(name)
        except LookupError:
            return self.profile("human")

    def set_active(self, name: str, updated_by: str = "desktop-user") -> SpeedProfile:
        profile = self.profile(name)
        self._settings.set(ACTIVE_PROFILE_KEY, name, updated_by)
        return profile

    def save_custom(self, mouse_smoothness: int, typing_variation: int, pause_intensity: int,
                    updated_by: str = "desktop-user") -> SpeedProfile:
        """Built-in profiles stay fixed; your own values go to the Custom profile."""
        values = (_check_percent("Mouse smoothness", mouse_smoothness),
                  _check_percent("Typing variation", typing_variation),
                  _check_percent("Pause intensity", pause_intensity))
        with self._db.connection() as conn:
            conn.execute(
                "UPDATE speed_profiles SET mouse_smoothness = ?, typing_variation = ?, "
                "pause_intensity = ?, updated_at = ? WHERE name = 'custom'",
                (*values, utc_now_iso()),
            )
        return self.set_active("custom", updated_by)

    @staticmethod
    def _profile(row: Any) -> SpeedProfile:
        return SpeedProfile(row["name"], row["display_name"], row["mouse_smoothness"],
                            row["typing_variation"], row["pause_intensity"], row["description"])

    # ───────────── per-application overrides ─────────────
    def overrides(self) -> list[AppOverride]:
        with self._db.connection() as conn:
            rows = conn.execute(
                "SELECT a.*, s.name AS profile_name FROM application_profiles a "
                "LEFT JOIN speed_profiles s ON s.id = a.speed_profile_id ORDER BY a.app_name"
            ).fetchall()
        return [AppOverride(r["id"], r["app_name"], r["process_name"], r["profile_name"],
                            r["typing_mode"], r["extra_delay_ms"]) for r in rows]

    def add_override(self, app_name: str, process_name: str, profile_name: str | None,
                     typing_mode: str = "auto", extra_delay_ms: int = 0) -> int:
        app_name = (app_name or "").strip()
        process_name = (process_name or "").strip()
        if not app_name:
            raise ValueError("Enter the application name.")
        if not _PROCESS.match(process_name):
            raise ValueError("Process name must look like EXCEL.EXE (letters, digits, ending in .exe).")
        if typing_mode not in TYPING_MODES:
            raise ValueError("Typing mode must be auto, type or clipboard.")
        if not isinstance(extra_delay_ms, int) or not 0 <= extra_delay_ms <= 10_000:
            raise ValueError("Extra delay must be between 0 and 10000 ms.")
        profile_id = None
        with self._db.connection() as conn:
            if profile_name:
                row = conn.execute("SELECT id FROM speed_profiles WHERE name = ?",
                                   (profile_name,)).fetchone()
                if row is None:
                    raise ValueError(f"Speed profile '{profile_name}' does not exist.")
                profile_id = row["id"]
            if conn.execute("SELECT 1 FROM application_profiles WHERE process_name = ?",
                            (process_name,)).fetchone():
                raise ValueError(f"{process_name} already has an override.")
            cur = conn.execute(
                "INSERT INTO application_profiles (app_name, process_name, speed_profile_id, "
                "typing_mode, extra_delay_ms) VALUES (?, ?, ?, ?, ?)",
                (app_name, process_name.upper(), profile_id, typing_mode, extra_delay_ms),
            )
        return int(cur.lastrowid)

    def remove_override(self, override_id: int) -> bool:
        with self._db.connection() as conn:
            cur = conn.execute("DELETE FROM application_profiles WHERE id = ?", (override_id,))
        return cur.rowcount > 0
