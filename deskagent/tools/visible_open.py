"""Screen mode: open apps, folders, files and web pages the way a person does, never through Windows directly.

- An app: press the Windows key, type its name, press Enter (File Explorer: Windows+E).
- A folder: File Explorer, click into the address bar (Ctrl+L), type the path, Enter.
- A file: go to its folder in File Explorer and double-click it with the cursor.
- A file in a chosen app: open the app, then its Open box (Ctrl+O, or Ctrl+F12 in Office), type the path, Enter.
- A web page: a browser window, a new tab (Ctrl+T), the address typed, Enter.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

from deskagent.computer.backend import WindowInfo
from deskagent.core.errors import EnvironmentProblem
from deskagent.tools.base import ToolContext
from deskagent.tools.desktop import _checkpoint, _control, _desktop, _human

APP_WAIT = 25.0  # seconds for an app's window to appear

# app key -> (what to type in Start, the app's process names)
START_NAMES: dict[str, tuple[str, frozenset[str]]] = {
    "notepad": ("Notepad", frozenset({"notepad.exe"})),
    "calculator": ("Calculator", frozenset({"calculatorapp.exe", "calculator.exe", "applicationframehost.exe"})),
    "paint": ("Paint", frozenset({"mspaint.exe"})),
    "excel": ("Excel", frozenset({"excel.exe"})),
    "word": ("Word", frozenset({"winword.exe"})),
    "powerpoint": ("PowerPoint", frozenset({"powerpnt.exe"})),
    "outlook": ("Outlook", frozenset({"outlook.exe", "olk.exe"})),
    "edge": ("Microsoft Edge", frozenset({"msedge.exe"})),
    "chrome": ("Google Chrome", frozenset({"chrome.exe"})),
    "vs code": ("Visual Studio Code", frozenset({"code.exe"})),
    "snipping tool": ("Snipping Tool", frozenset({"snippingtool.exe"})),
}
_log = logging.getLogger("deskagent.typing")
OPEN_KEYS = {"excel": ["ctrl", "f12"], "word": ["ctrl", "f12"], "powerpoint": ["ctrl", "f12"]}  # else Ctrl+O
BROWSERS = frozenset({"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe"})


def is_front(ctx: ToolContext, window: WindowInfo) -> bool:
    """The window has the keyboard, or a box it opened itself does (Save As, "Save changes?")."""
    from deskagent.tools.desktop import is_own_box

    desktop = _desktop(ctx)
    active = desktop.active_window()
    return active is not None and is_own_box(desktop, active, window)


def activate(ctx: ToolContext, window: WindowInfo) -> WindowInfo:
    """Bring a window to the front the way a person does: the cursor goes to its title bar and clicks. Only if
    something covers that spot is Windows asked directly. Raises (and nothing is typed) if the window still is
    not in front, so keys can never land in another app. Call while holding the desktop lock."""
    desktop = _desktop(ctx)
    if is_front(ctx, window):
        return window
    human = _human(ctx, window.process)
    left, top, right, bottom = window.rect
    if right - left > 260 and bottom - top > 40:
        x, y = left + int((right - left) * 0.72), top + 10   # empty title-bar space, clear of menus and buttons
        x = min(x, right - 220)
        under = desktop.window_at(x, y)
        if under is not None and under.handle == window.handle:
            human.click(x, y, "left", 1)
        else:  # covered by another window: ask Windows, then show the cursor on it
            desktop.focus(window.handle)
            human.move(x, y)
    else:
        desktop.focus(window.handle)
    if _wait(ctx, lambda: is_front(ctx, window), 3):
        return window
    raise EnvironmentProblem(f"Could not bring “{window.title}” to the front (another window kept the keyboard), "
                             "so nothing was typed.")


def type_into(ctx: ToolContext, window: WindowInfo, text: str, chunk: int = 24) -> None:
    """Type ``text`` key by key, checking before every few keys that ``window`` is still in front; if it is
    not, typing stops at once instead of going into another app."""
    human = _human(ctx, window.process)
    caps = getattr(_desktop(ctx), "caps_lock_on", None)
    if caps is not None and caps():  # with Caps Lock on, every letter would come out with the wrong case
        press_into(ctx, window, ["capslock"])
        if caps():
            raise EnvironmentProblem("Caps Lock is on and could not be turned off, so nothing was typed.")
    recovered = stalls = 0
    text = text.replace("\r\n", "\n")
    start = 0
    while start < len(text):
        _checkpoint(ctx)
        if not is_front(ctx, window):
            thief = _desktop(ctx).active_window()
            if recovered < MAX_FOCUS_RECOVERIES and _passing_interruption(window, thief):
                # 6.0: a notification, Start/search, DeskAgent's own window or a popup of the same app took the
                # keyboard for a moment (tasks #82: VS Code at 24 of 49 characters, the terminal at 504 of 613).
                # Bring the window back with the cursor and carry on exactly where typing stopped.
                ctx.token.sleep(FOCUS_SETTLE)
                try:
                    window = activate(ctx, window)
                except EnvironmentProblem:
                    pass
                if is_front(ctx, window):
                    recovered += 1
                    _log.info("Typing resumed in %s at %d of %d characters (%s had come in front)",
                              window.title[:60], start, len(text), thief.process if thief is not None else "nothing")
                    continue
            who = f"“{thief.title[:60]}” ({thief.process})" if thief is not None else "nothing"
            raise EnvironmentProblem(f"“{window.title}” is no longer in front ({who} came in front), so typing "
                                     f"stopped after {start} of {len(text)} characters. Nothing was typed anywhere "
                                     "else.")
        piece = text[start:start + chunk]
        # every key is checked (6.0): if the window loses the keyboard mid-way, typing stops before the next key,
        # so the exact place is known and nothing goes into the other window
        typed = human.type(piece, guard=lambda: is_front(ctx, window))
        typed = typed if isinstance(typed, int) else len(piece)
        stalls = stalls + 1 if typed == 0 else 0
        if stalls > 20:
            raise EnvironmentProblem(f"“{window.title}” keeps losing the keyboard, so typing stopped after {start} of "
                                     f"{len(text)} characters.")
        start += typed


MAX_FOCUS_RECOVERIES = 3
FOCUS_SETTLE = 0.8
PASSING_PROCESSES = frozenset({"searchui.exe", "searchapp.exe", "searchhost.exe", "startmenuexperiencehost.exe",
                               "shellexperiencehost.exe", "textinputhost.exe", "explorer.exe", "python.exe",
                               "pythonw.exe", "deskagent.exe", "applicationframehost.exe", "lockapp.exe"})


def _passing_interruption(window: WindowInfo, thief: WindowInfo | None) -> bool:
    """Something that takes the keyboard for a moment and is safe to click away from: Windows' own pop-ups and
    taskbar, DeskAgent's own window, or a box of the same app. Another app you opened is never fought over."""
    if thief is None:
        return True
    process = thief.process.lower()
    if process == window.process.lower():
        # the same app: its own pop-up (VS Code's quick-pick, a notification). Never a Save/Replace question.
        return not any(w in thief.title.lower() for w in ("save", "replace", "confirm", "delete", "discard"))
    return process in PASSING_PROCESSES and "file explorer" not in thief.title.lower()


