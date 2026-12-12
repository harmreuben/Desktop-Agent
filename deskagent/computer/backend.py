"""What the agent can see and do on the desktop, independent of how it is done.

``WindowsDesktop`` (windows.py) implements this with UI Automation, mouse and
keyboard. Tests use a fake. Tools only ever talk to this interface.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Protocol

from PIL import Image

Rect = tuple[int, int, int, int]  # left, top, right, bottom in physical screen pixels
WindowState = Literal["minimized", "maximized", "normal"]


@dataclass(frozen=True)
class WindowInfo:
    handle: int
    title: str
    process: str          # lower-case executable name, e.g. "notepad.exe"
    pid: int
    rect: Rect
    state: WindowState
    active: bool = False

    def describe(self) -> str:
        flag = " (active)" if self.active else ""
        return f"“{self.title}” [{self.process}, {self.state}]{flag}"


@dataclass(frozen=True)
class ControlInfo:
    name: str
    control_type: str     # Button, Edit, MenuItem, ListItem, Document, ...
    automation_id: str = ""
    rect: Rect = (0, 0, 0, 0)
    enabled: bool = True

    def describe(self) -> str:
        aid = f" id={self.automation_id}" if self.automation_id else ""
        off = " (disabled)" if not self.enabled else ""
        return f"{self.control_type} “{self.name}”{aid}{off}"


@dataclass
class MonitorInfo:
    index: int
    rect: Rect
    primary: bool = False


@dataclass
class DesktopCapabilities:
    ui_automation: bool = True
    ocr: bool = True
    notes: list[str] = field(default_factory=list)


class DesktopBackend(Protocol):
    # ── windows ──
    def list_windows(self) -> list[WindowInfo]: ...
    def active_window(self) -> WindowInfo | None: ...
    def screen_state(self) -> str: ...  # "ok", "locked" or "admin_prompt" (4.0)
    def focus(self, handle: int) -> None: ...
    def set_state(self, handle: int, state: WindowState) -> None: ...
    def window_state(self, handle: int) -> WindowState: ...
    def window_at(self, x: int, y: int) -> WindowInfo | None: ...
    def launch(self, target: str) -> None: ...
    def launch_with(self, program: str, arguments: str) -> None: ...   # a program with a file/folder argument
    def close(self, handle: int) -> None: ...

    # ── UI Automation ──
    def controls(self, handle: int, limit: int = 80) -> list[ControlInfo]: ...
    def invoke_control(self, handle: int, name: str, control_type: str | None = None,
                       check=None) -> ControlInfo: ...  # check(info) runs after finding, before clicking
    def control_at(self, x: int, y: int) -> ControlInfo | None: ...
    def focused_text(self) -> str | None: ...
    def window_texts(self, handle: int) -> list[str]: ...

    # ── input ──
    def type_text(self, text: str, interval: float = 0.04) -> None: ...
    def paste_text(self, text: str) -> None: ...
    def press(self, keys: list[str]) -> None: ...
    def click(self, x: int, y: int, button: str = "left", clicks: int = 1, duration: float = 0.3) -> None: ...
    def move_to(self, x: int, y: int) -> None: ...                  # instant; pacing is done by humanspeed
    def release_all(self) -> None: ...                                # let go of held buttons and keys
    def mouse_click(self, button: str = "left", clicks: int = 1) -> None: ...  # at the current position
    def scroll(self, clicks: int, x: int | None = None, y: int | None = None) -> None: ...
    def cursor(self) -> tuple[int, int]: ...

    # ── screen ──
    def screenshot(self, region: Rect | None = None) -> Image.Image: ...
    def monitors(self) -> list[MonitorInfo]: ...
