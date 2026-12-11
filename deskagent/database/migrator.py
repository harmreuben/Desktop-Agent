"""Applies numbered SQL migrations exactly once, each in its own transaction."""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from importlib import resources

from deskagent.database.connection import Database

log = logging.getLogger("deskagent.database")

MIGRATIONS_PACKAGE = "deskagent.database.migrations"
_FILENAME = re.compile(r"^(?P<version>\d{4})_(?P<name>[a-z0-9_]+)\.sql$")


class MigrationError(RuntimeError):
    pass


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    sql: str

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.sql.encode("utf-8")).hexdigest()


def discover_migrations(package: str = MIGRATIONS_PACKAGE) -> list[Migration]:
    found: list[Migration] = []
    for entry in resources.files(package).iterdir():
        match = _FILENAME.match(entry.name)
        if match:
            found.append(
                Migration(
                    version=int(match["version"]),
                    name=match["name"],
                    sql=entry.read_text(encoding="utf-8"),
                )
            )
    found.sort(key=lambda m: m.version)
    versions = [m.version for m in found]
    if len(versions) != len(set(versions)):
        raise MigrationError("Two migrations share the same version number.")
    return found


def _ensure_table(db: Database) -> None:
    with db.connection() as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " version INTEGER PRIMARY KEY,"
            " name TEXT NOT NULL,"
            " checksum TEXT NOT NULL,"
            " applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')))"
        )


def applied_migrations(db: Database) -> dict[int, str]:
    _ensure_table(db)
    with db.connection() as conn:
        rows = conn.execute("SELECT version, checksum FROM schema_migrations").fetchall()
    return {row["version"]: row["checksum"] for row in rows}


def pending_migrations(db: Database, migrations: list[Migration] | None = None) -> list[Migration]:
    migrations = discover_migrations() if migrations is None else migrations
    applied = applied_migrations(db)
    for migration in migrations:
        if migration.version in applied and applied[migration.version] != migration.checksum:
            raise MigrationError(
                f"Migration {migration.version:04d}_{migration.name} was changed after it was "
                "applied. Create a new migration instead of editing an old one."
            )
    return [m for m in migrations if m.version not in applied]


def migrate(db: Database, migrations: list[Migration] | None = None) -> list[Migration]:
    """Apply all pending migrations. Returns the ones applied."""
    todo = pending_migrations(db, migrations)
    for migration in todo:
        # executescript() commits any open transaction first, so BEGIN/COMMIT are part
        # of the script itself to keep each migration atomic.
        script = (
            "BEGIN IMMEDIATE;\n"
            f"{migration.sql}\n;\n"
            "INSERT INTO schema_migrations (version, name, checksum) VALUES "
            f"({migration.version}, '{migration.name}', '{migration.checksum}');\n"
            "COMMIT;"
        )
        conn = db.connect()
        try:
            conn.executescript(script)
        except Exception as exc:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise MigrationError(
                f"Migration {migration.version:04d}_{migration.name} failed: {exc}"
            ) from exc
        finally:
            conn.close()
        log.info("Applied migration %04d_%s", migration.version, migration.name)
    return todo
