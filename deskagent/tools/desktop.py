"""Desktop tools: windows, apps, UI controls, keyboard, mouse, screenshots, screen reading.

Every action that moves the mouse or types holds the desktop-control lock, so
two tasks can never fight over the keyboard, and the emergency stop takes
control away instantly. Each tool checks its own result before reporting success.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from contextlib import contextmanager
from typing import Literal

from pydantic import Field

from deskagent.computer import protection
from deskagent.computer.backend import WindowInfo
from deskagent.computer.screen import changed_fraction, has_changed, save_screenshot
from deskagent.core.errors import AgentError, EnvironmentProblem, PermissionDenied
from deskagent.humanspeed.motion import HumanInput, wait_until_responding, wait_until_stable
from deskagent.humanspeed.params import SpeedParams
from deskagent.security.file_access import resolve_user_path
from deskagent.tools.base import Tool, ToolArgs, ToolContext, ToolRegistry, ToolResult

log = logging.getLogger("deskagent.desktop")

LOCK_TIMEOUT = 30.0
INSTANT = SpeedParams(0, 0, 0, profile="instant")  # used when no speed settings are supplied (tests)
APP_WAIT = 20.0

# Friendly name → (what to start, words expected in the new window's title)
APPS: dict[str, tuple[str, tuple[str, ...]]] = {
    "notepad": ("notepad.exe", ("notepad",)),
    "calculator": ("calc.exe", ("calculator",)),
    "paint": ("mspaint.exe", ("paint",)),
    "file explorer": ("explorer.exe", ("file explorer", "home", "this pc", "quick access")),
    "excel": ("excel.exe", ("excel",)),
    "word": ("winword.exe", ("word",)),
    "powerpoint": ("powerpnt.exe", ("powerpoint",)),
    "outlook": ("outlook.exe", ("outlook",)),
    "edge": ("msedge.exe", ("edge",)),
    "chrome": ("chrome.exe", ("chrome",)),
    "vs code": ("code", ("visual studio code",)),
    "snipping tool": ("snippingtool.exe", ("snipping tool",)),
}
APP_ALIASES = {"explorer": "file explorer", "files": "file explorer", "calc": "calculator",
               "microsoft excel": "excel", "microsoft word": "word", "vscode": "vs code",
               "visual studio code": "vs code", "google chrome": "chrome", "microsoft edge": "edge"}


def _desktop(ctx: ToolContext):
    if ctx.desktop is None:
        raise EnvironmentProblem("Desktop control is not available on this computer (it needs Windows).")
    return ctx.desktop


@contextmanager
def _control(ctx: ToolContext):
    """Hold the desktop-control lock for the duration of an input action."""
    if ctx.desktop_lock is None:
        yield
        return
    with ctx.desktop_lock.hold(ctx.owner, timeout=LOCK_TIMEOUT, token=ctx.token):
        yield


def _checkpoint(ctx: ToolContext) -> None:
    """Between input actions: wait while paused; stop immediately on cancel or emergency stop."""
    if ctx.pause_gate is not None:
        ctx.pause_gate.checkpoint(ctx.token)
    ctx.token.raise_if_cancelled()
    if ctx.desktop_lock is not None:
        ctx.desktop_lock.assert_held(ctx.owner)


def _params(ctx: ToolContext, process: str | None = None) -> SpeedParams:
    if ctx.speed is None:
        return INSTANT
    return ctx.speed(process)


def _human(ctx: ToolContext, process: str | None = None) -> HumanInput:
    return HumanInput(_desktop(ctx), _params(ctx, process), ctx.token, gate=ctx.pause_gate,
                      activity=ctx.activity, on_user_input=ctx.on_user_input)


def find_window(ctx: ToolContext, title_contains: str) -> WindowInfo:
    wanted = title_contains.strip().lower()
    windows = _desktop(ctx).list_windows()
    matches = [w for w in windows if wanted in w.title.lower()]
    if not matches and " - " in wanted:
        # Document titles change while you work ("Untitled - Notepad" becomes "*print(1) - Notepad"):
        # fall back to the app's part of the title.
        app = wanted.rsplit(" - ", 1)[-1].strip()
        matches = [w for w in windows if app and w.title.lower().endswith(app)]
    if not matches:
        titles = "; ".join(f"“{w.title}”" for w in windows[:12]) or "none"
        raise EnvironmentProblem(f"No open window title contains “{title_contains}”. Open windows: {titles}")
    matches.sort(key=lambda w: (not w.active, w.state == "minimized", len(w.title)))
    window = matches[0]
    protection.check_window(window.process, window.title)
    return window


def _squash(text: str) -> str:
    return "".join(text.split()).lower()


def _ocr_contains(image, expected: str) -> bool:
    """Is (most of) the typed text visible on screen? Tolerates small OCR misreads."""
    from difflib import SequenceMatcher

    from deskagent.computer.ocr import read_text

    tail = _squash(expected)[-24:]
    seen = _squash(read_text(image))
    if not tail or not seen:
        return False
    if tail in seen:
        return True
    match = SequenceMatcher(None, seen, tail).find_longest_match(0, len(seen), 0, len(tail))
    return match.size >= max(4, int(len(tail) * 0.8))


def _confirm_typed(ctx: ToolContext, window: WindowInfo, text: str, before) -> tuple[bool, str, str]:
    """Check typed text really arrived: read it back (waiting briefly for the app), else look at the screen."""
    desktop = _desktop(ctx)
    expected = text.replace("\r\n", "\n").strip()
    tail = expected[-200:]
    readable = False
    sample = ""
    deadline = time.monotonic() + 2.0
    while True:
        candidates = [t for t in [desktop.focused_text(), *desktop.window_texts(window.handle)] if t]
        if candidates:
            readable = True
            sample = candidates[0].replace("\r", " ").replace("\n", " ")[-60:]
            for candidate in candidates:
                if tail in candidate.replace("\r\n", "\n").replace("\r", "\n"):
                    return True, "read back from the field", sample
        if time.monotonic() >= deadline:
            break
        ctx.token.sleep(0.25)
    after = desktop.screenshot(window.rect)
    try:
        if _ocr_contains(after, expected):
            return True, "seen on screen", sample
    except EnvironmentProblem:
        pass  # OCR not installed
    if not readable and has_changed(before, after):
        return True, "screen changed (the text itself could not be read)", sample
    return False, "read back from the field" if readable else "looked for it on screen", sample


def is_own_box(desktop, active: WindowInfo, window: WindowInfo) -> bool:
    """Is ``active`` the window itself, or a box that window opened (Save As, "Save changes?")? Such a box is the
    app's own, so keys sent to it stay inside the app the agent is working in."""
    if active.handle == window.handle:
        return True
    if active.process.lower() != window.process.lower():
        return False
    owner_of = getattr(desktop, "owner_of", None)
    if owner_of is None:
        return False
    try:
        return owner_of(active.handle) == window.handle
    except Exception:  # noqa: BLE001
        return False


