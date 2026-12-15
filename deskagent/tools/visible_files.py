"""Screen mode, strictly visible: files and folders are made through the apps on screen, key by key.

- desktop.make_folder: File Explorer, Ctrl+Shift+N, the name typed in.
- desktop.write_file: Notepad, every character typed, saved through the Save As box.
- desktop.type_table: rows typed into the active app (Excel, Word tables) with Tab and Enter.
- desktop.save_as: the app's own Save As box, the path typed in.
Every write stays inside the DeskAgent workspace or an approved coding folder, and replacing a file that
already exists needs the user's approval.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

from pydantic import Field

from deskagent.computer.backend import WindowInfo
from deskagent.core.errors import ApprovalRequired, EnvironmentProblem, PermissionDenied
from deskagent.security.file_access import resolve_user_path
from deskagent.tools.base import Tool, ToolArgs, ToolContext, ToolRegistry, ToolResult
from deskagent.tools.desktop import _checkpoint, _control, _desktop, _human, find_window
from deskagent.tools.visible_open import is_front

WAIT_STEPS = 40  # x 0.25 s
CODE_SUFFIXES = frozenset({".py", ".js", ".ts", ".jsx", ".tsx", ".html", ".htm", ".css", ".scss", ".json", ".md",
                           ".toml", ".yml", ".yaml", ".sql", ".sh", ".ps1", ".bat", ".java", ".c", ".cpp", ".h",
                           ".cs", ".go", ".rs", ".php", ".rb", ".kt", ".swift", ".vue", ".svelte", ".env.example",
                           ".ini", ".cfg", ".xml", ".txt"})
VSCODE_ONLY = CODE_SUFFIXES - {".txt", ".ini", ".cfg", ".csv"}  # never typed in Notepad, even when it is asked for


def writable_path(ctx: ToolContext, raw: str) -> Path:
    """Where a visible write may go: any normal folder on the PC (system folders, AppData, secret files and tool
    folders such as .git are refused), or only the approved folders when files.reach is "home"."""
    target = Path(raw).expanduser()
    if not target.is_absolute():
        target = _relative_target(ctx, raw)
    target = target.resolve()
    if ctx.code is not None:
        try:
            from deskagent.coding.roots import NO_WRITE_DIRS, is_secret_file

            for root in ctx.code.roots.roots():
                if target == root or root in target.parents:
                    rel = target.relative_to(root).parts
                    if any(part in NO_WRITE_DIRS for part in rel) or is_secret_file(target):
                        raise PermissionDenied(f"{target} is a protected location (secrets, .git, ...).")
                    return target
        except PermissionDenied:
            raise
        except Exception:  # noqa: BLE001
            pass
    from deskagent.coding.roots import NO_WRITE_DIRS, is_secret_file

    if is_secret_file(target) or {part.lower() for part in target.parts[:-1]} & (NO_WRITE_DIRS - {"env"}):
        raise PermissionDenied(f"{target} is a protected location (secrets, .git, .venv, node_modules…).")
    return ctx.policy.check_write(target)


HOME_FOLDERS = ("documents", "desktop", "downloads", "pictures", "music", "videos", "onedrive")


def _relative_target(ctx: ToolContext, raw: str) -> Path:
    """A relative path is inside the workspace, unless it already names a home folder: then it is taken from
    the home folder, so "Documents/DeskAgent/demo" never becomes Documents/DeskAgent/Documents/DeskAgent/demo."""
    parts = [p for p in raw.replace("\\", "/").split("/") if p not in ("", ".")]
    if ctx.workspace is None or (parts and parts[0].lower() in HOME_FOLDERS + ("~",)):
        return resolve_user_path("/".join(parts), ctx.home)
    workspace = Path(ctx.workspace)
    if parts and parts[0].lower() == workspace.name.lower():
        parts = parts[1:]  # "DeskAgent/demo" means the workspace's demo folder
    return workspace.joinpath(*parts) if parts else workspace


def _wait_for(ctx: ToolContext, check, steps: int = WAIT_STEPS):
    for _ in range(steps):
        found = check()
        if found:
            return found
        ctx.token.sleep(0.25)
    return check()


def _new_window(ctx: ToolContext, before: set[int], process: str) -> WindowInfo | None:
    desktop = _desktop(ctx)
    return _wait_for(ctx, lambda: next((w for w in desktop.list_windows()
                                        if w.handle not in before and w.process.lower() == process), None))


def _dialog(ctx: ToolContext, owner: WindowInfo, words: tuple[str, ...], steps: int = 20,
            strict: bool = False, not_these: tuple[int, ...] = ()) -> WindowInfo | None:
    """The box the app just opened: a window of the same app whose title has one of ``words``, or else
    whatever new window of that app is now in front. ``strict``: only a title with one of the words counts (the
    replace question: the Save As box itself in front is NOT it; task #82 answered the wrong box and the old README
    stayed on disk)."""
    desktop = _desktop(ctx)
    process = owner.process.lower()

    def find():
        for w in desktop.list_windows():
            if w.process.lower() == process and w.handle != owner.handle and w.handle not in not_these \
                    and any(x in w.title.lower() for x in words):
                return w
        active = desktop.active_window()
        if active is not None and active.handle != owner.handle and active.process.lower() == process \
                and active.handle not in not_these and (not strict or any(x in active.title.lower() for x in words)):
            return active
        return None

    return _wait_for(ctx, find, steps=steps)


def _box_already_open(ctx: ToolContext, owner: WindowInfo, words: tuple[str, ...]) -> WindowInfo | None:
    """The app's box is already in front (opened by an earlier key press that was slow): never press again."""
    from deskagent.tools.desktop import is_own_box

    desktop = _desktop(ctx)
    active = desktop.active_window()
    if active is None or active.handle == owner.handle or not is_own_box(desktop, active, owner):
        return None
    return active if any(x in active.title.lower() for x in words) else None


