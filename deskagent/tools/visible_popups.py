"""desktop.handle_popup (7.0): deal with a box that pops up in the middle of a job, the way a careful person would.

It reads the box in front (its title, text and buttons). A box that only informs or offers something optional
("Not now", "Remind me later", "Got it", "Close") is closed with the gentlest of those buttons, clicked with the
cursor. A box that asks a real question (save, delete, replace, install, sign in, pay, allow, send) is never
answered here: its text and buttons are reported, so the AI can ask you (agent.confirm) or take another route.
"""

from __future__ import annotations

from pydantic import Field

from deskagent.core.errors import EnvironmentProblem
from deskagent.tools.base import Tool, ToolArgs, ToolContext, ToolResult
from deskagent.tools.desktop import _desktop

GENTLE = ("not now", "no thanks", "no, thanks", "maybe later", "remind me later", "later", "skip", "dismiss",
          "got it", "close", "ok", "okay")
SERIOUS = ("save", "delete", "remove", "replace", "overwrite", "discard", "install", "update", "restart",
           "sign in", "sign out", "log in", "password", "pay", "buy", "purchase", "send", "allow", "trust",
           "permanently", "format", "uninstall", "share", "upload", "admin", "credit")


class HandlePopupArgs(ToolArgs):
    window_title: str = Field(default="", description="The app the box belongs to (title contains); empty = "
                                                      "whatever box is in front")


def read_box(desktop, window) -> tuple[str, list]:
    try:
        controls = desktop.controls(window.handle, limit=60)
    except Exception:  # noqa: BLE001 - some boxes do not expose their parts
        controls = []
    try:
        texts = desktop.window_texts(window.handle)
    except Exception:  # noqa: BLE001
        texts = []
    words = " ".join([window.title, *texts, *(c.name for c in controls if c.control_type == "Text")])
    buttons = [c for c in controls if c.control_type == "Button" and c.name and c.enabled]
    return words, buttons


def gentle_choice(words: str, buttons: list):
    """The button to press, or None when the box asks something only the user should answer."""
    text = words.lower()
    if any(s in text for s in SERIOUS) or any(any(s in b.name.lower() for s in SERIOUS) for b in buttons):
        return None
    for wanted in GENTLE:
        for button in buttons:
            if button.name.strip().lower().rstrip(".!") == wanted:
                return button
    return None


class HandlePopup(Tool):
    name = "desktop.handle_popup"
    risk = "write"
    description = ("A box popped up (a tip, a notice, an offer, an error message): read it and close it with its "
                   "gentlest button (Not now, Later, Got it, Close, OK). A box that asks about saving, deleting, "
                   "replacing, installing, signing in, paying, sending or allowing is NOT answered: its text and "
                   "buttons are reported so you can ask the user with agent.confirm.")
    Args = HandlePopupArgs

    def run(self, args: HandlePopupArgs, ctx: ToolContext) -> ToolResult:
        desktop = _desktop(ctx)
        box = desktop.active_window()
        if args.window_title and (box is None or args.window_title.lower() not in box.title.lower()):
            from deskagent.tools.desktop import find_window

            owner = find_window(ctx, args.window_title)
            box = next((w for w in desktop.list_windows()
                        if w.process.lower() == owner.process.lower() and w.handle != owner.handle), box)
        if box is None:
            raise EnvironmentProblem("No box is in front.")
        words, buttons = read_box(desktop, box)
        names = ", ".join(f"“{b.name}”" for b in buttons) or "none found"
        choice = gentle_choice(words, buttons)
        if choice is None:
            raise EnvironmentProblem(f"The box “{box.title}” asks something only the user should decide (it says: "
                                     f"“{words[:300]}”; buttons: {names}). Nothing was clicked. Ask the user with "
                                     "agent.confirm, or close the app's own task another way.")
        from deskagent.tools.desktop import ClickControl, ClickControlArgs

        result = ClickControl().run(ClickControlArgs(window_title=box.title, control_name=choice.name,
                                                     control_type="Button"), ctx)
        return ToolResult(result.ok, f"The box “{box.title}” said: “{words[:200]}”. Closed it with “{choice.name}”. "
                          + result.observation, {"button": choice.name})