def _focus(ctx: ToolContext, window: WindowInfo) -> WindowInfo:
    desktop = _desktop(ctx)
    desktop.focus(window.handle)
    active = desktop.active_window()
    if active is None or not is_own_box(desktop, active, window):
        raise EnvironmentProblem(f"Could not bring “{window.title}” to the front (Windows may have blocked "
                                 "it, or the screen is locked).")
    return active


def console_typist(ctx: ToolContext):
    """Screen mode: type a command into the terminal window DeskAgent just opened, key by key, then Enter.
    Only DeskAgent's own terminal (found by its unique title) is typed into; other terminals stay protected,
    and that terminal runs nothing but the exact command DeskAgent checked."""

    def type_command(marker: str, line: str) -> None:
        desktop = _desktop(ctx)
        window = None
        for _ in range(60):
            window = next((w for w in desktop.list_windows() if marker in w.title), None)
            if window is not None:
                break
            ctx.token.sleep(0.25)
        if window is None:
            raise EnvironmentProblem("The terminal window did not open, so the command was not typed.")
        from deskagent.tools.visible_open import activate, press_into, type_into

        with _control(ctx):
            window = activate(ctx, window)  # the cursor clicks the terminal's title bar
            _human(ctx, window.process).settle(window.rect)
            type_into(ctx, window, line)    # stops at once if the terminal loses the keyboard
            press_into(ctx, window, ["enter"])

    return type_command


