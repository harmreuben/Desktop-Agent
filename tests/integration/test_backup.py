"""Backup and restore between PCs, and the single-instance lock."""

import json
import zipfile

import pytest

from deskagent.config.settings import load_settings
from deskagent.core.errors import EnvironmentProblem, PermissionDenied
from deskagent.core.instance import InstanceLock
from deskagent.database.providers_repository import ProviderRepository
from deskagent.database.telegram_repository import TelegramUserRepository
from deskagent.maintenance.backup import create_backup, read_manifest, restore_backup
from deskagent.security.secrets import KnownSecret, MemorySecretBackend


def other_pc(tmp_path):
    return load_settings(env_file=None, data_dir=tmp_path / "pc2" / "data",
                         workspace_dir=tmp_path / "pc2" / "workspace", environment="test")


@pytest.fixture
def filled(ctx):
    ProviderRepository(ctx.db).save(name="Gemini", provider_type="gemini", base_url=None,
                                    default_model="gemini-x")
    ctx.secrets.set(KnownSecret.TELEGRAM_BOT_TOKEN, "123456789:AAH-abcdefghijklmnopqrstuvwxyz12345")
    TelegramUserRepository(ctx.db).add(111222333, "Johnson")
    ctx.tasks.create_task("Make the sales report", "desktop")
    ctx.preferences.set("ui.theme", "midnight", "test")
    ws = ctx.settings.resolved_workspace_dir
    (ws / "Sales report.xlsx").parent.mkdir(parents=True, exist_ok=True)
    (ws / "Sales report.xlsx").write_bytes(b"PK report")
    (ws / "projects" / "calc" / "calc").mkdir(parents=True)
    (ws / "projects" / "calc" / "calc" / "main.py").write_text("def add(a, b):\n    return a + b\n")
    (ws / "projects" / "calc" / ".venv" / "lib").mkdir(parents=True)
    (ws / "projects" / "calc" / ".venv" / "lib" / "big.bin").write_bytes(b"x" * 1000)
    return ctx


def test_round_trip_to_another_pc(filled, tmp_path):
    result = create_backup(filled.settings, tmp_path / "carry" / "DeskAgent-backup-test.zip")
    with zipfile.ZipFile(result.path) as zf:
        names = zf.namelist()
        manifest = json.loads(zf.read("manifest.json"))
        blob = b"".join(zf.read(n) for n in names)
    assert "data/deskagent.db" in names and "workspace/Sales report.xlsx" in names
    assert "workspace/projects/calc/calc/main.py" in names
    assert not any(".venv" in n for n in names)                      # rebuilt on the new PC, not copied
    assert b"AAH-abcdefghijklmnopqrstuvwxyz12345" not in blob         # secrets never go in a backup
    assert "not included" in manifest["secrets"] and result.files == 2

    pc2 = other_pc(tmp_path)
    restored = restore_backup(pc2, result.path, secret_backend=MemorySecretBackend())
    assert restored.files_restored == 2 and restored.previous_db is None
    assert restored.providers_needing_keys == ["Gemini"] and restored.telegram_accounts == 1
    assert (pc2.resolved_workspace_dir / "projects" / "calc" / "calc" / "main.py").read_text().startswith("def add")
    from deskagent.bootstrap import build_context

    ctx2 = build_context(pc2, secret_backend=MemorySecretBackend(), configure_logs=False)
    assert [t.instruction for t in ctx2.tasks.list_tasks()] == ["Make the sales report"]
    assert ctx2.preferences.get("ui.theme") == "midnight"
    assert ctx2.secrets.get(KnownSecret.TELEGRAM_BOT_TOKEN) is None
    assert any("old paths" in n for n in restored.notes)


