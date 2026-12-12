"""Screen mode (3.0): open ANY installed app the way a person does, not only a fixed list.

In turn: a window of it that is already open (brought to the front), its button on the taskbar (a pinned app
starts, a running one comes to the front), the Start menu (its name typed, Enter), and finally its icon on the
desktop (double-clicked, only when nothing covers it). Terminals, system tools, password managers and Telegram are
still refused, by name before anything is pressed and by program once a window appears.
"""

from __future__ import annotations

import re

from deskagent.computer.backend import WindowInfo
from deskagent.computer.protection import PROTECTED_PROCESSES
from deskagent.core.errors import EnvironmentProblem, PermissionDenied
from deskagent.tools.base import ToolContext
from deskagent.tools.desktop import _checkpoint, _control, _desktop, _human

APP_WAIT = 25.0
# Windows that belong to Windows itself (Start, search, the taskbar): never "the app that opened".
SHELL_PROCESSES = frozenset({"searchui.exe", "searchapp.exe", "searchhost.exe", "startmenuexperiencehost.exe",
                             "shellexperiencehost.exe", "textinputhost.exe", "lockapp.exe"})
SHELL_TITLES = frozenset({"taskbar", "program manager", "start", "search", ""})
BROWSERS = frozenset({"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe"})
# Never opened, whatever they are called in Start (DeskAgent runs commands in its own terminal window instead).
FORBIDDEN_APPS = ("cmd", "commandprompt", "powershell", "windowspowershell", "pwsh", "terminal", "windowsterminal",
                  "wsl", "bash", "gitbash", "ubuntu", "regedit", "registryeditor", "taskmanager", "taskmgr",
                  "controlpanel", "settings", "windowssettings", "run", "msconfig", "systemconfiguration", "services",
                  "computermanagement", "diskmanagement", "diskpart", "windowssecurity", "credentialmanager",
                  "grouppolicy", "gpedit", "localsecuritypolicy", "secpol", "mmc", "eventviewer", "devicemanager",
                  "windowstools", "administrativetools", "keepass", "keepassxc", "1password", "bitwarden",
                  "dashlane", "telegram", "deskagent")


def norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def refuse_forbidden(name: str) -> None:
    wanted = norm(name)
    if any(wanted == bad or (len(bad) > 4 and wanted.startswith(bad)) for bad in FORBIDDEN_APPS):
        raise PermissionDenied(f"DeskAgent does not open “{name}” (terminals, system tools, password managers and "
                               "Telegram are off-limits). Commands run with code.run in DeskAgent's own terminal.")


def _is_shell(window: WindowInfo) -> bool:
    return window.process.lower() in SHELL_PROCESSES or (
        window.process.lower() == "explorer.exe" and window.title.strip().lower() in SHELL_TITLES)


def _button_name(name: str) -> str:
    """'Loggy3 - 1 running window' → 'loggy3'; 'Visual Studio Code - 2 running windows' → 'visualstudiocode'."""
    return norm(re.split(r"\s+-\s+\d+\s+running", name or "", maxsplit=1)[0])


def matches(window: WindowInfo, wanted: str) -> bool:
    """The app's own window: by its program name, or by the app name at the start or end of its title ("notes.txt
    - Loggy3"). A web page that merely mentions the name ("Zoom meeting - Google Chrome") is not Zoom."""
    if _is_shell(window) or not wanted:
        return False
    process = norm(window.process.lower().removesuffix(".exe"))
    if process == wanted or (len(wanted) >= 4 and process.startswith(wanted)):
        return True
    if window.process.lower() in BROWSERS:
        return False
    parts = [norm(p) for p in re.split(r"\s+[-\u2013\u2014|]\s+", window.title or "") if p.strip()]
    return bool(parts) and (wanted in (parts[0], parts[-1]) or (len(wanted) >= 5 and parts[-1].startswith(wanted)))


def _guard(ctx: ToolContext, window: WindowInfo) -> WindowInfo:
    """A window that opened for an app DeskAgent may not use (a pinned terminal, say) is closed again at once."""
    if window.process.lower() in PROTECTED_PROCESSES:
        try:
            _desktop(ctx).close(window.handle)
        except Exception:  # noqa: BLE001
            pass
        raise PermissionDenied(f"That opened {window.process}, which DeskAgent does not control; it was closed.")
    return window


def _wait(ctx: ToolContext, check, seconds: float):
    import time

    deadline = time.monotonic() + seconds
    while True:
        found = check()
        if found or time.monotonic() >= deadline:
            return found
        ctx.token.sleep(0.25)


def _new_window(ctx: ToolContext, before: set[int], wanted: str, browser_ok: bool) -> WindowInfo | None:
    """A window that appeared since ``before`` (not Start or search), or the app's own window now in front."""
    desktop = _desktop(ctx)
    for window in desktop.list_windows():
        if window.handle in before or _is_shell(window) or not window.title.strip():
            continue
        if window.process.lower() in BROWSERS and not browser_ok:
            continue  # Start found nothing and searched the web instead: not the app
        return window
    active = desktop.active_window()
    if active is not None and matches(active, wanted):
        return active  # a single-window app that was already running came to the front
    return None


def _close_web_search(ctx: ToolContext, before: set[int], browser_ok: bool) -> None:
    if browser_ok:
        return
    desktop = _desktop(ctx)
    for window in desktop.list_windows():
        if window.handle not in before and window.process.lower() in BROWSERS:
            try:
                desktop.close(window.handle)
            except Exception:  # noqa: BLE001
                pass


