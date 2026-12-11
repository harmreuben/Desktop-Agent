import sqlite3

import pytest

from deskagent.cli import REQUIRED_TABLES
from deskagent.database.connection import Database
from deskagent.database.migrator import Migration, MigrationError, discover_migrations, migrate, pending_migrations
from deskagent.database.retention import apply_retention
from deskagent.database.settings_repository import SettingsRepository


def test_all_17_required_tables_exist(db):
    assert REQUIRED_TABLES <= set(db.table_names())
    assert len(REQUIRED_TABLES) == 17


def test_migrations_are_idempotent(db):
    assert migrate(db) == []
    assert pending_migrations(db) == []


def test_foreign_keys_enforced_and_cascade(db):
    with db.connection() as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO task_steps (task_id, step_index, description) VALUES (999, 0, 'x')")
        conn.execute("INSERT INTO tasks (uuid, title, instruction, source) VALUES ('u1', 't', 'i', 'cli')")
        task_id = conn.execute("SELECT id FROM tasks WHERE uuid = 'u1'").fetchone()[0]
        conn.execute("INSERT INTO task_steps (task_id, step_index, description) VALUES (?, 0, 's')", (task_id,))
        conn.execute("INSERT INTO task_logs (task_id, level, event, message) VALUES (?, 'INFO', 'e', 'm')", (task_id,))
        conn.execute("INSERT INTO file_records (task_id, path, role) VALUES (?, 'C:/out.xlsx', 'output')", (task_id,))
        conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        assert conn.execute("SELECT COUNT(*) FROM task_steps").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM task_logs").fetchone()[0] == 0
        # file records outlive the task row
        assert conn.execute("SELECT task_id FROM file_records").fetchone()[0] is None


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO tasks (uuid, title, instruction, source, status) VALUES ('a','t','i','cli','done')",
        "INSERT INTO tasks (uuid, title, instruction, source) VALUES ('b','t','i','email')",
        "INSERT INTO tasks (uuid, title, instruction, source, priority) VALUES ('c','t','i','cli', 11)",
        "INSERT INTO speed_profiles (name, display_name, mouse_smoothness, typing_variation, pause_intensity) VALUES ('x','X',101,0,0)",
    ],
)
def test_check_constraints(db, sql):
    with db.connection() as conn, pytest.raises(sqlite3.IntegrityError):
        conn.execute(sql)


def test_seeded_speed_profiles_and_human_default(db):
    with db.connection() as conn:
        rows = {r["name"]: r for r in conn.execute("SELECT * FROM speed_profiles")}
    assert set(rows) == {"slow", "normal", "human", "fast", "custom"}
    human = rows["human"]
    assert (human["mouse_smoothness"], human["typing_variation"], human["pause_intensity"]) == (46, 50, 60)
    assert SettingsRepository(db).get("speed.active_profile") == "human"


def test_only_one_default_ai_provider(db):
    with db.connection() as conn:
        conn.execute("INSERT INTO ai_providers (name, provider_type, is_default) VALUES ('a','openai',1)")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO ai_providers (name, provider_type, is_default) VALUES ('b','anthropic',1)")


def test_audit_log_is_append_only(audit, db):
    audit.record("test.action")
    with db.connection() as conn, pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("UPDATE audit_logs SET action = 'tampered'")


def test_audit_details_are_redacted(audit, redactor):
    redactor.register("secret-value-999")
    audit.record("secret.used", details={"key": "secret-value-999"}, target="secret-value-999")
    row = audit.recent(1)[0]
    assert "secret-value-999" not in row["details_json"]
    assert "secret-value-999" not in row["target"]


def test_settings_persist_across_restart(tmp_path):
    path = tmp_path / "persist.db"
    first = Database(path)
    migrate(first)
    SettingsRepository(first).set("speed.mouse_smoothness", 72, updated_by="tester")
    SettingsRepository(first).set("telegram.allowed_ids", [111, 222])

    reopened = SettingsRepository(Database(path))  # simulates an app restart
    assert reopened.get("speed.mouse_smoothness") == 72
    assert reopened.get("telegram.allowed_ids") == [111, 222]
    assert reopened.get("missing", "fallback") == "fallback"


def test_settings_reject_non_json_values(db):
    with pytest.raises(TypeError):
        SettingsRepository(db).set("bad", object())


def test_transaction_rolls_back_on_error(db):
    with pytest.raises(RuntimeError):
        with db.transaction() as conn:
            conn.execute("INSERT INTO tasks (uuid, title, instruction, source) VALUES ('r','t','i','cli')")
            raise RuntimeError("abort")
    with db.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM tasks WHERE uuid = 'r'").fetchone()[0] == 0


def test_edited_migration_is_detected(db):
    original = discover_migrations()[0]
    tampered = Migration(original.version, original.name, original.sql + "\n-- edited")
    with pytest.raises(MigrationError, match="changed after it was applied"):
        pending_migrations(db, [tampered])


def test_failed_migration_leaves_no_partial_changes(db):
    good = discover_migrations()
    broken = Migration(9999, "broken", "CREATE TABLE half_done (id INTEGER); INSERT INTO nope VALUES (1);")
    with pytest.raises(MigrationError):
        migrate(db, good + [broken])
    assert "half_done" not in db.table_names()
    assert [m.version for m in pending_migrations(db, good + [broken])] == [9999]


def test_retention_removes_only_old_rows(db):
    with db.connection() as conn:
        conn.execute("INSERT INTO tasks (uuid, title, instruction, source) VALUES ('t','t','i','cli')")
        conn.execute(
            "INSERT INTO task_logs (task_id, level, event, message, created_at) VALUES "
            "(1,'INFO','old','m','2000-01-01T00:00:00.000Z'), (1,'INFO','new','m', strftime('%Y-%m-%dT%H:%M:%fZ','now'))"
        )
        conn.execute(
            "INSERT INTO audit_logs (actor, source, action, outcome, occurred_at) VALUES "
            "('a','s','old','success','2000-01-01T00:00:00.000Z')"
        )
        conn.execute(
            "INSERT INTO telegram_messages (telegram_user_id, direction, message_type, created_at) VALUES "
            "(1,'inbound','text','2000-01-01T00:00:00.000Z')"
        )
    result = apply_retention(db, task_log_days=30, telegram_message_days=90, audit_days=365)
    assert result == {"task_logs": 1, "telegram_messages": 1, "audit_logs": 1}
    with db.connection() as conn:
        assert [r[0] for r in conn.execute("SELECT event FROM task_logs")] == ["new"]


def test_retention_rejects_bad_values(db):
    with pytest.raises(ValueError):
        apply_retention(db, task_log_days=0, telegram_message_days=1, audit_days=1)
