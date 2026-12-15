"""A pretend desktop for testing the desktop tools on any computer."""

from __future__ import annotations

from PIL import Image

from deskagent.computer.backend import ControlInfo, MonitorInfo, WindowInfo
from deskagent.core.errors import EnvironmentProblem


class FakeDesktop:
    def __init__(self) -> None:
        self.windows: dict[int, dict] = {}
        self.active: int | None = None
        self.log: list[tuple] = []
        self.version = 0                 # bumps whenever the "screen" changes
        self.can_read_text = True        # False = like apps whose field text UIA cannot read
        self.swallow_typing = False      # True = typing never lands (to test verification)
        self.refuse_focus = False
        self.click_changes_screen = True
        self.control_at_point: ControlInfo | None = None
        self.focused_text_override: str | None = None  # e.g. "" like Notepad's focused tab
        self.window_text_readable = False
        self.render_text = False                       # draw the active window's text into screenshots
        self._cursor = (0, 0)
        self.moves: list[tuple[int, int]] = []
        self.on_move = None                            # hook to simulate you grabbing the mouse
        self._next = 100
        self._select_all = False
        self.launchable = {"notepad.exe": ("Untitled - Notepad", "notepad.exe"),
                           "excel.exe": ("Book1 - Excel", "excel.exe")}

    # helpers for tests
    def add_window(self, title: str, process: str = "app.exe", controls=(), text: str = "") -> int:
        self._next += 1
        self.windows[self._next] = {"title": title, "process": process, "state": "normal", "text": text,
                                    "controls": [ControlInfo(n, t) for n, t in controls]}
        self.active = self._next
        self.version += 1
        return self._next

    def _info(self, handle: int) -> WindowInfo:
        w = self.windows[handle]
        return WindowInfo(handle, w["title"], w["process"], 1000 + handle, w.get("rect", (0, 0, 800, 600)),
                          w["state"], handle == self.active)

    # windows
    def list_windows(self):
        return [self._info(h) for h in self.windows]

    def active_window(self):
        return self._info(self.active) if self.active in self.windows else None

    screen = "ok"  # tests set "locked" or "admin_prompt"

    def screen_state(self):
        return self.screen

    def owner_of(self, handle):
        return self.windows.get(handle, {}).get("owner")

    def focus(self, handle):
        self.log.append(("focus", handle))
        if not self.refuse_focus:
            self.active = handle
            if self.windows[handle]["state"] == "minimized":
                self.windows[handle]["state"] = "normal"

    def set_state(self, handle, state):
        self.log.append(("state", handle, state))
        self.windows[handle]["state"] = state
        self.version += 1

    def window_state(self, handle):
        return self.windows[handle]["state"]

    def window_at(self, x, y):
        return self.active_window()

    def launch_with(self, program, arguments):
        self.log.append(("launch_with", program, arguments))
        self.launch(program)

    def launch(self, target):
        self.log.append(("launch", target))
        if target in self.launchable:
            title, process = self.launchable[target]
        elif "/" in target or "\\" in target:
            title, process = target.replace("\\", "/").rstrip("/").split("/")[-1], "explorer.exe"
        else:
            raise EnvironmentProblem(f"Windows could not open {target}")
        self.add_window(title, process)

    def close(self, handle):
        self.windows.pop(handle, None)

    # UI Automation
    def controls(self, handle, limit=80):
        return self.windows[handle]["controls"][:limit]

    def invoke_control(self, handle, name, control_type=None, check=None):
        for control in self.windows[handle]["controls"]:
            if name.lower() in control.name.lower() and (not control_type or control.control_type == control_type):
                if check is not None:
                    check(control)
                self.log.append(("invoke", control.name))
                self.version += 1
                return control
        raise EnvironmentProblem(f"No control named “{name}”")

    def control_at(self, x, y):
        return self.control_at_point

    def focused_text(self):
        if self.focused_text_override is not None:
            return self.focused_text_override
        if not self.can_read_text or self.active not in self.windows:
            return None
        return self.windows[self.active]["text"]

    def window_texts(self, handle):
        if not self.window_text_readable or handle not in self.windows:
            return []
        return [self.windows[handle]["text"]] if self.windows[handle]["text"] else []

    # input
    def type_text(self, text, interval=0.02):
        self.log.append(("type", text))
        if self.swallow_typing:
            return
        window = self.windows[self.active]
        window["text"] = text if self._select_all else window["text"] + text
        self._select_all = False
        self.version += 1

    def paste_text(self, text):
        self.log.append(("paste", text))
        if self.swallow_typing:
            return
        window = self.windows[self.active]
        window["text"] = text if self._select_all else window["text"] + text
        self._select_all = False
        self.version += 1

    def press(self, keys):
        self.log.append(("press", tuple(keys)))
        if keys == ["capslock"]:
            self.caps = not self.caps
        elif keys == ["ctrl", "a"]:
            self._select_all = True
        else:
            self.version += 1

    def click(self, x, y, button="left", clicks=1, duration=0.3):
        self.log.append(("click", x, y, button, clicks))
        if self.click_changes_screen:
            self.version += 1

    def move_to(self, x, y):
        self.moves.append((x, y))
        self._cursor = (x, y)
        if self.on_move is not None:
            self.on_move(self, (x, y))

    def mouse_click(self, button="left", clicks=1):
        self.log.append(("click", *self._cursor, button, clicks))
        if self.click_changes_screen:
            self.version += 1

    def scroll(self, clicks, x=None, y=None):
        self.log.append(("scroll", clicks))
        self.version += 1

    def cursor(self):
        return self._cursor

    def release_all(self):
        self.log.append(("release_all",))

    caps = False

    def caps_lock_on(self):
        return self.caps

    # screen
    def screenshot(self, region=None):
        """A screen whose content visibly moves every time something changes."""
        from PIL import ImageDraw

        if self.render_text and self.active in self.windows:
            from PIL import ImageFont

            image = Image.new("RGB", (900, 120), "white")
            try:
                font = ImageFont.truetype("arial.ttf", 30)
            except OSError:
                try:
                    font = ImageFont.truetype("DejaVuSans.ttf", 30)
                except OSError:
                    font = ImageFont.load_default(size=30)
            ImageDraw.Draw(image).text((20, 40), self.windows[self.active]["text"][-40:], fill="black", font=font)
            return image
        image = Image.new("RGB", (160, 100), "white")
        x = (self.version * 23) % 120
        ImageDraw.Draw(image).rectangle((x, 20, x + 30, 70), fill="black")
        return image

    def monitors(self):
        return [MonitorInfo(1, (0, 0, 1920, 1080), True)]