def taskbar_buttons(ctx: ToolContext):
    """(button, its app name) for every app button on the taskbar."""
    desktop = _desktop(ctx)
    taskbar = next((w for w in desktop.list_windows()
                    if w.process.lower() == "explorer.exe" and w.title.strip().lower() == "taskbar"), None)
    if taskbar is None:
        return None, []
    try:
        controls = desktop.controls(taskbar.handle, limit=250)
    except Exception:  # noqa: BLE001
        return taskbar, []
    skip = {"start", "search", "taskview", "cortana", "widgets", "chat", "copilot", "showdesktop", "notificationchevron"}
    found = [(c, _button_name(c.name)) for c in controls
             if c.control_type in ("Button", "MenuItem", "ListItem") and c.rect[2] > c.rect[0] and c.name]
    return taskbar, [(c, n) for c, n in found if n and n not in skip]


def click_taskbar_button(ctx: ToolContext, name: str, before: set[int] | None = None) -> WindowInfo | None:
    """Click the app's taskbar button. Returns the window that came to the front (or opened), or None when there is
    no such button or nothing came up (several windows show thumbnails instead: Esc closes them)."""
    refuse_forbidden(name)
    wanted = norm(name)
    desktop = _desktop(ctx)
    before = before if before is not None else {w.handle for w in desktop.list_windows()}
    taskbar, buttons = taskbar_buttons(ctx)
    choice = next((c for c, n in buttons if n == wanted), None) or next(
        (c for c, n in buttons if len(wanted) >= 3 and (n.startswith(wanted) or wanted.startswith(n))), None)
    if choice is None or taskbar is None:
        return None
    with _control(ctx):
        _checkpoint(ctx)
        _human(ctx, "explorer.exe").click((choice.rect[0] + choice.rect[2]) // 2,
                                          (choice.rect[1] + choice.rect[3]) // 2, "left", 1)
        window = _wait(ctx, lambda: _new_window(ctx, before, wanted, browser_ok=True), APP_WAIT)
        if window is None:
            _human(ctx).press(["esc"])
            return None
    if window.handle not in before:
        from deskagent.tools.visible_open import remember_opened

        remember_opened(ctx, window)
    return _guard(ctx, window)


def _start_search(ctx: ToolContext, name: str, before: set[int]) -> WindowInfo | None:
    from deskagent.tools.visible_open import click_start_button

    wanted = norm(name)
    browser_ok = any(b.removesuffix(".exe") in wanted for b in BROWSERS) or "edge" in wanted
    with _control(ctx):
        human = _human(ctx)
        _checkpoint(ctx)
        if not click_start_button(ctx):
            human.press(["win"])
        ctx.token.sleep(0.9)
        human.type(name.strip())
        ctx.token.sleep(1.5)  # the search finds it
        human.press(["enter"])
        window = _wait(ctx, lambda: _new_window(ctx, before, wanted, browser_ok), APP_WAIT)
        if window is None:
            _close_web_search(ctx, before, browser_ok)
            human.press(["esc"])
    return window


def _desktop_icon(ctx: ToolContext, name: str, before: set[int]) -> WindowInfo | None:
    desktop = _desktop(ctx)
    wanted = norm(name)
    shell = next((w for w in desktop.list_windows() if w.title.strip().lower() == "program manager"), None)
    if shell is None:
        return None
    try:
        icon = next((c for c in desktop.controls(shell.handle, limit=300)
                     if c.control_type == "ListItem" and norm(c.name) == wanted and c.rect[2] > c.rect[0]), None)
    except Exception:  # noqa: BLE001
        icon = None
    if icon is None:
        return None
    x, y = (icon.rect[0] + icon.rect[2]) // 2, (icon.rect[1] + icon.rect[3]) // 2
    under = desktop.window_at(x, y)
    if under is not None and under.handle != shell.handle and under.title.strip().lower() not in ("", "program manager"):
        return None  # a window covers the icon: double-clicking would land in that window
    with _control(ctx):
        _human(ctx, "explorer.exe").click(x, y, "left", 2)
        return _wait(ctx, lambda: _new_window(ctx, before, wanted, browser_ok=False), APP_WAIT)


def open_any_app(ctx: ToolContext, name: str) -> tuple[WindowInfo, str]:
    """Open (or bring to the front) any app by name. Returns (its window, how it was reached)."""
    from deskagent.tools.visible_open import activate, remember_opened

    refuse_forbidden(name)
    desktop = _desktop(ctx)
    wanted = norm(name)
    open_now = next((w for w in desktop.list_windows() if matches(w, wanted)), None)
    if open_now is not None:
        _guard(ctx, open_now)
        with _control(ctx):
            return activate(ctx, open_now), "already open, brought to the front"
    before = {w.handle for w in desktop.list_windows()}
    window = click_taskbar_button(ctx, name, before)
    how = "from its taskbar button"
    if window is None:
        window, how = _start_search(ctx, name, before), "from Start"
    if window is None:
        window, how = _desktop_icon(ctx, name, before), "from its desktop icon"
    if window is None:
        raise EnvironmentProblem(f"Could not find an app called “{name}”: no open window, taskbar button, Start "
                                 "result or desktop icon matched. Check the exact name as it appears in Start.")
    _guard(ctx, window)
    if window.handle not in before:
        remember_opened(ctx, window)
    ctx.token.sleep(0.6)
    window = next((w for w in desktop.list_windows() if w.handle == window.handle), window)
    with _control(ctx):
        return activate(ctx, window), how