START_SCREEN_TITLES = frozenset({"excel", "microsoft excel", "word", "microsoft word", "powerpoint",
                                 "microsoft powerpoint"})
OFFICE_PROCESSES = frozenset({"excel.exe", "winword.exe", "powerpnt.exe"})


def _wait_for_document(ctx: ToolContext, owner: WindowInfo) -> WindowInfo:
    """Excel, Word and PowerPoint show a start screen titled just "Excel" for a moment after Ctrl+N, and F12 does
    nothing there (task #63: Save As "did not open"). Wait for the real document window first."""
    if owner.process.lower() not in OFFICE_PROCESSES or owner.title.strip().lower() not in START_SCREEN_TITLES:
        return owner
    desktop = _desktop(ctx)

    def ready():
        windows = desktop.list_windows()
        same = next((w for w in windows if w.handle == owner.handle), None)
        if same is not None and same.title.strip().lower() not in START_SCREEN_TITLES:
            return same
        return next((w for w in windows if w.process.lower() == owner.process.lower()
                     and w.title.strip().lower() not in START_SCREEN_TITLES and " - " in w.title), None)

    return _wait_for(ctx, ready, steps=60) or owner  # up to 15 seconds


def on_start_screen(window: WindowInfo) -> bool:
    return window.process.lower() in OFFICE_PROCESSES and window.title.strip().lower() in START_SCREEN_TITLES


def leave_start_screen(ctx: ToolContext, window: WindowInfo) -> WindowInfo:
    """Excel opened from Start shows its start screen (title just "Excel"): nothing typed there lands in a
    workbook (self-test #83: the table "typed", then Save As could not open). Esc opens a blank workbook; if it
    does not, Ctrl+N. If it is still the start screen, nothing is typed and the step says so."""
    if not on_start_screen(window):
        return window
    from deskagent.tools.visible_open import activate, press_into

    for keys in (["escape"], ["ctrl", "n"]):
        with _control(ctx):
            window = activate(ctx, window)
            press_into(ctx, window, keys)
        ready = _wait_for_document(ctx, window)
        if not on_start_screen(ready):
            return ready
    raise EnvironmentProblem(f"{window.title} is still on its start screen (no blank document opened), so nothing "
                             "was typed. Click Blank workbook (or Blank document) with desktop.click_text first.")


def type_into_save_box(ctx: ToolContext, owner: WindowInfo, target: Path, open_keys: list[str],
                       overwrite: bool) -> None:
    """Open the app's Save As box with ``open_keys`` and type the full path, the way a person does."""
    from deskagent.tools.visible_open import activate, press_into, type_into

    human = _human(ctx, owner.process)
    owner = _wait_for_document(ctx, owner)
    owner = activate(ctx, owner)
    words = ("save as", "save")
    box = _box_already_open(ctx, owner, words)
    if box is None:
        press_into(ctx, owner, open_keys)
        # VS Code's Save As box can take over ten seconds the first time it opens (self-test #83)
        box = _dialog(ctx, owner, words, steps=64 if owner.process.lower() == "code.exe" else 24)
        if box is None:
            # The app may have been busy and ignored the key (a file being created, a start screen leaving). Look
            # once more, then press the same keys one more time and wait longer.
            owner = activate(ctx, owner)
            box = _box_already_open(ctx, owner, words)
            if box is None:
                press_into(ctx, owner, open_keys)
                box = _dialog(ctx, owner, words, steps=40)  # ten seconds
    if box is None:
        raise EnvironmentProblem(f"The Save As box did not open in “{owner.title}”.")
    human.settle(box.rect)
    box = activate(ctx, box)
    press_into(ctx, box, ["ctrl", "a"])
    type_into(ctx, box, f'"{target}"')  # quotes keep the exact name and extension
    before = _stamp(target) if overwrite else None
    press_into(ctx, box, ["enter"])
    if overwrite:
        _confirm_replace(ctx, owner, box, target, before)
        return
    if not _wait_for(ctx, target.exists):
        raise EnvironmentProblem(f"{target.name} was not saved (the Save As box may be showing a message).")