class HumanWindows(FakeDesktop):
    """A fake Windows that reacts to a person's keys: Start (Windows key, typed name, Enter), Windows+E, the
    File Explorer address bar (Ctrl+L), an app's Open box (Ctrl+O / Ctrl+F12) and double-clicks on files."""

    START = {"notepad": ("Untitled - Notepad", "notepad.exe"),
             "visual studio code": ("Welcome - Visual Studio Code", "code.exe"),
             "excel": ("Book1 - Excel", "excel.exe"), "word": ("Document1 - Word", "winword.exe"),
             "microsoft edge": ("New tab - Microsoft Edge", "msedge.exe")}

    def __init__(self):
        super().__init__()
        self.mode = None
        self.buffer = ""
        self.explorer_dir = None
        self.box_owner = None

    def _file_items(self, folder):
        from pathlib import Path as _P

        items = []
        for i, child in enumerate(sorted(_P(folder).iterdir())[:20]):
            items.append(ControlInfo(child.name, "ListItem", rect=(100, 100 + 30 * i, 400, 125 + 30 * i)))
        return items

    def type_text(self, text, interval=0.02):
        if self.mode is not None:
            self.log.append(("type", text))
            self.buffer += text
            return
        super().type_text(text, interval)

    def press(self, keys):
        from pathlib import Path as _P

        mode = self.mode
        if keys == ["win"]:
            self.log.append(("press", tuple(keys)))
            self.mode, self.buffer = "start", ""
            return
        if keys == ["win", "e"]:
            self.log.append(("press", tuple(keys)))
            self.add_window("Home - File Explorer", "explorer.exe")
            return
        if keys == ["ctrl", "l"]:
            self.log.append(("press", tuple(keys)))
            self.mode, self.buffer = "address", ""
            return
        if keys in (["ctrl", "o"], ["ctrl", "f12"]) and self.active in self.windows \
                and self.windows[self.active]["process"] != "explorer.exe":
            self.log.append(("press", tuple(keys)))
            self.box_owner = self.active
            self.add_window("Open", self.windows[self.active]["process"])
            self.mode, self.buffer = "openbox", ""
            return
        if keys == ["esc"]:
            self.log.append(("press", tuple(keys)))
            self.mode = None
            return
        if keys == ["ctrl", "a"] and mode is not None:
            self.log.append(("press", tuple(keys)))
            self.buffer = ""
            return
        if keys == ["enter"] and mode is not None:
            self.log.append(("press", tuple(keys)))
            self.mode, text = None, self.buffer.strip().strip('"')
            if mode == "start":
                found = self.START.get(text.lower())
                if found:
                    self.add_window(*found)
            elif mode == "address":
                path = _P(text)
                if path.is_dir():
                    window = self.windows[self.active]
                    window["title"] = f"{path.name} - File Explorer"
                    window["controls"] = self._file_items(path)
                    self.explorer_dir = path
                elif path.is_file():
                    self.add_window(f"{path.name} - Notepad", "notepad.exe")
            elif mode == "openbox":
                self.windows.pop(self.active, None)
                owner = self.windows[self.box_owner]
                app = owner["title"].rsplit(" - ", 1)[-1]
                opened = _P(text.strip('"'))
                if app == "Visual Studio Code" and opened.is_dir():
                    owner["folder"] = opened.name           # VS Code shows the open folder's name in its title
                if app == "Visual Studio Code" and opened.is_file() and owner.get("folder"):
                    owner["title"] = f"{opened.name} - {owner['folder']} - {app}"
                else:
                    owner["title"] = f"{_P(text).name} - {app}"
                owner["path"] = text
                if _P(text).is_file():
                    owner["text"] = _P(text).read_text(encoding="utf-8")
                self.active = self.box_owner
            return
        super().press(keys)

    def mouse_click(self, button="left", clicks=1):
        super().mouse_click(button, clicks)
        window = self.windows.get(self.active)
        if clicks == 2 and window and window["process"] == "explorer.exe" and self.explorer_dir is not None:
            x, y = self._cursor
            for c in window["controls"]:
                if c.rect[0] <= x < c.rect[2] and c.rect[1] <= y < c.rect[3]:
                    self.add_window(f"{c.name} - Notepad", "notepad.exe")
                    return
