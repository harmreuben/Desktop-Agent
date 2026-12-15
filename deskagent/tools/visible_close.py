"""Leave the desktop clean: when a task ends, close the windows it opened, on screen, one by one.

Only windows this task opened are closed. A window that was already open when the task started is never touched, and
neither is anything DeskAgent itself shows. Closing never discards work: if an app asks whether to save, the question
is cancelled, the window stays open and the report says so.
"""

from __future__ import annotations

import logging

from deskagent.core.errors import AgentError, OperationCancelled
from deskagent.tools.base import ToolContext
from deskagent.tools.desktop import _desktop, close_visibly

log = logging.getLogger(__name__)

# Apps where a new document opens in a new window of the same program (Ctrl+N in Excel makes "Book2"), so a new
# window of an app this task started is one this task made.
NEW_WINDOW_PER_DOCUMENT = frozenset({"excel.exe", "winword.exe", "powerpnt.exe", "code.exe", "notepad.exe",
                                     "mspaint.exe"})
NEVER_CLOSE = frozenset({"deskagent.exe", "deskagent-cli.exe"})
SHELL_TITLES = frozenset({"taskbar", "program manager"})
MAX_CLOSES = 12


def windows_to_close(desktop, launched: dict[int, str], baseline: set[int]) -> list:
    """The windows this task opened and that are still there."""
    started = set(launched.values())
    found = []
    for window in desktop.list_windows():
        process, title = window.process.lower(), window.title.strip().lower()
        if window.handle in baseline or process in NEVER_CLOSE or not title or title in SHELL_TITLES:
            continue
        if window.handle in launched or (process in NEW_WINDOW_PER_DOCUMENT and process in started):
            found.append(window)
    return found


def _cancel_question(ctx: ToolContext, window, baseline: set[int]) -> None:
    """The app asked "Save changes?": answer with Escape (Cancel) so nothing is saved over or thrown away."""
    from deskagent.tools.visible_open import press_into

    desktop = _desktop(ctx)
    asking = desktop.active_window()
    if asking is not None and asking.handle != window.handle and asking.handle not in baseline \
            and asking.process.lower() == window.process.lower():
        press_into(ctx, asking, ["esc"])


def _dismiss_windows_popup(ctx: ToolContext, window) -> bool:
    """A Windows pop-up (a notification, the taskbar's or Start's flyout) in front: Escape closes it. Only Windows'
    own pop-ups get the Escape; an app window in front is left alone. True if one was dismissed."""
    from deskagent.tools.visible_open import PASSING_PROCESSES

    desktop = _desktop(ctx)
    front = desktop.active_window()
    if front is None or front.handle == window.handle or front.process.lower() not in PASSING_PROCESSES \
            or front.process.lower() in ("python.exe", "pythonw.exe", "deskagent.exe"):
        return False
    desktop.press(["escape"])
    ctx.token.sleep(0.6)
    return True


def close_opened_apps(ctx: ToolContext, baseline: set[int]) -> tuple[list[str], list[str]]:
    """Close what the task opened. Returns (titles closed, titles left open with the reason)."""
    if not ctx.launched or ctx.desktop is None:
        return [], []
    desktop = _desktop(ctx)
    closed: list[str] = []
    kept: list[str] = []
    attempts: dict[int, int] = {}  # a window gets a second go only when a box in front of it was closed instead
    for _ in range(MAX_CLOSES):
        todo = [w for w in windows_to_close(desktop, ctx.launched, baseline) if attempts.get(w.handle, 0) < 2]
        if not todo:
            break
        window = todo[0]
        attempts[window.handle] = attempts.get(window.handle, 0) + 1
        try:
            result = close_visibly(ctx, window)
        except OperationCancelled:
            raise
        except AgentError as exc:
            if "covered" in str(exc) and attempts[window.handle] < 2 and _dismiss_windows_popup(ctx, window):
                continue  # task #87: a Windows pop-up lay over VS Code's close button; it is gone, try again
            attempts[window.handle] = 2
            kept.append(f"{window.title} (could not be closed: {str(exc)[:80]})")
            continue
        if result.ok:
            closed.append(result.data.get("title") or window.title)
            continue
        attempts[window.handle] = 2
        kept.append(f"{window.title} (it has work that is not saved)")
        try:
            _cancel_question(ctx, window, baseline)
        except AgentError:
            log.debug("could not cancel the save question for %s", window.title, exc_info=True)
    return closed, kept