EVIDENCE_KEEP = 12


def _evidence(ctx: ToolContext, target: Path) -> str:
    """20.0.5: when a saved file is not what was typed, keep a picture of the window in front (only that window),
    so the next diagnostics show what the app displayed: a "file changed on disk" notice, a wrong tab, a box.
    Saved in DeskAgent's data folder; the last few go into /diagnostics. Returns a note for the step's result."""
    try:
        if ctx.artifacts is None or ctx.desktop is None:
            return ""
        front = _desktop(ctx).active_window()
        image = _desktop(ctx).screenshot(front.rect if front is not None else None).convert("RGB")
        image.thumbnail((1400, 1400))
        folder = Path(ctx.artifacts) / "evidence"
        folder.mkdir(parents=True, exist_ok=True)
        from datetime import datetime

        path = folder / f"{datetime.now():%Y%m%d-%H%M%S}-{target.name[:40]}.jpg"
        image.save(path, "JPEG", quality=70)
        for old in sorted(folder.glob("*.jpg"))[:-EVIDENCE_KEEP]:
            old.unlink(missing_ok=True)
        return " A picture of the window was kept for the diagnostics."
    except Exception:  # noqa: BLE001 - evidence is a help, never a new failure
        return ""


REPLACE_WORDS = ("confirm", "replace", "already exists")


