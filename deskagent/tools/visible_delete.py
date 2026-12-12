"""desktop.delete_files (3.0): move files and folders to the Recycle Bin, on screen, after you approve.

Never a permanent delete: if Windows says an item is too big for the Recycle Bin and would be deleted for good,
DeskAgent answers No and reports it. In Screen mode each item is selected in File Explorer with the cursor and the
Delete key is pressed there (the one place DeskAgent presses it, and only after your yes); a whole folder's content
is selected with Ctrl+A. Without Screen mode the same items go to the Recycle Bin directly.
"""

from __future__ import annotations

import sys
from pathlib import Path

from pydantic import Field

from deskagent.core.errors import ApprovalRequired, EnvironmentProblem, PermissionDenied
from deskagent.security.file_access import resolve_user_path
from deskagent.tools.base import Tool, ToolArgs, ToolContext, ToolResult
from deskagent.tools.desktop import _checkpoint, _control, _desktop, _human

CONFIRM_TITLES = ("delete file", "delete folder", "delete multiple items", "delete shortcut")
GONE_WAIT = 60.0
# Folders that are never deleted as a whole (what is inside them can be, item by item).
KEEP_FOLDERS = ("documents", "desktop", "downloads", "pictures", "music", "videos", "onedrive", "favorites",
                "contacts", "links", "saved games", "searches", "3d objects")


def _own_code() -> Path:
    return Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[2]


def checked_target(ctx: ToolContext, raw: str) -> Path:
    """The item, if DeskAgent may move it to the Recycle Bin."""
    path = resolve_user_path(raw, ctx.home)
    path = ctx.policy.check_write(path)  # system folders, AppData, DeskAgent's data: refused
    if not path.exists():
        raise EnvironmentProblem(f"{path} does not exist (already deleted?).")
    home = Path(ctx.home).resolve()
    if path == Path(path.anchor) or path == home or path in home.parents:
        raise PermissionDenied(f"{path} is a whole drive or your home folder: never deleted.")
    if path.parent == home and path.name.lower() in KEEP_FOLDERS:
        raise PermissionDenied(f"{path.name} is one of your main folders: delete what is inside it instead.")
    if ctx.workspace is not None and path == Path(ctx.workspace).resolve():
        raise PermissionDenied("The DeskAgent folder itself is not deleted; delete what is inside it instead.")
    code = _own_code()
    if path == code or code in path.parents or path in code.parents:
        raise PermissionDenied("DeskAgent does not delete its own program files.")
    return path


class DeleteFilesArgs(ToolArgs):
    paths: list[str] = Field(min_length=1, max_length=200, description="Files and/or folders to move to the "
                                                                       "Recycle Bin (full paths)")


class DeleteFiles(Tool):
    name = "desktop.delete_files"
    risk = "write"  # it asks for your yes itself, naming every item, before anything is touched
    description = ("Move files or folders to the Recycle Bin (they can be restored from there). Asks the user first, "
                   "listing every item. On screen: each item is selected in File Explorer and deleted there. Never "
                   "press the Delete key yourself; use this tool.")
    Args = DeleteFilesArgs

    def run(self, args: DeleteFilesArgs, ctx: ToolContext) -> ToolResult:
        targets: list[Path] = []
        for raw in args.paths:
            path = checked_target(ctx, raw)
            if path not in targets and not any(t in path.parents for t in targets):
                targets.append(path)
        targets = [t for t in targets if not any(o in t.parents for o in targets if o != t)]
        if not ctx.approved:
            shown = ", ".join(t.name for t in targets[:12]) + (f" and {len(targets) - 12} more" if len(targets) > 12
                                                               else "")
            folders = sorted({str(t.parent) for t in targets})
            raise ApprovalRequired(f"Moving {len(targets)} item(s) to the Recycle Bin needs your approval.",
                                   action_type="destructive",
                                   summary=f"Move to the Recycle Bin ({len(targets)}): {shown} — in "
                                           f"{'; '.join(folders[:3])}",
                                   details={"paths": [str(t) for t in targets]})
        if ctx.visible_pointer and ctx.desktop is not None:
            left = delete_on_screen(ctx, targets)
        else:
            left = _to_recycle_bin(targets)
        gone = [t for t in targets if not t.exists()]
        text = f"Moved {len(gone)} item(s) to the Recycle Bin: " + ", ".join(t.name for t in gone[:20])
        if left:
            text += ". Not deleted: " + "; ".join(f"{p.name} ({why})" for p, why in left[:10])
        return ToolResult(not left and len(gone) == len(targets), text,
                          {"deleted": [str(t) for t in gone], "left": [str(p) for p, _ in left]})

    def verify(self, args, result, ctx) -> bool:
        return result.ok and not any(Path(p).exists() for p in result.data.get("deleted", []))