def point_at_window(ctx: ToolContext, handle: int | None) -> None:
    """Screen mode: glide the cursor to a window's title bar so the user sees where the work is happening.
    Only moves; never clicks. Failing to find the window is harmless."""
    if not handle or ctx.desktop is None:
        return
    try:
        window = next((w for w in _desktop(ctx).list_windows() if w.handle == handle), None)
        if window is None:
            return
        left, top, right, bottom = window.rect
        if right > left and bottom > top:
            with _control(ctx):
                _human(ctx, window.process).move((left + right) // 2, top + min(15, (bottom - top) // 2))
    except AgentError:
        raise
    except Exception:  # noqa: BLE001
        log.debug("could not point at window %s", handle, exc_info=True)


# ───────────── read-only ─────────────

class ListWindows(Tool):
    name = "desktop.list_windows"
    description = "List the open windows (title, program, minimised/maximised, which one is active)."

    def run(self, args: ToolArgs, ctx: ToolContext) -> ToolResult:
        windows = _desktop(ctx).list_windows()
        lines = [w.describe() for w in windows]
        return ToolResult(True, f"{len(windows)} open window(s):\n" + "\n".join(lines),
                          {"titles": [w.title for w in windows]})


class ScreenshotArgs(ToolArgs):
    window_title: str | None = Field(default=None, description="Capture only this window (title contains). Omit for the whole screen.")


class Screenshot(Tool):
    name = "desktop.screenshot"
    description = "Save a screenshot of the whole screen or one window and return the file path."
    Args = ScreenshotArgs

    def run(self, args: ScreenshotArgs, ctx: ToolContext) -> ToolResult:
        desktop = _desktop(ctx)
        region, label = None, "screen"
        if args.window_title:
            window = find_window(ctx, args.window_title)
            region, label = window.rect, window.title
        image = desktop.screenshot(region)
        if ctx.artifacts is None:
            raise EnvironmentProblem("No folder configured for screenshots.")
        path = save_screenshot(image, ctx.artifacts, label)
        return ToolResult(True, f"Saved a {image.width}×{image.height} screenshot to {path}",
                          {"path": str(path), "width": image.width, "height": image.height})

    def verify(self, args, result, ctx) -> bool:
        from pathlib import Path

        return result.ok and Path(result.data["path"]).stat().st_size > 0


class ReadScreenArgs(ToolArgs):
    window_title: str | None = Field(default=None, description="Read only this window (title contains). Omit for the whole screen.")


class ReadScreen(Tool):
    name = "desktop.read_screen"
    description = ("Read the text visible on screen or in one window (OCR). Use it to check what an app "
                   "shows after an action.")
    Args = ReadScreenArgs

    def run(self, args: ReadScreenArgs, ctx: ToolContext) -> ToolResult:
        from deskagent.computer.ocr import read_text

        desktop = _desktop(ctx)
        region = None
        if args.window_title:
            window = find_window(ctx, args.window_title)
            if not window.active or window.state == "minimized":
                with _control(ctx):
                    window = _focus(ctx, window)
            region = window.rect
        text = read_text(desktop.screenshot(region))
        where = f"“{args.window_title}”" if args.window_title else "the screen"
        if not text.strip():
            return ToolResult(True, f"No readable text found in {where}.", {"text": ""})
        return ToolResult(True, f"Text visible in {where}:\n{text[:6000]}", {"text": text})


class ListControlsArgs(ToolArgs):
    window_title: str = Field(description="Window whose buttons, fields and menus to list (title contains).")
    limit: int = Field(default=80, ge=5, le=300)


class ListControls(Tool):
    name = "desktop.list_controls"
    description = ("List the buttons, text fields, menus and other controls of a window by name. Use this "
                   "before clicking, so you click controls by name instead of by coordinates.")
    Args = ListControlsArgs

    def run(self, args: ListControlsArgs, ctx: ToolContext) -> ToolResult:
        window = find_window(ctx, args.window_title)
        controls = _desktop(ctx).controls(window.handle, args.limit)
        lines = [c.describe() for c in controls]
        return ToolResult(True, f"Controls in “{window.title}” ({len(controls)} shown):\n" + "\n".join(lines),
                          {"names": [c.name for c in controls]})

# ───────────── actions ─────────────


class OpenAppArgs(ToolArgs):
    app: str = Field(description="Any app's name as shown in Start (e.g. excel, vs code, Loggy3, Zoom), or a folder "
                                 "path to open in File Explorer.")


class OpenApp(Tool):
    name = "desktop.open_app"
    risk = "write"
    description = ("Open ANY installed application by its name as shown in Start (Excel, Loggy3, Spotify, Zoom…): "
                   "an open window of it is brought to the front, otherwise its taskbar button, Start or its desktop "
                   "icon is used. Or give a folder path to open it in File Explorer.")
    Args = OpenAppArgs

    def run(self, args: OpenAppArgs, ctx: ToolContext) -> ToolResult:
        desktop = _desktop(ctx)
        key = APP_ALIASES.get(args.app.strip().lower(), args.app.strip().lower())
        raw = args.app.strip()
        looks_like_path = "/" in raw or "\\" in raw or (len(raw) > 1 and raw[1] == ":") or raw.startswith("~")
        if key not in APPS and not looks_like_path and not resolve_user_path(raw, ctx.home).is_dir():
            from deskagent.tools.visible_apps import open_any_app

            window, how = open_any_app(ctx, raw)  # 3.0: any app, not only the ones DeskAgent knows by name
            return ToolResult(True, f"Opened {raw} ({how}): {window.describe()}",
                              {"handle": window.handle, "title": window.title, "new": True, "ready": True})
        if key in APPS:
            target, keywords = APPS[key]
            label = key
        else:
            folder = ctx.policy.check_read(resolve_user_path(args.app, ctx.home))
            if not folder.is_dir():
                raise EnvironmentProblem(f"“{args.app}” is not a known app or an existing folder. "
                                         f"Known apps: {', '.join(APPS)}.")
            target, keywords, label = str(folder), (folder.name.lower(),), f"folder {folder}"
        if ctx.visible_pointer:  # Screen mode: Start menu / File Explorer, like a person
            from deskagent.tools import visible_open

            if key in APPS:
                window = visible_open.start_app(ctx, key)
                how = "from Start" if key != "file explorer" else "with Windows+E"
                from deskagent.tools.visible_files import leave_start_screen, on_start_screen

                if on_start_screen(window):
                    window = leave_start_screen(ctx, window)  # a blank workbook, not the start screen
                    how += ", blank document"
            else:
                window = visible_open.explorer_at(ctx, Path(target))
                how = "in File Explorer"
            return ToolResult(True, f"Opened {label} {how}: {window.describe()}",
                              {"handle": window.handle, "title": window.title, "new": True, "ready": True})
        before = {w.handle for w in desktop.list_windows()}
        with _control(ctx):
            desktop.launch(target)
            deadline = time.monotonic() + APP_WAIT
            while time.monotonic() < deadline:
                ctx.token.sleep(0.5)
                for window in desktop.list_windows():
                    if window.handle not in before and any(k in window.title.lower() for k in keywords):
                        params = _params(ctx, window.process)
                        responding = wait_until_responding(desktop, window.handle, ctx.token, params.ready_timeout)
                        ready = responding and wait_until_stable(desktop, window.rect, ctx.token,
                                                                 params.ready_timeout)
                        state = "ready" if ready else "open (still loading or redrawing)"
                        return ToolResult(True, f"Opened {label}: window {window.describe()}, {state}",
                                          {"handle": window.handle, "title": window.title, "new": True,
                                           "ready": ready})
        existing = [w for w in desktop.list_windows() if any(k in w.title.lower() for k in keywords)]
        if existing:
            return ToolResult(True, f"{label} is open: {existing[0].describe()} (no new window appeared; "
                                    "it may have reused an existing one)",
                              {"handle": existing[0].handle, "title": existing[0].title, "new": False})
        return ToolResult(False, f"Started {label}, but no window appeared within {APP_WAIT:.0f} seconds.")

    def verify(self, args, result, ctx) -> bool:
        return result.ok and any(w.handle == result.data["handle"] for w in _desktop(ctx).list_windows())


# 3.0: any file opens in its usual program, except files that RUN something when double-clicked. Apps are opened
# with desktop.open_app (Start, taskbar, desktop), never by running a program file.
RUNNABLE = frozenset({".exe", ".com", ".bat", ".cmd", ".ps1", ".psm1", ".psd1", ".vbs", ".vbe", ".js", ".jse",
                      ".wsf", ".wsh", ".msi", ".msp", ".mst", ".scr", ".pif", ".hta", ".cpl", ".reg", ".lnk", ".url",
                      ".jar", ".py", ".pyw", ".pyz", ".sh", ".appref-ms", ".msc", ".application", ".gadget", ".inf",
                      ".scf", ".dll", ".sys", ".drv", ".ocx", ".appx", ".msix", ".appxbundle", ".msixbundle"})


class OpenFileArgs(ToolArgs):
    path: str = Field(description="Document to show, e.g. a report the agent just created")


class OpenFile(Tool):
    name = "desktop.open_file"
    risk = "write"
    description = ("Open any file (document, spreadsheet, PDF, picture, video, web page…) in its usual program so "
                   "the user can see it. Files that run a program (.exe, .bat, .py…) are not opened this way.")
    Args = OpenFileArgs

    def run(self, args: OpenFileArgs, ctx: ToolContext) -> ToolResult:
        desktop = _desktop(ctx)
        path = ctx.policy.check_read(resolve_user_path(args.path, ctx.home))
        if not path.is_file():
            raise EnvironmentProblem(f"File not found: {path}")
        if path.suffix.lower() in RUNNABLE or not path.suffix:
            raise PermissionDenied(f"{path.name} would run a program, so it is not opened this way. Open apps with "
                                   "desktop.open_app; scripts run with code.run.")
        if ctx.visible_pointer:  # Screen mode: File Explorer, double-click the file
            from deskagent.tools import visible_open

            window = visible_open.open_file_in_explorer(ctx, path)
            if window is None:
                return ToolResult(False, f"Double-clicked {path.name} in File Explorer, but no window showing it "
                                         "appeared.")
            return ToolResult(True, f"Opened {path.name} from File Explorer: {window.describe()}",
                              {"handle": window.handle})
        before = {w.handle for w in desktop.list_windows()}
        stem = path.stem.lower()
        with _control(ctx):
            desktop.launch(str(path))
            deadline = time.monotonic() + APP_WAIT
            while time.monotonic() < deadline:
                ctx.token.sleep(0.5)
                for window in desktop.list_windows():
                    if stem[:40] in window.title.lower() and (window.handle not in before or window.active):
                        params = _params(ctx, window.process)
                        ready = wait_until_stable(desktop, window.rect, ctx.token, params.ready_timeout)
                        return ToolResult(True, f"Opened {path.name}: {window.describe()}"
                                                f"{'' if ready else ' (still loading)'}", {"handle": window.handle})
        return ToolResult(False, f"Asked Windows to open {path.name}, but no window showing it appeared.")

    def verify(self, args, result, ctx) -> bool:
        return result.ok and any(w.handle == result.data["handle"] for w in _desktop(ctx).list_windows())


class FocusArgs(ToolArgs):
    window_title: str = Field(description="Part of the window title, e.g. Notepad or Book1 - Excel.")


class FocusWindow(Tool):
    name = "desktop.focus_window"
    risk = "write"
    description = "Bring a window to the front so it receives typing and clicks."
    Args = FocusArgs

    def run(self, args: FocusArgs, ctx: ToolContext) -> ToolResult:
        window = find_window(ctx, args.window_title)
        with _control(ctx):
            active = _focus(ctx, window)
            if ctx.visible_pointer:  # Screen mode: show where the work is happening
                left, top, right, bottom = active.rect
                if right > left and bottom > top:
                    _human(ctx, active.process).move((left + right) // 2, top + min(15, (bottom - top) // 2))
        return ToolResult(True, f"{active.describe()} is now in front.", {"handle": active.handle})

    def verify(self, args, result, ctx) -> bool:
        active = _desktop(ctx).active_window()
        return result.ok and active is not None and active.handle == result.data["handle"]


class TaskbarArgs(ToolArgs):
    name: str = Field(description="The app's name as on its taskbar button, e.g. Loggy3 or Visual Studio Code")


class ClickTaskbar(Tool):
    name = "desktop.click_taskbar"
    risk = "write"
    description = ("Click an app's button on the Windows taskbar, like a person: a pinned app starts, a running one "
                   "comes to the front (also apps whose window is not listed). Terminals and system tools are refused.")
    Args = TaskbarArgs

    def run(self, args: TaskbarArgs, ctx: ToolContext) -> ToolResult:
        from deskagent.tools.visible_apps import click_taskbar_button, taskbar_buttons

        window = click_taskbar_button(ctx, args.name)
        if window is None:
            _bar, buttons = taskbar_buttons(ctx)
            names = ", ".join(sorted({c.name for c, _n in buttons})[:20]) or "none found"
            return ToolResult(False, f"No taskbar button for “{args.name}” brought up a window. Taskbar buttons: "
                                     f"{names}.")
        return ToolResult(True, f"Clicked {args.name} on the taskbar: {window.describe()} is in front.",
                          {"handle": window.handle, "title": window.title})


class WindowStateArgs(ToolArgs):
    window_title: str
    state: Literal["minimized", "maximized", "normal"]


class SetWindowState(Tool):
    name = "desktop.window_state"
    risk = "write"
    description = "Minimise, maximise or restore (normal) a window."
    Args = WindowStateArgs

    def run(self, args: WindowStateArgs, ctx: ToolContext) -> ToolResult:
        window = find_window(ctx, args.window_title)
        with _control(ctx):
            _desktop(ctx).set_state(window.handle, args.state)
        return ToolResult(True, f"“{window.title}” set to {args.state}.", {"handle": window.handle})

    def verify(self, args, result, ctx) -> bool:
        return result.ok and _desktop(ctx).window_state(result.data["handle"]) == args.state


class CloseWindowArgs(ToolArgs):
    window_title: str = Field(description="Part of the window's title, e.g. Notepad or Google Chrome")


def close_visibly(ctx: ToolContext, window: WindowInfo) -> ToolResult:
    """Close a window the way a person does: the cursor goes to its X and clicks (Screen mode), then wait for it to
    go. If the app asks whether to save, the window stays open and nothing is discarded."""
    desktop = _desktop(ctx)
    with _control(ctx):
        button = None
        if ctx.visible_pointer:  # Screen mode: move the cursor to the window's X and click it
            window = _focus(ctx, window)
            try:
                button = next((c for c in desktop.controls(window.handle, limit=60)
                               if c.name.strip().lower() in ("close", "close window") and c.control_type == "Button"
                               and c.rect[2] > c.rect[0]), None)
            except Exception:  # noqa: BLE001
                button = None
        if button is not None:
            _human(ctx, window.process).click((button.rect[0] + button.rect[2]) // 2,
                                              (button.rect[1] + button.rect[3]) // 2, "left", 1,
                                              expect_process=window.process)
        else:
            desktop.close(window.handle)
        for _ in range(16):
            ctx.token.sleep(0.25)
            if all(w.handle != window.handle for w in desktop.list_windows()):
                return ToolResult(True, f"Closed “{window.title}”.", {"closed": True, "title": window.title})
    asking = [w for w in desktop.list_windows() if w.process == window.process and w.handle != window.handle]
    extra = f" It is asking: {asking[0].describe()}." if asking else ""
    return ToolResult(False, f"“{window.title}” is still open (it may be asking whether to save your work).{extra} "
                             "Nothing was discarded.", {"closed": False})


class CloseWindow(Tool):
    name = "desktop.close_window"
    risk = "write"
    description = ("Close a window, like clicking its X. If the app asks whether to save, the window stays open and "
                   "you are told; choosing “Don't save” needs the user's approval.")
    Args = CloseWindowArgs

    def run(self, args: CloseWindowArgs, ctx: ToolContext) -> ToolResult:
        return close_visibly(ctx, find_window(ctx, args.window_title))


class ClickControlArgs(ToolArgs):
    window_title: str
    control_name: str = Field(description="The control's name as shown by desktop.list_controls.")
    control_type: str | None = Field(default=None, description="Optional, e.g. Button, MenuItem, Edit.")


def _visible_target(desktop, window, args):
    """The control to click with the real cursor (exact name first, then a partial match), or None."""
    try:
        found = desktop.controls(window.handle, limit=300)
    except Exception:  # noqa: BLE001  - fall back to the invisible way
        return None
    wanted = args.control_name.strip().lower()
    usable = [c for c in found if c.name and c.enabled and c.rect != (0, 0, 0, 0)
              and c.rect[2] > c.rect[0] and c.rect[3] > c.rect[1]
              and (not args.control_type or c.control_type == args.control_type)]
    exact = [c for c in usable if c.name.strip().lower() == wanted]
    partial = [c for c in usable if wanted in c.name.lower()]
    return (exact or partial or [None])[0]


class ClickControl(Tool):
    name = "desktop.click_control"
    risk = "write"
    description = "Click a button, menu item, tab or other control in a window by its name."
    Args = ClickControlArgs

    def run(self, args: ClickControlArgs, ctx: ToolContext) -> ToolResult:
        protection.check_control_name(args.control_name, approved=ctx.approved)
        desktop = _desktop(ctx)
        window = find_window(ctx, args.window_title)
        with _control(ctx):
            window = _focus(ctx, window)
            before = desktop.screenshot(window.rect)
            _checkpoint(ctx)
            target = _visible_target(desktop, window, args) if ctx.visible_pointer else None
            if ctx.visible_pointer and target is None:
                raise EnvironmentProblem(
                    f"“{args.control_name}” is not visible on screen in “{window.title}”. Use desktop.look to see "
                    "the window, then desktop.click_at the right spot (or open the menu that contains it first).")
            if target is not None:
                # Screen mode: move the real cursor to the control and click it, like a person
                protection.check_control_name(target.name, approved=ctx.approved)
                cx, cy = (target.rect[0] + target.rect[2]) // 2, (target.rect[1] + target.rect[3]) // 2
                human = _human(ctx, window.process)
                human.click(cx, cy, "left", 1, expect_process=window.process)
                control = target
            else:
                # the real name is checked BEFORE clicking, in case "Se" matched "Send"
                control = desktop.invoke_control(
                    window.handle, args.control_name, args.control_type,
                    check=lambda info: protection.check_control_name(info.name, approved=ctx.approved))
            _human(ctx, window.process).settle(window.rect)
            after = desktop.screenshot(window.rect)
        changed = has_changed(before, after)
        return ToolResult(True, f"Clicked {control.describe()} in “{window.title}”. Screen changed: "
                                f"{'yes' if changed else 'no'}.", {"changed": changed})


class TypeTextArgs(ToolArgs):
    window_title: str = Field(description="Window to type into (title contains). Its focused field receives the text.")
    text: str = Field(min_length=1, max_length=20_000)
    replace_all: bool = Field(default=False, description="Select everything in the field first (Ctrl+A), so the text replaces it.")
    method: Literal["auto", "paste", "type"] = Field(
        default="auto", description="auto (recommended) follows the speed settings: short text is typed, long "
                                    "text pasted; type presses each key, for fields that refuse pasting.")


class TypeText(Tool):
    name = "desktop.type_text"
    risk = "write"
    description = "Type text into the focused field of a window (Notepad, a form field, a cell...)."
    Args = TypeTextArgs

    def run(self, args: TypeTextArgs, ctx: ToolContext) -> ToolResult:
        desktop = _desktop(ctx)
        window = find_window(ctx, args.window_title)
        if "settings.json" in window.title.lower() or "settings.json" in args.window_title.lower():
            raise EnvironmentProblem("Don't type into settings.json: DeskAgent sets up the project's VS Code settings "
                                     "itself when the project is opened. Close that window without saving and go on "
                                     "with the project's own files.")
        with _control(ctx):
            if ctx.visible_pointer:  # Screen mode: click the window to the front; type only while it stays there
                from deskagent.tools.visible_open import activate, press_into, type_into

                window = activate(ctx, window)
            else:
                window = _focus(ctx, window)
            before = desktop.screenshot(window.rect)
            human = _human(ctx, window.process)
            if args.replace_all:
                if ctx.visible_pointer:
                    press_into(ctx, window, ["ctrl", "a"])
                else:
                    human.press(["ctrl", "a"])
            _checkpoint(ctx)
            if ctx.visible_pointer:  # Screen mode: every key is pressed, never pasted
                type_into(ctx, window, args.text)
                used = "typed"
            elif args.method == "paste":
                human.paste(args.text)
                used = "pasted"
            elif args.method == "type":
                human.type(args.text)
                used = "typed"
            else:
                used = human.enter_text(args.text)
            _checkpoint(ctx)
            found, how, sample = _confirm_typed(ctx, window, args.text, before)
            how = f"{used}; {how}"
        detail = "" if found or not sample else f" The field shows: “{sample}”."
        return ToolResult(found, f"Typed {len(args.text)} characters into “{window.title}”. Check: {how}: "
                                 f"{'OK' if found else 'NOT FOUND'}.{detail}", {"verified": found})

    def verify(self, args, result, ctx) -> bool:
        return result.ok and result.data.get("verified", False)


class PressKeysArgs(ToolArgs):
    window_title: str
    keys: str = Field(description="One key or a combination, e.g. enter, tab, ctrl+s, ctrl+n, alt+tab.")


class PressKeys(Tool):
    name = "desktop.press_keys"
    risk = "write"
    description = "Press a key or keyboard shortcut in a window (e.g. ctrl+s to save, enter, tab)."
    Args = PressKeysArgs

    def run(self, args: PressKeysArgs, ctx: ToolContext) -> ToolResult:
        keys = protection.normalise_keys(args.keys)
        desktop = _desktop(ctx)
        window = find_window(ctx, args.window_title)
        with _control(ctx):
            if ctx.visible_pointer:
                from deskagent.tools.visible_open import activate, press_into

                window = activate(ctx, window)
            else:
                window = _focus(ctx, window)
            before = desktop.screenshot(window.rect)
            _checkpoint(ctx)
            human = _human(ctx, window.process)
            if ctx.visible_pointer:
                press_into(ctx, window, keys)
            else:
                human.press(keys)
            human.settle(window.rect)
            after = desktop.screenshot(window.rect)
        changed = has_changed(before, after)
        return ToolResult(True, f"Pressed {'+'.join(keys)} in “{window.title}”. Screen changed: "
                                f"{'yes' if changed else 'no'}.", {"changed": changed})


class ClickAtArgs(ToolArgs):
    x: int = Field(ge=-32000, le=32000)
    y: int = Field(ge=-32000, le=32000)
    button: Literal["left", "right", "middle"] = "left"
    double: bool = False
    window_title: str | None = Field(default=None, description="The app you mean to click in (e.g. Excel). "
                                     "The click is refused if the spot is outside it or covered by another app.")


class ClickAt(Tool):
    name = "desktop.click_at"
    risk = "write"
    description = ("Click at screen coordinates. Only use this when a control has no name; prefer "
                   "desktop.click_control. Coordinates come from list_controls or the screen size.")
    Args = ClickAtArgs

    def run(self, args: ClickAtArgs, ctx: ToolContext) -> ToolResult:
        desktop = _desktop(ctx)
        if ctx.visible_pointer and not args.window_title:
            raise EnvironmentProblem("Say which app this click is meant for (window_title, e.g. Excel), so a click "
                                     "can never land in the wrong window. Nothing was clicked.")
        if args.window_title:
            intended = find_window(ctx, args.window_title)
            left, top, right, bottom = intended.rect
            if not (left <= args.x < right and top <= args.y < bottom):
                raise EnvironmentProblem(f"({args.x}, {args.y}) is outside “{intended.title}”, which spans "
                                         f"({left}, {top})–({right}, {bottom}). Nothing was clicked; desktop.look "
                                         "again for the right spot.")
        window = desktop.window_at(args.x, args.y)
        if window is None:
            raise EnvironmentProblem(f"Nothing is on screen at ({args.x}, {args.y}).")
        if args.window_title and window.process.lower() != intended.process.lower():
            raise EnvironmentProblem(f"({args.x}, {args.y}) is covered by {window.describe()}, not "
                                     f"“{intended.title}”. Nothing was clicked.")
        protection.check_window(window.process, window.title)
        control = desktop.control_at(args.x, args.y)
        if control is not None:
            protection.check_control_name(control.name, approved=ctx.approved)
        with _control(ctx):
            before = desktop.screenshot(window.rect)
            _checkpoint(ctx)
            human = _human(ctx, window.process)
            human.click(args.x, args.y, args.button, 2 if args.double else 1, expect_process=window.process)
            human.settle(window.rect)
            after = desktop.screenshot(window.rect)
        fraction = changed_fraction(before, after)
        target = control.describe() if control else "an unnamed spot"
        return ToolResult(True, f"Clicked {target} in “{window.title}” at ({args.x}, {args.y}) (cursor landed "
                                f"{human.last_error or 0:.0f} px from the target). Screen changed: "
                                f"{'yes' if fraction > 0.002 else 'no'}.",
                          {"changed": fraction > 0.002, "cursor_error_px": human.last_error})

    def verify(self, args, result, ctx) -> bool:
        # A coordinate click proves nothing unless something visibly happened.
        return result.ok and result.data.get("changed", False)


class ScrollArgs(ToolArgs):
    window_title: str
    amount: int = Field(ge=-50, le=50, description="Positive scrolls up, negative scrolls down (in wheel notches).")


class Scroll(Tool):
    name = "desktop.scroll"
    risk = "write"
    description = "Scroll inside a window with the mouse wheel."
    Args = ScrollArgs

    def run(self, args: ScrollArgs, ctx: ToolContext) -> ToolResult:
        desktop = _desktop(ctx)
        window = find_window(ctx, args.window_title)
        left, top, right, bottom = window.rect
        with _control(ctx):
            window = _focus(ctx, window)
            before = desktop.screenshot(window.rect)
            _checkpoint(ctx)
            human = _human(ctx, window.process)
            human.scroll(args.amount, (left + right) // 2, (top + bottom) // 2)
            human.settle(window.rect)
            after = desktop.screenshot(window.rect)
        changed = has_changed(before, after)
        return ToolResult(True, f"Scrolled {args.amount} in “{window.title}”. Content moved: "
                                f"{'yes' if changed else 'no (already at the end?)'}.", {"changed": changed})


DESKTOP_TOOLS = (CloseWindow, ListWindows, Screenshot, ReadScreen, ListControls, OpenApp, OpenFile, FocusWindow,
                 ClickTaskbar, SetWindowState,
                 ClickControl, TypeText, PressKeys, ClickAt, Scroll)


def register_desktop_tools(registry: ToolRegistry) -> ToolRegistry:
    for tool_class in DESKTOP_TOOLS:
        registry.register(tool_class())
    return registry


__all__ = ["register_desktop_tools", "find_window", "APPS", "PermissionDenied"]