def _stamp(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
        return st.st_mtime_ns, st.st_size
    except OSError:
        return None


def _confirm_replace(ctx: ToolContext, owner: WindowInfo, save_box: WindowInfo, target: Path,
                     before: tuple[int, int] | None) -> None:
    """Saving over a file asks "Do you want to replace it?". Answer THAT box (never the Save As box behind it),
    then make sure the file on disk really changed. If it did not, close the leftover boxes so nothing typed later
    lands in them, and say so: the old file is still there (5.0.2, from task #82)."""
    from deskagent.tools.visible_open import activate, press_into

    changed = lambda: _stamp(target) != before  # noqa: E731
    for attempt in range(2):
        confirm = _dialog(ctx, owner, REPLACE_WORDS, steps=16 if attempt == 0 else 8, strict=True,
                          not_these=(save_box.handle,))
        if confirm is not None:
            confirm = activate(ctx, confirm)
            press_into(ctx, confirm, ["alt", "y"])
        if _wait_for(ctx, changed, steps=20):
            return
    desktop = _desktop(ctx)
    for _ in range(3):  # whatever box is still open in front of the app: Escape (= No / Cancel), never Enter
        active = desktop.active_window()
        if active is None or active.handle == owner.handle or active.process.lower() != owner.process.lower():
            break
        press_into(ctx, active, ["escape"])
        ctx.token.sleep(0.4)
    raise EnvironmentProblem(f"{target.name} was NOT replaced: the “replace it?” question was not answered, so the "
                             "old file is unchanged on disk. Try again (the boxes were closed).")


def check_time_to_type(ctx: ToolContext, text: str, process: str, what: str, *, per_line_extra: int = 0) -> None:
    """Typing is slow on purpose (1-3 keys a second). Refuse to start typing something that cannot be finished in the
    time asked for (task #60 ran 30 minutes on a 15-minute job), and say how much would fit."""
    if ctx.deadline is None or ctx.speed is None:
        return
    import time

    params = ctx.speed(process)
    chars = len(text) + per_line_extra * text.count("\n")
    need = params.seconds_to_type(chars)
    if need <= 0:
        return
    left = max(0.0, ctx.deadline - time.monotonic())
    if need <= left:
        return
    per_char = params.seconds_to_type(1)
    fits = int(left / per_char) if per_char else 0
    if fits < 150:
        raise EnvironmentProblem(f"Typing {what} would take about {need / 60:.0f} minutes at human speed, and only "
                                 f"{left / 60:.0f} minutes are left. Do not start another file: stop now with a short "
                                 "summary of what was done and what is left.")
    raise EnvironmentProblem(f"Typing {what} (~{len(text)} characters) would take about {need / 60:.0f} minutes at human "
                             f"speed, but only {left / 60:.0f} minutes are left. Write a shorter version (about "
                             f"{fits} characters, with fewer comments and blank lines) or split it across files.")


def _made(ctx: ToolContext, target: Path) -> None:
    if ctx.made_files is not None:
        ctx.made_files.add(str(target.resolve()))


def _replacing(ctx: ToolContext, target: Path) -> None:
    """Replacing an existing file needs your approval, unless this same task created it (e.g. to fix a typo)."""
    if ctx.made_files is not None and str(target.resolve()) in ctx.made_files:
        return
    if target.exists() and not ctx.approved:
        raise ApprovalRequired(f"{target.name} already exists; replacing it needs your approval.",
                               action_type="destructive", summary=f"Replace the existing file {target}",
                               details={"path": str(target)})


# ───────────── folders ─────────────

class MakeFolderArgs(ToolArgs):
    path: str = Field(description="Folder to create, e.g. C:/Projects/myshop/app (in an approved coding folder "
                                  "or the DeskAgent workspace)")


def make_folder_on_screen(ctx: ToolContext, target: Path) -> list[str]:
    """Create missing folders one by one in File Explorer. Returns the names created."""
    if target.is_dir():
        return []
    missing: list[str] = []
    base = target
    while not base.exists():
        missing.insert(0, base.name)
        base = base.parent
    from deskagent.tools.visible_open import explorer_at

    from deskagent.tools.visible_open import activate, press_into, type_into

    window = explorer_at(ctx, base)  # Windows+E, the path typed in the address bar
    with _control(ctx):
        window = activate(ctx, window)
        human = _human(ctx, window.process)
        human.settle(window.rect)
        current = base
        for name in missing:
            _checkpoint(ctx)
            press_into(ctx, window, ["ctrl", "shift", "n"])
            human.settle(window.rect)
            type_into(ctx, window, name)
            press_into(ctx, window, ["enter"])
            current = current / name
            if not _wait_for(ctx, current.is_dir):
                raise EnvironmentProblem(f"File Explorer did not create the folder {current}.")
            press_into(ctx, window, ["enter"])  # open it, so the next one is made inside
            human.settle(window.rect)
        press_into(ctx, window, ["ctrl", "w"])  # close this Explorer window
    return missing


class MakeFolder(Tool):
    name = "desktop.make_folder"
    risk = "write"
    description = "Create a folder (and any missing parents) on screen in File Explorer, typing each name."
    Args = MakeFolderArgs

    def run(self, args: MakeFolderArgs, ctx: ToolContext) -> ToolResult:
        target = writable_path(ctx, args.path)
        made = make_folder_on_screen(ctx, target)
        return ToolResult(True, f"{target} {'created on screen: ' + ', '.join(made) if made else 'already existed'}.",
                          {"path": str(target)})

    def verify(self, args, result, ctx) -> bool:
        return result.ok and Path(result.data["path"]).is_dir()


# ───────────── files typed in Notepad ─────────────

def type_code_lines(ctx: ToolContext, window, content: str) -> None:
    """Type code line by line in an editor that may indent by itself: after each Enter, Shift+Home selects any
    indentation the editor added, and the line's own text (with its exact indentation) is typed over it, so the
    saved file is exactly what was meant."""
    from deskagent.tools.visible_open import press_into, type_into

    if paste_code(ctx, window):
        # 20.1, your choice (/paste on): the whole file goes in at once with Ctrl+V, in VS Code on screen. Nothing
        # VS Code does while typing can change it, and it takes seconds instead of minutes.
        from deskagent.tools.visible_open import activate, is_front

        if not is_front(ctx, window):
            window = activate(ctx, window)
        _checkpoint(ctx)
        _desktop(ctx).paste_text(content.replace("\r\n", "\n"))
        ctx.token.sleep(0.5)
        return
    lines = content.replace("\r\n", "\n").split("\n")
    for index, line in enumerate(lines):
        _checkpoint(ctx)
        if index:
            press_into(ctx, window, ["enter"])
            press_into(ctx, window, ["shift", "home"])
            if not line:
                press_into(ctx, window, ["delete"])  # an empty line: remove whatever the editor put there
                continue
        if line:
            type_into(ctx, window, line)


PASTE_KEY = "typing.code_files"  # "type" (default: key by key, at human speed) or "paste" (your choice: /paste on)


def paste_code(ctx: ToolContext, window) -> bool:
    """Code files are pasted only in VS Code, and only when you switched it on; everything else is typed."""
    if window is None or window.process.lower() != "code.exe" or ctx.code is None:
        return False
    try:
        return str(ctx.code.roots._prefs.get(PASTE_KEY, "type")) == "paste"
    except Exception:  # noqa: BLE001
        return False


DIRTY_MARKS = ("●", "*", "•")


def _wait_for_clean_untitled(ctx: ToolContext, window, seconds: float = 4.0):
    """The new file VS Code just made: "Untitled-N" in the title and not marked as changed. VS Code brings back
    unsaved files from earlier sessions; one of them in front ("● import os • Untitled-2", self-test #83 and the
    wrong __init__.py in task #82) is not the new file, and typing into it would mix old text with new."""
    desktop = _desktop(ctx)
    for _ in range(int(seconds / 0.25) + 1):
        current = next((w for w in desktop.list_windows() if w.handle == window.handle), None)
        if current is not None and "untitled" in current.title.lower() \
                and not current.title.lstrip().startswith(DIRTY_MARKS):
            return current
        ctx.token.sleep(0.25)
    return None


def _typed_into_this_file(ctx: ToolContext, window, content: str):
    """VS Code names an unsaved file after its first line. If the title shows another first line, the text went
    into a different unsaved file: stop before saving it anywhere."""
    first = next((line.strip() for line in content.replace("\r\n", "\n").split("\n") if line.strip()), "")
    current = next((w for w in _desktop(ctx).list_windows() if w.handle == window.handle), window)
    title = current.title.lower()
    if not first or "untitled" not in title:
        return current
    label = title.split("untitled", 1)[0].strip(" ●*•-—")  # VS Code shows an unsaved file's first line here
    words = [w for w in re.findall(r"[a-z0-9_]{3,}", first.lower())][:2]
    if label and words and not all(w in label for w in words):
        raise EnvironmentProblem(f"VS Code's unsaved file is “{current.title[:80]}”, which does not start with "
                                 f"what was typed (“{first[:40]}”): the text went into another unsaved file. "
                                 "Nothing was saved. Close VS Code's old unsaved files (Don't Save if they are "
                                 "not needed) and try again.")
    return current


def title_shows_file(title: str, target: Path) -> bool:
    """Does this window's title show THIS file, not another file with the same name (every project has a db.py, a
    README.md and a tests/test_db.py; task #89 typed into another project's db.py six times)?
    With DeskAgent's VS Code settings the title holds the file's full path; otherwise it holds the file name and the
    project folder's name, and both must be there."""
    text = title.lower().replace("/", "\\")
    full = str(target).lower().replace("/", "\\")
    if full in text:
        return True
    if re.search(r"[a-z]:\\", text):
        return False  # a full path is shown, and it is another file
    if target.name.lower() not in text:
        return False
    folders = [p.name.lower() for p in list(target.parents)[:3] if p.name]
    return any(f in text for f in folders)


def _wait_for_file_title(ctx: ToolContext, window, target: Path, seconds: float = 4.0):
    """The same window once its title shows ``target`` (see title_shows_file), or None."""
    desktop = _desktop(ctx)
    for _ in range(int(seconds / 0.25) + 1):
        current = next((w for w in desktop.list_windows() if w.handle == window.handle), None)
        if current is not None and title_shows_file(current.title, target):
            return current
        ctx.token.sleep(0.25)
    return None


def _wait_for_title(ctx: ToolContext, window, word: str, seconds: float = 4.0):
    """The same window once its title contains ``word`` (e.g. VS Code shows “Untitled-1 - …” for a new file),
    or None if it never does."""
    desktop = _desktop(ctx)
    for _ in range(int(seconds / 0.25) + 1):
        current = next((w for w in desktop.list_windows() if w.handle == window.handle), None)
        if current is not None and word.lower() in current.title.lower():
            return current
        ctx.token.sleep(0.25)
    return None


def _settle_saved(ctx: ToolContext, target: Path, content: str) -> None:
    """Give the app a few seconds to finish writing: the file is there and, for non-empty text, not empty."""
    def written():
        try:
            return target.is_file() and (target.stat().st_size > 0 or not content.strip())
        except OSError:
            return False
    _wait_for(ctx, written, steps=24)


def _check_saved(target: Path, content: str) -> str | None:
    """None when the saved file holds exactly ``content``, else a short description of the first difference."""
    try:
        saved = target.read_bytes().decode("utf-8-sig", errors="replace").replace("\r\n", "\n")
    except OSError as exc:
        return f"the file cannot be read after saving ({exc.strerror or exc}); the Save As may not have finished"
    wanted = content.replace("\r\n", "\n")
    if saved.rstrip("\n") == wanted.rstrip("\n"):
        return None
    at = next((i for i, (a, b) in enumerate(zip(saved, wanted)) if a != b), min(len(saved), len(wanted)))
    return (f"the saved text differs from what was meant from character {at} (saved: “{saved[at:at + 40]}”, "
            f"meant: “{wanted[at:at + 40]}”). The app may have changed something while it was typed.")


def type_file_in_notepad(ctx: ToolContext, target: Path, content: str, replacing_ok: bool = False) -> None:
    """Notepad from Start, a fresh tab, every character typed, saved through Save As, the tab closed."""
    if not replacing_ok:
        _replacing(ctx, target)
    overwrite = target.exists()
    if overwrite:
        _retype_open_file_in_notepad(ctx, target, content)
        _settle_saved(ctx, target, content)
        problem = _check_saved(target, content)
        if problem:
            raise EnvironmentProblem(f"Saved {target}, but {problem}" + _evidence(ctx, target))
        return
    make_folder_on_screen(ctx, target.parent)
    from deskagent.tools.visible_open import start_app

    from deskagent.tools.visible_open import activate, press_into, type_into

    window = start_app(ctx, "notepad")  # the cursor clicks Start, “Notepad” typed, Enter
    with _control(ctx):
        window = activate(ctx, window)
        human = _human(ctx, window.process)
        human.settle(window.rect)
        press_into(ctx, window, ["ctrl", "n"])  # a fresh tab, never someone's open note
        human.settle(window.rect)
        _checkpoint(ctx)
        type_into(ctx, window, content)
        _checkpoint(ctx)
        type_into_save_box(ctx, window, target, ["ctrl", "shift", "s"], overwrite)
    if not overwrite or (ctx.made_files and str(target.resolve()) in ctx.made_files):
        _made(ctx, target)
    _settle_saved(ctx, target, content)
    problem = _check_saved(target, content)
    if problem:
        raise EnvironmentProblem(f"Saved {target}, but {problem}" + _evidence(ctx, target))
    with _control(ctx):
        if is_front(ctx, window):
            _human(ctx, window.process).press(["ctrl", "w"])  # close the tab


def _retype_open_file_in_notepad(ctx: ToolContext, target: Path, content: str) -> None:
    """An existing file: open it in Notepad (Windows 11 Notepad switches to its tab if it is already open), select
    everything, type the new text over it, Ctrl+S, and check the file on disk changed. Replacing through Save As
    left the old README and USAGE on disk in task #82."""
    from deskagent.tools.visible_open import activate, open_in_app, press_into, type_into

    before = _stamp(target)
    window = open_in_app(ctx, "notepad", target)
    with _control(ctx):
        human = _human(ctx, window.process)
        window = activate(ctx, window)
        human.settle(window.rect)
        shown = _wait_for_title(ctx, window, target.name)
        if shown is None:
            raise EnvironmentProblem(f"{target.name} is not the file in front in Notepad, so nothing was typed.")
        window = shown
        _checkpoint(ctx)
        press_into(ctx, window, ["ctrl", "a"])
        press_into(ctx, window, ["delete"])
        type_into(ctx, window, content)
        _checkpoint(ctx)
        press_into(ctx, window, ["ctrl", "s"])
        human.settle(window.rect)
    if not _wait_for(ctx, lambda: _stamp(target) != before, steps=24):
        raise EnvironmentProblem(f"{target.name} was not saved: Ctrl+S did not change the file on disk.")
    if ctx.made_files and str(target.resolve()) in ctx.made_files:
        _made(ctx, target)


def type_file_in_vscode(ctx: ToolContext, target: Path, content: str, *, replacing_ok: bool = False,
                        check=None, plain_text: bool = False) -> None:
    """VS Code: a new file (Ctrl+N), every character typed, saved through Save As; the tab stays open.
    ``check(saved_text)`` replaces the exact comparison when given (returns a problem or None)."""
    from deskagent.tools.visible_code import ensure_project_open

    if not replacing_ok:
        _replacing(ctx, target)
    if check is None:
        ensure_project_open(ctx, target)  # VS Code with the typing-safe settings, before any code is typed
    overwrite = target.exists()
    if overwrite:
        _retype_open_file_in_vscode(ctx, target, content, plain_text=plain_text)
    else:
        _type_new_file_in_vscode(ctx, target, content)
    _settle_saved(ctx, target, content)
    if check is not None:
        try:
            problem = check(target.read_bytes().decode("utf-8-sig", errors="replace"))
        except OSError as exc:
            problem = f"the file cannot be read after saving ({exc.strerror or exc})"
    else:
        problem = _check_saved(target, content)
    if problem:
        raise EnvironmentProblem(f"Saved {target}, but {problem}" + _evidence(ctx, target))


def _retype_open_file_in_vscode(ctx: ToolContext, target: Path, content: str, plain_text: bool = False) -> None:
    """An existing file: open it in VS Code (or switch to its tab), select everything, type the new text over it and
    press Ctrl+S. Saving a new file over one that is already open in a tab fails in VS Code (task #56), so an existing
    file is never replaced through Save As."""
    from deskagent.tools.visible_code import VSCODE_PROCESSES
    from deskagent.tools.visible_open import activate, open_in_app, press_into

    open_one = next((w for w in _desktop(ctx).list_windows() if w.process.lower() in VSCODE_PROCESSES
                     and title_shows_file(w.title, target)), None)
    window = open_one if open_one is not None else open_in_app(ctx, "vs code", target)
    with _control(ctx):
        human = _human(ctx, window.process)
        window = activate(ctx, window)
        human.settle(window.rect)
        press_into(ctx, window, ["ctrl", "1"])  # the keyboard into the editor, never the chat or a side panel
        shown = _wait_for_file_title(ctx, window, target)
        if shown is None:
            current = next((w for w in _desktop(ctx).list_windows() if w.handle == window.handle), window)
            raise EnvironmentProblem(f"VS Code shows “{current.title[:90]}”, not {target}, so nothing was typed "
                                     "(another file with the same name may be open).")
        window = shown
        _checkpoint(ctx)
        if plain_text:
            # A .json tab has JSON auto-closing and suggestions that change typed text ("editor.aBrackets", extra
            # braces: tasks #56/#57/#59). Plain Text has neither: Ctrl+K M, "Plain Text", Enter.
            from deskagent.tools.visible_open import type_into

            press_into(ctx, window, ["ctrl", "k"])
            press_into(ctx, window, ["m"])
            type_into(ctx, window, "Plain Text")
            press_into(ctx, window, ["enter"])
            human.settle(window.rect)
            press_into(ctx, window, ["ctrl", "1"])
        press_into(ctx, window, ["ctrl", "home"])
        press_into(ctx, window, ["ctrl", "shift", "end"])
        press_into(ctx, window, ["delete"])
        type_code_lines(ctx, window, content)
        _checkpoint(ctx)
        press_into(ctx, window, ["ctrl", "s"])
        human.settle(window.rect)
        if ctx.made_files and str(target.resolve()) in ctx.made_files:
            _made(ctx, target)


def _type_new_file_in_vscode(ctx: ToolContext, target: Path, content: str) -> None:
    from deskagent.tools.visible_code import vscode_window
    from deskagent.tools.visible_open import activate, press_into

    overwrite = False
    make_folder_on_screen(ctx, target.parent)
    window = vscode_window(ctx)
    with _control(ctx):
        human = _human(ctx, window.process)
        window = activate(ctx, window)
        human.settle(window.rect)
        # Put the keyboard in the editor first: if the chat or a side panel has it, Ctrl+N there starts a new
        # chat instead of a new file, and the typing would go into that box.
        press_into(ctx, window, ["ctrl", "1"])
        press_into(ctx, window, ["ctrl", "n"])
        human.settle(window.rect)
        window = _wait_for_clean_untitled(ctx, window)
        if window is None:
            raise EnvironmentProblem("VS Code did not open a new, empty file (its keyboard focus is somewhere else, "
                                     "or an old unsaved file came to the front), so nothing was typed.")
        _checkpoint(ctx)
        type_code_lines(ctx, window, content)
        _checkpoint(ctx)
        window = _typed_into_this_file(ctx, window, content)
        type_into_save_box(ctx, window, target, ["ctrl", "s"], overwrite)
        _made(ctx, target)


class WriteFileArgs(ToolArgs):
    path: str = Field(description="File to create, e.g. C:/Projects/myshop/app/main.py or notes.txt")
    content: str = Field(max_length=60_000, description="The complete text; it is typed key by key")
    app: Literal["auto", "notepad", "vs code"] = Field(
        "auto", description="auto (default): code and Markdown files in VS Code, other text in Notepad. Code files "
                            "always go to VS Code")


class WriteFileOnScreen(Tool):
    name = "desktop.write_file"
    risk = "write"
    description = ("Create (or, with approval, replace) a text or code file ON SCREEN: in Notepad or VS Code, "
                   "every character typed, saved with Save As, then the saved file is checked. Missing folders are "
                   "made in File Explorer first. Typing runs at 1-3 keys a second: keep files short and focused, "
                   "and change existing files with desktop.edit_lines instead of retyping them.")
    Args = WriteFileArgs

    def run(self, args: WriteFileArgs, ctx: ToolContext) -> ToolResult:
        target = writable_path(ctx, args.path)
        if target.name.lower() == "settings.json" and target.parent.name.lower() == ".vscode":
            raise EnvironmentProblem("DeskAgent writes .vscode/settings.json itself (desktop.open_project_in_vscode "
                                     "does it). Don't write it; go on with the project's own files.")
        app = args.app
        note = ""
        if app == "notepad" and target.suffix.lower() in VSCODE_ONLY:
            # Windows 11 Notepad corrects words as they are typed ("setUp" became "setup") and restores old tabs:
            # code and Markdown go to VS Code, which DeskAgent sets up to type exactly (task #82)
            app, note = "vs code", " (code files always go to VS Code: Notepad changes typed code)"
        if app == "auto":
            open_vscode = any(w.process.lower() == "code.exe" for w in _desktop(ctx).list_windows())
            app = "vs code" if target.suffix.lower() in CODE_SUFFIXES or open_vscode else "notepad"
        check_time_to_type(ctx, args.content, "code.exe" if app == "vs code" else "notepad.exe", target.name,
                           per_line_extra=3 if app == "vs code" else 0)
        if app == "vs code":
            type_file_in_vscode(ctx, target, args.content)
        else:
            type_file_in_notepad(ctx, target, args.content)
        lines = len(args.content.replace("\r\n", "\n").splitlines())
        return ToolResult(True, f"Typed and saved {target} in {app} on screen ({lines} lines){note}.",
                          {"output_path": str(target)})


# ───────────── tables and Save As ─────────────

class TypeTableArgs(ToolArgs):
    window_title: str = Field(description="The app window, e.g. Excel or Word (title contains)")
    rows: list[list[str]] = Field(min_length=1, max_length=200,
                                  description='Rows of cells, e.g. [["City","Population"],["Nairobi","4397073"]]')


class TypeTable(Tool):
    name = "desktop.type_table"
    risk = "write"
    description = ("Type rows of cells into the selected cell of Excel (or a Word table) on screen: each cell "
                   "typed, Tab between cells, Enter after each row. Click the first cell first.")
    Args = TypeTableArgs

    def run(self, args: TypeTableArgs, ctx: ToolContext) -> ToolResult:
        window = leave_start_screen(ctx, find_window(ctx, args.window_title))
        with _control(ctx):
            from deskagent.tools.visible_open import activate, press_into, type_into

            window = activate(ctx, window)
            human = _human(ctx, window.process)
            for row in args.rows:
                for i, cell in enumerate(row):
                    _checkpoint(ctx)
                    if i:
                        press_into(ctx, window, ["tab"])
                    if cell:
                        type_into(ctx, window, str(cell))
                press_into(ctx, window, ["enter"])
            human.settle(window.rect)
        cells = sum(len(r) for r in args.rows)
        return ToolResult(True, f"Typed {len(args.rows)} row(s), {cells} cell(s) into “{window.title}”.")


class SaveAsArgs(ToolArgs):
    window_title: str = Field(description="The app window (title contains), e.g. Excel, Word or Notepad")
    path: str = Field(description="Where to save, e.g. Documents/DeskAgent/report.xlsx")


class SaveAs(Tool):
    name = "desktop.save_as"
    risk = "write"
    description = ("Save the open document on screen through the app's own Save As box (the path is typed in). "
                   "Use .xlsx for Excel, .docx for Word, .pptx for PowerPoint, .txt/.py/... for Notepad.")
    Args = SaveAsArgs

    def run(self, args: SaveAsArgs, ctx: ToolContext) -> ToolResult:
        target = writable_path(ctx, args.path)
        window = find_window(ctx, args.window_title)
        process = window.process.lower()
        expected = {"excel.exe": {".xlsx", ".xlsm", ".csv"}, "winword.exe": {".docx", ".pdf"},
                    "powerpnt.exe": {".pptx", ".pdf"}}.get(process)
        if expected and target.suffix.lower() not in expected:
            raise PermissionDenied(f"Save this {process} document as one of: {', '.join(sorted(expected))}.")
        _replacing(ctx, target)
        overwrite = target.exists()
        make_folder_on_screen(ctx, target.parent)
        keys = ["f12"] if process in ("excel.exe", "winword.exe", "powerpnt.exe") else ["ctrl", "shift", "s"]
        window = leave_start_screen(ctx, window)
        with _control(ctx):
            type_into_save_box(ctx, window, target, keys, overwrite)
        return ToolResult(True, f"Saved {target} on screen.", {"output_path": str(target)})

    def verify(self, args, result, ctx) -> bool:
        return result.ok and Path(result.data["output_path"]).stat().st_size > 0


VISIBLE_FILE_TOOLS = (MakeFolder, WriteFileOnScreen, TypeTable, SaveAs)


def register_visible_file_tools(registry: ToolRegistry) -> ToolRegistry:
    from deskagent.tools.visible_delete import DeleteFiles
    from deskagent.tools.visible_email import SendEmail, SendWhatsApp
    from deskagent.tools.visible_invoice import MakeInvoice
    from deskagent.tools.visible_popups import HandlePopup
    from deskagent.tools.visible_vision import ClickDescribed

    for tool_class in (*VISIBLE_FILE_TOOLS, DeleteFiles, SendEmail, SendWhatsApp, ClickDescribed, HandlePopup,
                       MakeInvoice):
        registry.register(tool_class())
    return registry
