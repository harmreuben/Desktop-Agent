"""Back up DeskAgent to one .zip and restore it on another PC.

A backup holds the database (tasks, settings, Telegram accounts, speed profiles, history) and,
unless left out, the workspace folder (reports, projects, Telegram inbox). It NEVER holds
secrets: API keys, the bot token and the PIN live in Windows Credential Manager and must be
entered again on the new PC.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import tempfile
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath

from deskagent import APP_NAME, __version__
from deskagent.core.errors import EnvironmentProblem, PermissionDenied

FORMAT = 1
SKIP_DIRS = {".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache", ".git"}
MAX_FILE = 500 * 1024 * 1024   # single files above this are left out (they are usually build output)


@dataclass
class BackupResult:
    path: Path
    files: int
    skipped: list[str] = field(default_factory=list)
    size: int = 0


@dataclass
class RestoreResult:
    files_restored: int
    files_kept: int                  # already on this PC: left as they were
    previous_db: Path | None
    providers_needing_keys: list[str]
    telegram_accounts: int
    notes: list[str] = field(default_factory=list)


def _copy_db(source: Path, dest: Path) -> None:
    """A consistent copy even while DeskAgent is writing (SQLite online backup)."""
    src = sqlite3.connect(source, timeout=30)
    try:
        out = sqlite3.connect(dest)
        try:
            src.backup(out)
        finally:
            out.close()
    finally:
        src.close()


def _workspace_files(workspace: Path):
    for current, dirs, files in os.walk(workspace):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            yield Path(current) / name


def create_backup(settings, dest: Path | None = None, *, include_files: bool = True) -> BackupResult:
    db_path = settings.db_path
    if not db_path.exists():
        raise EnvironmentProblem("There is no DeskAgent database to back up yet (run setup first).")
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    if dest is None:
        dest = Path.home() / "Documents" / f"{APP_NAME}-backup-{stamp}.zip"
    dest = Path(dest)
    if dest.suffix.lower() != ".zip":
        dest = dest.with_suffix(".zip")
    dest.parent.mkdir(parents=True, exist_ok=True)
    workspace = settings.resolved_workspace_dir
    result = BackupResult(dest, 0)
    with tempfile.TemporaryDirectory() as tmp:
        db_copy = Path(tmp) / "deskagent.db"
        _copy_db(db_path, db_copy)
        tmp_zip = dest.with_name(dest.name + ".part")
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
            zf.write(db_copy, "data/deskagent.db")
            if include_files and workspace.is_dir():
                for path in _workspace_files(workspace):
                    if path.resolve() == dest.resolve():
                        continue
                    try:
                        size = path.stat().st_size
                    except OSError:
                        continue
                    rel = path.relative_to(workspace).as_posix()
                    if size > MAX_FILE:
                        result.skipped.append(f"{rel} (larger than 500 MB)")
                        continue
                    try:
                        zf.write(path, f"workspace/{rel}")
                        result.files += 1
                    except OSError as exc:  # e.g. a file Excel has open
                        result.skipped.append(f"{rel} ({exc.strerror or 'could not be read'})")
            manifest = {
                "app": APP_NAME, "format": FORMAT, "version": __version__,
                "created": datetime.now().astimezone().isoformat(timespec="seconds"),
                "computer": os.environ.get("COMPUTERNAME", ""), "workspace": str(workspace),
                "includes_files": include_files, "files": result.files,
                "secrets": "not included: enter API keys, the bot token and the PIN again on the new PC",
            }
            zf.writestr("manifest.json", json.dumps(manifest, indent=2))
        os.replace(tmp_zip, dest)
    result.size = dest.stat().st_size
    return result


def read_manifest(zip_path: Path) -> dict:
    try:
        with zipfile.ZipFile(zip_path) as zf:
            manifest = json.loads(zf.read("manifest.json"))
            if "data/deskagent.db" not in zf.namelist():
                raise KeyError("data/deskagent.db")
    except (zipfile.BadZipFile, KeyError, ValueError, OSError):
        raise EnvironmentProblem(f"{Path(zip_path).name} is not a DeskAgent backup.") from None
    if manifest.get("app") != APP_NAME or manifest.get("format", 0) > FORMAT:
        raise EnvironmentProblem("That backup was made by a newer or different program. Update DeskAgent first.")
    return manifest


def _database_in_use(db_path: Path) -> bool:
    if not db_path.exists():
        return False
    conn = sqlite3.connect(db_path, timeout=1, isolation_level=None)
    try:
        conn.execute("BEGIN EXCLUSIVE")
        conn.execute("ROLLBACK")
        return False
    except sqlite3.OperationalError:
        return True
    finally:
        conn.close()


def _safe_member(name: str) -> str | None:
    """The path inside workspace/ for a zip entry, or None if it would escape the folder."""
    if not name.startswith("workspace/") or name.endswith("/"):
        return None
    rel = PurePosixPath(name[len("workspace/"):])
    if rel.is_absolute() or ".." in rel.parts or any(":" in p for p in rel.parts) or not rel.parts:
        return None
    return rel.as_posix()


def restore_backup(settings, zip_path: Path, *, include_files: bool = True, secret_backend=None) -> RestoreResult:
    zip_path = Path(zip_path)
    manifest = read_manifest(zip_path)
    db_path = settings.db_path
    from deskagent.core.instance import InstanceLock

    if InstanceLock(settings.resolved_data_dir).in_use() or _database_in_use(db_path):
        raise PermissionDenied("DeskAgent is running. Close the app and any `telegram run` window, then "
                               "restore again.")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    previous = None
    if db_path.exists():
        previous = db_path.with_name(f"deskagent.before-restore-{datetime.now():%Y%m%d-%H%M%S}.db")
        _copy_db(db_path, previous)
    with zipfile.ZipFile(zip_path) as zf:
        with tempfile.TemporaryDirectory() as tmp:
            extracted = Path(zf.extract("data/deskagent.db", tmp))
            check = sqlite3.connect(extracted)
            try:
                ok = check.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            finally:
                check.close()
            if not ok:
                raise EnvironmentProblem("The database inside the backup is damaged; nothing was changed.")
            for suffix in ("-wal", "-shm"):
                Path(str(db_path) + suffix).unlink(missing_ok=True)
            shutil.copyfile(extracted, db_path)

        restored = kept = 0
        workspace = settings.resolved_workspace_dir
        if include_files and manifest.get("includes_files"):
            for info in zf.infolist():
                rel = _safe_member(info.filename)
                if rel is None:
                    continue
                target = workspace / rel
                if target.exists():
                    kept += 1  # never overwrite a file that is already on this PC
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out)
                restored += 1

    # bring the restored database up to this version's schema and read what needs attention
    from deskagent.bootstrap import build_context

    extra = {"secret_backend": secret_backend, "configure_logs": False} if secret_backend is not None else {}
    ctx = build_context(settings, recover_tasks=True, **extra)
    with ctx.db.connection() as conn:
        providers = [r["name"] for r in conn.execute(
            "SELECT name FROM ai_providers WHERE secret_name IS NOT NULL ORDER BY name").fetchall()]
        accounts = conn.execute("SELECT COUNT(*) FROM telegram_users WHERE is_authorised = 1").fetchone()[0]
    notes = []
    old_workspace = manifest.get("workspace")
    if old_workspace and Path(old_workspace) != workspace:
        notes.append(f"Files were restored into {workspace} (they were in {old_workspace}). Past task "
                     "records still show the old paths.")
    roots = ctx.preferences.get("coding.roots", None) or []
    missing = [r for r in roots if not Path(r).is_dir()]
    if missing:
        ctx.preferences.set("coding.roots", [r for r in roots if Path(r).is_dir()], "restore")
        notes.append("Coding folders that do not exist on this PC were removed from the list: "
                     + ", ".join(missing))
    ctx.audit.record("app.restore", actor="restore", source="cli", target=zip_path.name,
                     details={"files": restored, "kept": kept})
    return RestoreResult(restored, kept, previous, providers, int(accounts), notes)
