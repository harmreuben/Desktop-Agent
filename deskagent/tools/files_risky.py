"""File actions that always need the user's approval first (risk "destructive").

* files.delete moves ONE file to the Recycle Bin (never a permanent delete), so it can be restored.
* files.replace_original copies a file DeskAgent made in its workspace over an original file,
  after backing the original up in <workspace>\\.backups\\originals.
"""

from __future__ import annotations

import hashlib
import shutil
from datetime import datetime
from pathlib import Path

from pydantic import Field

from deskagent.core.errors import EnvironmentProblem, PermissionDenied
from deskagent.security.file_access import resolve_user_path
from deskagent.tools.base import Tool, ToolArgs, ToolContext, ToolRegistry, ToolResult


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


class DeleteArgs(ToolArgs):
    path: str = Field(description="One file to move to the Recycle Bin, e.g. Downloads/old-report.pdf")


class Delete(Tool):
    name = "files.delete"
    risk = "destructive"
    description = ("Move ONE file to the Recycle Bin (it can be restored from there). Needs the user's approval "
                   "every time. Folders are not deleted.")
    Args = DeleteArgs

    def run(self, args: DeleteArgs, ctx: ToolContext) -> ToolResult:
        path = ctx.policy.check_read(resolve_user_path(args.path, ctx.home))
        if not path.is_file():
            raise PermissionDenied(f"{path} is not a file (folders are never deleted).")
        try:
            from send2trash import send2trash
        except ImportError:
            raise EnvironmentProblem("The Recycle Bin helper (send2trash) is missing; run setup again.") from None
        send2trash(str(path))
        return ToolResult(True, f"Moved {path.name} to the Recycle Bin (restore it from there if needed).",
                          {"deleted": str(path)})

    def verify(self, args, result, ctx) -> bool:
        return result.ok and not Path(result.data["deleted"]).exists()


class ReplaceArgs(ToolArgs):
    new_file: str = Field(description="The finished file DeskAgent made in its workspace")
    original: str = Field(description="The existing file to replace, e.g. Documents/budget.xlsx")


class ReplaceOriginal(Tool):
    name = "files.replace_original"
    risk = "destructive"
    description = ("Replace an original file with a finished copy DeskAgent made in its workspace. The original "
                   "is backed up first. Needs the user's approval every time.")
    Args = ReplaceArgs

    def run(self, args: ReplaceArgs, ctx: ToolContext) -> ToolResult:
        workspace = ctx.workspace.resolve()
        new = resolve_user_path(args.new_file, ctx.home)
        if not new.is_absolute() or not new.exists():
            new = (workspace / args.new_file).resolve()
        if workspace not in new.parents or not new.is_file():
            raise PermissionDenied("The new file must be one DeskAgent made in its workspace folder.")
        original = ctx.policy.check_read(resolve_user_path(args.original, ctx.home))
        if not original.is_file():
            raise PermissionDenied(f"{original} does not exist; nothing to replace (save the new file instead).")
        if original.suffix.lower() != new.suffix.lower():
            raise PermissionDenied(f"The new file is {new.suffix or 'no type'} but the original is "
                                   f"{original.suffix or 'no type'}; they must be the same kind of file.")
        backup_dir = workspace / ".backups" / "originals"
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup = backup_dir / f"{datetime.now():%Y%m%d-%H%M%S}-{original.name}"
        shutil.copy2(original, backup)
        shutil.copy2(new, original)
        return ToolResult(True, f"Replaced {original} (the old version is saved as {backup.name}).",
                          {"output_path": str(original), "backup_path": str(backup), "sha256": _sha(new)})

    def verify(self, args, result, ctx) -> bool:
        return result.ok and _sha(Path(result.data["output_path"])) == result.data["sha256"] \
            and Path(result.data["backup_path"]).is_file()


def register_risky_file_tools(registry: ToolRegistry) -> ToolRegistry:
    registry.register(Delete())
    registry.register(ReplaceOriginal())
    return registry
