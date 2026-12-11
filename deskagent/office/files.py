"""Where office tools may read and write, working copies and backups.

Rules:
- Read anything the file policy allows (your user folder, minus protected folders).
- Create new files only inside the workspace, never over an existing file.
- Edit only files inside the workspace. To work on one of your originals, the agent
  first makes a working copy in the workspace; the original is never touched.
- Before each edit of a workspace file, a timestamped backup goes to workspace/.backups.
"""

from __future__ import annotations

import hashlib
import shutil
from datetime import datetime
from pathlib import Path

from deskagent.core.errors import EnvironmentProblem, PermissionDenied
from deskagent.security.file_access import FileAccessPolicy, resolve_user_path

SPREADSHEET = {".xlsx", ".xlsm", ".xls", ".csv"}
WRITABLE_SPREADSHEET = {".xlsx", ".xlsm"}
BACKUP_DIR = ".backups"
MAX_OFFICE_BYTES = 50 * 1024 * 1024


def input_file(policy: FileAccessPolicy, home: Path, raw: str, kinds: set[str]) -> Path:
    path = policy.check_read(resolve_user_path(raw, home))
    if not path.is_file():
        raise EnvironmentProblem(f"File not found: {path}")
    if path.suffix.lower() not in kinds:
        raise EnvironmentProblem(f"{path.name} is not one of: {', '.join(sorted(kinds))}")
    if path.stat().st_size > MAX_OFFICE_BYTES:
        raise EnvironmentProblem(f"{path.name} is larger than 50 MB.")
    return path


def new_output(policy: FileAccessPolicy, workspace: Path, raw: str, kinds: set[str]) -> Path:
    """A new file in the workspace. Relative names go into the workspace. Never overwrites."""
    candidate = Path(raw.strip().strip('"'))
    path = (candidate if candidate.is_absolute() else workspace / candidate).resolve(strict=False)
    path = policy.check_write(path)
    if path.suffix.lower() not in kinds:
        raise EnvironmentProblem(f"Output must end with one of: {', '.join(sorted(kinds))}")
    if path.exists():
        raise PermissionDenied(f"{path.name} already exists. Choose a new name (overwriting needs your "
                               "approval, which arrives in a later phase).")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def editable_file(policy: FileAccessPolicy, home: Path, workspace: Path, raw: str, kinds: set[str]) -> Path:
    """A workspace file the agent may change. Originals outside the workspace are refused."""
    path = input_file(policy, home, raw, kinds)
    try:
        policy.check_write(path)
    except PermissionDenied:
        raise PermissionDenied(f"{path.name} is outside the DeskAgent workspace, so it is not edited directly. "
                               "Use excel.working_copy first; your original stays untouched.") from None
    if BACKUP_DIR in path.parts:
        raise PermissionDenied("Backups are never edited.")
    return path


def backup(path: Path, workspace: Path) -> Path:
    folder = workspace / BACKUP_DIR
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    target = folder / f"{path.stem}.{stamp}{path.suffix}"
    shutil.copy2(path, target)
    return target


def working_copy(policy: FileAccessPolicy, home: Path, workspace: Path, raw: str) -> Path:
    """Copy one of your files into the workspace (CSV and .xls become .xlsx) and return the copy."""
    source = input_file(policy, home, raw, SPREADSHEET)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    suffix = source.suffix.lower() if source.suffix.lower() in WRITABLE_SPREADSHEET else ".xlsx"
    target = new_output(policy, workspace, f"{source.stem} (working copy {stamp}){suffix}", WRITABLE_SPREADSHEET)
    if source.suffix.lower() in WRITABLE_SPREADSHEET:
        shutil.copy2(source, target)  # .xlsm macros are kept in the file but never run by DeskAgent
    else:
        from deskagent.office.excel import convert_to_xlsx

        convert_to_xlsx(source, target)
    return target


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()