def press_into(ctx: ToolContext, window: WindowInfo, keys: list[str]) -> None:
    """Press keys only while ``window`` is in front. If it lost the keyboard a moment ago (task #64: VS Code, right
    after a command finished in DeskAgent's terminal), the cursor clicks its title bar once to bring it back; if that
    does not work, nothing is pressed."""
    if not is_front(ctx, window):
        try:
            activate(ctx, window)
        except EnvironmentProblem:
            pass
        if not is_front(ctx, window):
            raise EnvironmentProblem(f"“{window.title}” is not in front, so {'+'.join(keys)} was not pressed.")
    _human(ctx, window.process).press(keys)


def remember_opened(ctx: ToolContext, window: WindowInfo) -> None:
    """Note a window this task opened itself, so it can be closed when the task ends."""
    if ctx.launched is not None:
        ctx.launched[window.handle] = window.process.lower()


def click_start_button(ctx: ToolContext) -> bool:
    """Open Start with the cursor (the Start button on the taskbar). False if it cannot be found."""
    desktop = _desktop(ctx)
    taskbar = next((w for w in desktop.list_windows()
                    if w.process.lower() == "explorer.exe" and w.title.lower() == "taskbar"), None)
    if taskbar is None:
        return False
    try:
        button = next((c for c in desktop.controls(taskbar.handle, limit=80)
                       if c.name.lower() == "start" and c.rect[2] > c.rect[0]), None)
    except Exception:  # noqa: BLE001
        button = None
    if button is None:
        return False
    _human(ctx, "explorer.exe").click((button.rect[0] + button.rect[2]) // 2,
                                      (button.rect[1] + button.rect[3]) // 2, "left", 1)
    return True


def _wait(ctx: ToolContext, check, seconds: float):
    deadline = time.monotonic() + seconds
    while True:
        found = check()
        if found or time.monotonic() >= deadline:
            return found
        ctx.token.sleep(0.25)


def _new_of(ctx: ToolContext, before: set[int], processes: frozenset[str]) -> WindowInfo | None:
    return next((w for w in _desktop(ctx).list_windows()
                 if w.handle not in before and w.process.lower() in processes), None)


def start_app(ctx: ToolContext, key: str) -> WindowInfo:
    """Windows key, type the app's name, Enter; returns the app's window once it is there."""
    if key == "file explorer":
        return explorer_window(ctx)
    if key not in START_NAMES:
        raise EnvironmentProblem(f"“{key}” cannot be opened from Start. Known: {', '.join(START_NAMES)}.")
    search, processes = START_NAMES[key]
    desktop = _desktop(ctx)
    before = {w.handle for w in desktop.list_windows()}
    with _control(ctx):
        human = _human(ctx)
        _checkpoint(ctx)
        if not click_start_button(ctx):  # the cursor clicks Start; the Windows key only if it is not found
            human.press(["win"])
        ctx.token.sleep(0.9)  # Start opens, with its search box ready
        human.type(search)
        ctx.token.sleep(1.2)  # the search finds it
        human.press(["enter"])
        window = _wait(ctx, lambda: _new_of(ctx, before, processes), APP_WAIT)
        if window is not None:
            remember_opened(ctx, window)  # a window this task started: it will be closed again at the end
        if window is None:  # some apps reuse their open window
            active = desktop.active_window()
            if active is not None and active.process.lower() in processes:
                window = active
        if window is None:
            human.press(["esc"])
            raise EnvironmentProblem(f"Typed “{search}” in Start and pressed Enter, but no {key} window appeared.")
        ctx.token.sleep(0.6)  # let it finish drawing before clicking it
        window = next((w for w in desktop.list_windows() if w.handle == window.handle), window)
        return activate(ctx, window)


def explorer_window(ctx: ToolContext) -> WindowInfo:
    """A new File Explorer window, opened with Windows+E."""
    desktop = _desktop(ctx)
    before = {w.handle for w in desktop.list_windows()}
    with _control(ctx):
        _checkpoint(ctx)
        _human(ctx).press(["win", "e"])
        window = _wait(ctx, lambda: _new_of(ctx, before, frozenset({"explorer.exe"})), APP_WAIT)
        if window is None:
            raise EnvironmentProblem("Pressed Windows+E, but no File Explorer window appeared.")
        remember_opened(ctx, window)
        ctx.token.sleep(0.6)
        window = next((w for w in desktop.list_windows() if w.handle == window.handle), window)
        return activate(ctx, window)


def explorer_at(ctx: ToolContext, folder: Path) -> WindowInfo:
    """File Explorer showing ``folder``: the path is typed into the address bar."""
    window = explorer_window(ctx)
    desktop = _desktop(ctx)
    with _control(ctx):
        human = _human(ctx, window.process)
        window = activate(ctx, window)
        address = None
        try:
            address = next((c for c in desktop.controls(window.handle, limit=200)
                            if "address" in c.name.lower() and c.rect[2] - c.rect[0] > 100), None)
        except Exception:  # noqa: BLE001
            address = None
        if address is not None:  # click the empty end of the address bar: it turns into a box to type in
            human.click(address.rect[0] + int((address.rect[2] - address.rect[0]) * 0.85),
                        (address.rect[1] + address.rect[3]) // 2, "left", 1, expect_process=window.process)
        else:
            press_into(ctx, window, ["ctrl", "l"])
        type_into(ctx, window, str(folder))
        press_into(ctx, window, ["enter"])
        shown = _wait(ctx, lambda: next((w for w in desktop.list_windows() if w.handle == window.handle
                                         and folder.name.lower() in w.title.lower()), None), 10)
        human.settle(window.rect)
    return shown or window


def open_file_in_explorer(ctx: ToolContext, path: Path) -> WindowInfo | None:
    """Go to the file's folder in File Explorer and double-click it. Returns the window that shows it."""
    folder_window = explorer_at(ctx, path.parent)
    desktop = _desktop(ctx)
    before = {w.handle for w in desktop.list_windows()}
    with _control(ctx):
        human = _human(ctx, folder_window.process)
        item = None
        try:
            item = next((c for c in desktop.controls(folder_window.handle, limit=400)
                         if c.name.lower() in (path.name.lower(), path.stem.lower())
                         and c.rect[2] > c.rect[0]), None)
        except Exception:  # noqa: BLE001 - fall back to typing the path below
            item = None
        if item is not None:
            cx, cy = (item.rect[0] + item.rect[2]) // 2, (item.rect[1] + item.rect[3]) // 2
            human.click(cx, cy, "left", 2, expect_process=folder_window.process)
        else:  # the file is not visible in the list: type its full path in the address bar instead
            folder_window = activate(ctx, folder_window)
            press_into(ctx, folder_window, ["ctrl", "l"])
            type_into(ctx, folder_window, str(path))
            press_into(ctx, folder_window, ["enter"])
    stem = path.stem.lower()[:40]
    return _wait(ctx, lambda: next((w for w in desktop.list_windows()
                                    if stem in w.title.lower() and (w.handle not in before or w.active)
                                    and w.handle != folder_window.handle), None), APP_WAIT)


def _reusable_vscode(ctx: ToolContext, path: Path) -> WindowInfo | None:
    """An open VS Code window to use instead of starting another one: for a file, any VS Code window; for a folder,
    a window already showing that folder or an empty "Welcome" one (never one of your other projects)."""
    windows = [w for w in _desktop(ctx).list_windows() if w.process.lower() == "code.exe" and w.title]
    if not path.is_dir():
        return windows[0] if windows else None
    name = path.name.lower()
    return next((w for w in windows if name in w.title.lower()), None) or next(
        (w for w in windows if w.title.lower().startswith("welcome")), None)


def open_in_app(ctx: ToolContext, key: str, path: Path) -> WindowInfo:
    """Open the app from Start (or reuse VS Code's open window), then its Open box, type the path and press Enter."""
    desktop = _desktop(ctx)
    window = _reusable_vscode(ctx, path) if key == "vs code" else None
    if window is None:
        window = start_app(ctx, key)
    with _control(ctx):
        human = _human(ctx, window.process)
        human.settle(window.rect)
        window = activate(ctx, window)
        folder = path.is_dir()
        press_into(ctx, window, ["ctrl", "k"] if folder and key == "vs code" else OPEN_KEYS.get(key, ["ctrl", "o"]))
        if folder and key == "vs code":
            press_into(ctx, window, ["ctrl", "o"])  # Ctrl+K Ctrl+O: Open Folder
        box = _wait(ctx, lambda: next((w for w in desktop.list_windows() if w.process == window.process
                                       and w.handle != window.handle and "open" in w.title.lower()), None), 10)
        if box is None:
            active = desktop.active_window()
            box = active if active is not None and active.handle != window.handle else None
        if box is None:
            raise EnvironmentProblem(f"The Open box did not appear in {key}.")
        human.settle(box.rect)
        box = activate(ctx, box)
        press_into(ctx, box, ["ctrl", "a"])
        type_into(ctx, box, f'"{path}"' if not folder else str(path))
        press_into(ctx, box, ["enter"])
        if folder:  # the folder box needs its "Select Folder" button
            ctx.token.sleep(0.8)
            try:
                button = next((c for c in desktop.controls(box.handle, limit=120)
                               if c.name.lower().startswith("select folder") and c.rect[2] > c.rect[0]), None)
            except Exception:  # noqa: BLE001
                button = None
            if button is not None:
                human.click((button.rect[0] + button.rect[2]) // 2, (button.rect[1] + button.rect[3]) // 2,
                            "left", 1, expect_process=box.process)
    name = path.name.lower()[:40]
    shown = _wait(ctx, lambda: next((w for w in desktop.list_windows() if w.process == window.process
                                     and name in w.title.lower()), None), APP_WAIT)
    return shown or window


def open_web_page(ctx: ToolContext, url: str) -> WindowInfo:
    """A browser window (the one already open, or Edge from Start), a new tab, the address typed, Enter."""
    desktop = _desktop(ctx)
    browser = next((w for w in desktop.list_windows() if w.process.lower() in BROWSERS), None)
    if browser is None:
        browser = start_app(ctx, "edge")
        new_tab = False
    else:
        new_tab = True
    with _control(ctx):
        human = _human(ctx, browser.process)
        browser = activate(ctx, browser)
        if new_tab:
            press_into(ctx, browser, ["ctrl", "t"])
        press_into(ctx, browser, ["ctrl", "l"])
        type_into(ctx, browser, url)
        press_into(ctx, browser, ["enter"])
        human.settle(browser.rect)
    return browser