def test_restore_keeps_existing_files_and_saves_old_database(filled, tmp_path, ctx):
    zip_path = create_backup(filled.settings, tmp_path / "b.zip").path
    pc2 = other_pc(tmp_path)
    from deskagent.bootstrap import build_context

    build_context(pc2, secret_backend=MemorySecretBackend(), configure_logs=False)  # pc2 already has DeskAgent
    mine = pc2.resolved_workspace_dir / "Sales report.xlsx"
    mine.parent.mkdir(parents=True, exist_ok=True)
    mine.write_bytes(b"my own newer report")
    result = restore_backup(pc2, zip_path, secret_backend=MemorySecretBackend())
    assert mine.read_bytes() == b"my own newer report" and result.files_kept == 1
    assert result.previous_db is not None and result.previous_db.exists()


def test_settings_only_backup(filled, tmp_path):
    result = create_backup(filled.settings, tmp_path / "s.zip", include_files=False)
    with zipfile.ZipFile(result.path) as zf:
        assert not any(n.startswith("workspace/") for n in zf.namelist())
    assert read_manifest(result.path)["includes_files"] is False


def test_missing_coding_folders_are_dropped(filled, tmp_path):
    gone = tmp_path / "only-on-pc1"
    filled.preferences.set("coding.roots", [str(gone)], "test")
    zip_path = create_backup(filled.settings, tmp_path / "c.zip").path
    result = restore_backup(other_pc(tmp_path), zip_path, secret_backend=MemorySecretBackend())
    assert any("Coding folders" in n for n in result.notes)


def test_bad_and_hostile_zips(tmp_path, ctx):
    plain = tmp_path / "plain.zip"
    with zipfile.ZipFile(plain, "w") as zf:
        zf.writestr("hello.txt", "hi")
    with pytest.raises(EnvironmentProblem, match="not a DeskAgent backup"):
        read_manifest(plain)

    good = create_backup(ctx.settings, tmp_path / "g.zip").path
    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(good) as src, zipfile.ZipFile(evil, "w") as out:
        for item in src.infolist():
            out.writestr(item, src.read(item))
        out.writestr("workspace/../../escaped.txt", "nope")
        out.writestr("workspace/C:/Windows/x.txt", "nope")
    pc2 = other_pc(tmp_path)
    restore_backup(pc2, evil, secret_backend=MemorySecretBackend())
    assert not (tmp_path / "escaped.txt").exists() and not (tmp_path / "pc2" / "escaped.txt").exists()
    assert not list((tmp_path / "pc2").rglob("x.txt"))


def test_restore_refused_while_deskagent_runs(ctx, tmp_path):
    zip_path = create_backup(ctx.settings, tmp_path / "r.zip").path
    with InstanceLock(ctx.settings.resolved_data_dir) as lock:
        assert lock.acquire()
        with pytest.raises(PermissionDenied, match="DeskAgent is running"):
            restore_backup(ctx.settings, zip_path, secret_backend=MemorySecretBackend())


def test_instance_lock(tmp_path):
    first, second = InstanceLock(tmp_path), InstanceLock(tmp_path)
    assert first.acquire() and second.in_use()
    first.release()
    assert not second.in_use() and second.acquire()
    second.release()


def test_cli_backup(tmp_path, capsys):
    from deskagent.cli import main

    env = tmp_path / ".env"
    env.write_text(f"DESKAGENT_DATA_DIR={tmp_path / 'data'}\nDESKAGENT_WORKSPACE_DIR={tmp_path / 'ws'}\n"
                   f"DESKAGENT_KEYRING_SERVICE=DeskAgentTest-{tmp_path.name}\n", encoding="utf-8")
    assert main(["--env-file", str(env), "init"]) == 0
    out_zip = tmp_path / "out.zip"
    assert main(["--env-file", str(env), "backup", "create", "--to", str(out_zip)]) == 0
    assert "NOT in the backup" in capsys.readouterr().out and out_zip.exists()
    assert main(["--env-file", str(env), "backup", "restore", str(tmp_path / "missing.zip")]) == 1