def _to_recycle_bin(targets: list[Path]) -> list[tuple[Path, str]]:
    try:
        from send2trash import send2trash
    except ImportError:
        raise EnvironmentProblem("The Recycle Bin helper (send2trash) is missing; run setup again.") from None
    left = []
    for target in targets:
        try:
            send2trash(str(target))
        except Exception as exc:  # noqa: BLE001
            left.append((target, str(exc)[:120]))
    return left


# ───────────── on screen ─────────────
def _items(ctx: ToolContext, window) -> list:
    try:
        return [c for c in _desktop(ctx).controls(window.handle, limit=800)
                if c.control_type == "ListItem" and c.rect[2] > c.rect[0] and c.name]
    except Exception:  # noqa: BLE001
        return []


def _item_for(items: list, target: Path, siblings: list[Path]):
    exact = [c for c in items if c.name == target.name]
    if exact:
        return exact[0]
    if target.is_file():  # File Explorer hides known extensions: "report" for report.pdf, if nothing else is "report"
        same_stem = [s for s in siblings if s.stem == target.stem]
        if len(same_stem) == 1:
            return next((c for c in items if c.name == target.stem), None)
    return None


def _click(ctx: ToolContext, window, control) -> None:
    _human(ctx, window.process).click((control.rect[0] + control.rect[2]) // 2,
                                      (control.rect[1] + control.rect[3]) // 2, "left", 1,
                                      expect_process=window.process)


def _answer_confirm(ctx: ToolContext) -> str | None:
    """Windows may ask "Are you sure…?". Yes for the Recycle Bin; No when it would delete permanently. Returns a
    reason when the answer was No."""
    from deskagent.tools.visible_open import _wait

    desktop = _desktop(ctx)
    box = _wait(ctx, lambda: next((w for w in desktop.list_windows()
                                   if w.title.strip().lower() in CONFIRM_TITLES), None), 3)
    if box is None:
        return None
    try:
        controls = desktop.controls(box.handle, limit=120)
    except Exception:  # noqa: BLE001
        controls = []
    permanent = any("permanently" in (c.name or "").lower() for c in controls)
    wanted = "no" if permanent else "yes"
    button = next((c for c in controls if c.control_type == "Button" and c.name.strip().lower() == wanted), None)
    if button is None:
        _human(ctx, box.process).press(["esc"])
        return "Windows asked something unexpected, so it was left"
    _click(ctx, box, button)
    return "too big for the Recycle Bin: it would be deleted for good, so it was left" if permanent else None


def delete_on_screen(ctx: ToolContext, targets: list[Path]) -> list[tuple[Path, str]]:
    from deskagent.tools.visible_open import _wait, activate, explorer_at

    left: list[tuple[Path, str]] = []
    by_folder: dict[Path, list[Path]] = {}
    for target in targets:
        by_folder.setdefault(target.parent, []).append(target)
    for folder, group in by_folder.items():
        _checkpoint(ctx)
        window = explorer_at(ctx, folder)
        siblings = sorted(p for p in folder.iterdir() if p.name.lower() not in ("desktop.ini", "thumbs.db"))
        # Ctrl+A only when EVERY item there is to go (hidden ones included), so it can never take an extra one
        everything = set(group) >= set(siblings) and len(siblings) > 1
        with _control(ctx):
            window = activate(ctx, window)
            human = _human(ctx, window.process)
            human.settle(window.rect)
            items = _items(ctx, window)
            if everything and items:  # the folder is being emptied: select all of it
                _click(ctx, window, items[0])
                human.press(["ctrl", "a"])
                human.press(["delete"])
                why = _answer_confirm(ctx)
                _wait(ctx, lambda: not any(t.exists() for t in group), GONE_WAIT)
                left += [(t, why or "Windows did not delete it (open in another app?)") for t in group if t.exists()]
                continue
            for target in group:
                _checkpoint(ctx)
                control = _item_for(_items(ctx, window), target, siblings)
                if control is None:
                    left.append((target, "not visible in File Explorer's list (scrolled away or ambiguous name)"))
                    continue
                _click(ctx, window, control)
                human.press(["delete"])
                why = _answer_confirm(ctx)
                if why:
                    left.append((target, why))
                    continue
                if not _wait(ctx, lambda t=target: not t.exists(), GONE_WAIT):
                    in_use = next((w for w in _desktop(ctx).list_windows()
                                   if "in use" in w.title.lower() and w.process.lower() == "explorer.exe"), None)
                    if in_use is not None:
                        _human(ctx, in_use.process).press(["esc"])
                    left.append((target, "Windows did not delete it (open in another app?)"))
    return left
