"""Windows implementation of the desktop backend.

UI Automation (pywinauto) first; real mouse and keyboard (pyautogui / SendInput)
when needed; mss for fast multi-monitor screenshots. All coordinates are
physical pixels on the virtual screen (the process is made DPI-aware).

COM: every thread that touches UI Automation is initialised as a
single-threaded apartment, which is also what Qt uses on the UI thread.
"""

from __future__ import annotations

import ctypes
import os
import re
import sys
import threading
import time

from PIL import Image

from deskagent.computer.backend import ControlInfo, MonitorInfo, Rect, WindowInfo, WindowState
from deskagent.core.errors import EnvironmentProblem

_tls = threading.local()
SW_MINIMIZE, SW_MAXIMIZE, SW_RESTORE = 6, 3, 9
WM_CLOSE = 0x0010
GA_ROOT = 2
GW_OWNER = 4


def _ensure_com() -> None:
    if getattr(_tls, "com_ready", False):
        return
    if not hasattr(sys, "coinit_flags"):
        sys.coinit_flags = 2  # STA, compatible with Qt; must be set before comtypes/pywinauto import
    import warnings

    warnings.filterwarnings("ignore", message="Apply externally defined coinit_flags")
    import comtypes

    try:
        comtypes.CoInitializeEx(comtypes.COINIT_APARTMENTTHREADED)
    except OSError:
        pass  # already initialised on this thread
    _tls.com_ready = True


def _make_dpi_aware() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass


def _mss():
    import mss

    return (getattr(mss, "MSS", None) or mss.mss)()  # mss 10 renamed the class


def _escape_send_keys(text: str) -> str:
    """pywinauto send_keys treats + ^ % ~ ( ) { } [ ] as commands; wrap them so they are typed literally.
    Capital letters get an explicit Shift ("+a" types "A"): with real key codes (vk_packet=False) send_keys
    presses the letter key alone, so "True" came out as "true"."""
    out = []
    for ch in text.replace("\r\n", "\n"):
        if ch in "+^%~(){}[]":
            out.append("{" + ch + "}")
        elif ch.isascii() and ch.isalpha() and ch.isupper():
            out.append("+" + ch.lower())
        else:
            out.append(ch)
    return "".join(out)


class WindowsDesktop:
    def __init__(self) -> None:
        if sys.platform != "win32":
            raise EnvironmentProblem("Desktop control needs Windows.")
        _make_dpi_aware()
        import pyautogui

        pyautogui.FAILSAFE = True   # slam the mouse into the top-left corner to stop
        pyautogui.PAUSE = 0.05
        self._pyautogui = pyautogui

    # ───────────── helpers ─────────────
    @staticmethod
    def _desktop():
        _ensure_com()
        from pywinauto import Desktop

        return Desktop(backend="uia")

    def _wrapper(self, handle: int):
        try:
            return self._desktop().window(handle=handle).wrapper_object()
        except Exception as exc:  # pywinauto raises several different "not found" errors
            raise EnvironmentProblem(f"The window is no longer open ({exc.__class__.__name__}).") from exc

    @staticmethod
    def _process_name(pid: int) -> str:
        try:
            import psutil

            return psutil.Process(pid).name().lower()
        except Exception:
            return "unknown"

    @staticmethod
    def _state(handle: int) -> WindowState:
        user32 = ctypes.windll.user32
        if user32.IsIconic(handle):
            return "minimized"
        if user32.IsZoomed(handle):
            return "maximized"
        return "normal"

    def _info(self, wrapper, foreground: int) -> WindowInfo:
        raw_handle, raw_pid = wrapper.handle, wrapper.process_id()
        if raw_handle is None or raw_pid is None:
            # the window closed while it was being read (tasks #86 and #88: int(None) ended both jobs)
            raise EnvironmentProblem("That window closed while it was being read.")
        handle = int(raw_handle)
        rect = wrapper.rectangle()
        pid = int(raw_pid)
        return WindowInfo(handle, wrapper.window_text(), self._process_name(pid), pid,
                          (rect.left, rect.top, rect.right, rect.bottom), self._state(handle),
                          handle == foreground)

    # ───────────── windows ─────────────
    def list_windows(self) -> list[WindowInfo]:
        foreground = int(ctypes.windll.user32.GetForegroundWindow() or 0)
        result = []
        for wrapper in self._desktop().windows(visible_only=True):
            try:
                if wrapper.window_text().strip():
                    result.append(self._info(wrapper, foreground))
            except Exception:
                continue  # window closed while listing
        if foreground and all(w.handle != foreground for w in result):
            # A box an app opened (Save As, "Save changes?") belongs to that app's window in UI Automation, so it is
            # not a top-level window; but it is what has the keyboard, and the agent must be able to see and name it
            # (task #63: the Save As box was open and invisible to the agent).
            try:
                wrapper = self._wrapper(foreground)
                if wrapper.window_text().strip():
                    result.append(self._info(wrapper, foreground))
            except Exception:  # noqa: BLE001
                pass
        return result

    def owner_of(self, handle: int) -> int | None:
        """The window that opened this one as its own box (Save As, a "Save changes?" question), or None."""
        user32 = ctypes.windll.user32
        user32.GetWindow.restype = ctypes.c_void_p
        user32.GetWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        owner = user32.GetWindow(handle, GW_OWNER)
        return int(owner) if owner else None

    def screen_state(self) -> str:
        """"ok", "locked" (lock screen, or Windows' secure desktop for an admin password) or "admin_prompt"."""
        user32 = ctypes.windll.user32
        desk = user32.OpenInputDesktop(0, False, 0x0100)  # DESKTOP_SWITCHDESKTOP
        if not desk:
            return "locked"  # the input desktop is Winlogon's: locked, or a secure admin prompt
        try:
            buffer = ctypes.create_unicode_buffer(64)
            needed = ctypes.c_ulong(0)
            if user32.GetUserObjectInformationW(desk, 2, buffer, ctypes.sizeof(buffer), ctypes.byref(needed)):
                if buffer.value.lower() != "default":
                    return "locked"
        finally:
            user32.CloseDesktop(desk)
        front = self.active_window()
        process = front.process.lower() if front is not None else ""
        if process in ("lockapp.exe", "logonui.exe"):
            return "locked"
        if process == "consent.exe":
            return "admin_prompt"
        return "ok"

    def active_window(self) -> WindowInfo | None:
        handle = int(ctypes.windll.user32.GetForegroundWindow() or 0)
        if not handle:
            return None
        try:
            return self._info(self._wrapper(handle), handle)
        except Exception:  # noqa: BLE001 - the window in front closed while being read: nothing is in front
            return None

    def focus(self, handle: int) -> None:
        """Bring a window to the front. Windows refuses SetForegroundWindow to a program that did not get the last
        input, which is what made "Could not bring … to the front" repeat on the second PC (task #9). So, in turn:
        the usual UI Automation way; joining the input of the window in front (AttachThreadInput), which lifts that
        rule; and minimising then restoring the window, which Windows always lets come to the front."""
        user32 = ctypes.windll.user32
        if self._state(handle) == "minimized":
            user32.ShowWindow(handle, SW_RESTORE)
            time.sleep(0.2)
        try:
            self._wrapper(handle).set_focus()
        except Exception:  # noqa: BLE001 - the next ways are tried below
            pass
        time.sleep(0.15)
        if int(user32.GetForegroundWindow() or 0) == handle:
            return
        try:
            self._join_input_and_focus(handle)
        except Exception:  # noqa: BLE001
            pass
        if int(user32.GetForegroundWindow() or 0) == handle:
            return
        was_maximized = self._state(handle) == "maximized"
        user32.ShowWindow(handle, SW_MINIMIZE)
        time.sleep(0.25)
        user32.ShowWindow(handle, SW_MAXIMIZE if was_maximized else SW_RESTORE)
        time.sleep(0.25)
        user32.SetForegroundWindow(handle)
        time.sleep(0.1)

    @staticmethod
    def _join_input_and_focus(handle: int) -> None:
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        front = user32.GetForegroundWindow()
        mine = kernel32.GetCurrentThreadId()
        theirs = user32.GetWindowThreadProcessId(front, None) if front else 0
        target = user32.GetWindowThreadProcessId(handle, None)
        joined = [t for t in {theirs, target} if t and t != mine]
        for thread in joined:
            user32.AttachThreadInput(mine, thread, True)
        try:
            user32.AllowSetForegroundWindow(-1)  # ASFW_ANY
            user32.BringWindowToTop(handle)
            user32.SetForegroundWindow(handle)
            user32.SetActiveWindow(handle)
        finally:
            for thread in joined:
                user32.AttachThreadInput(mine, thread, False)
        time.sleep(0.15)

    def set_state(self, handle: int, state: WindowState) -> None:
        command = {"minimized": SW_MINIMIZE, "maximized": SW_MAXIMIZE, "normal": SW_RESTORE}[state]
        ctypes.windll.user32.ShowWindow(handle, command)
        time.sleep(0.25)

    def window_state(self, handle: int) -> WindowState:
        return self._state(handle)

    def window_at(self, x: int, y: int) -> WindowInfo | None:
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        user32.WindowFromPoint.restype = wintypes.HWND
        user32.WindowFromPoint.argtypes = [wintypes.POINT]
        hwnd = user32.WindowFromPoint(wintypes.POINT(int(x), int(y)))
        if not hwnd:
            return None
        root = user32.GetAncestor(hwnd, GA_ROOT) or hwnd
        try:
            return self._info(self._wrapper(int(root)), int(user32.GetForegroundWindow() or 0))
        except Exception:  # noqa: BLE001 - the window closed while being read
            return None

    def launch(self, target: str) -> None:
        try:
            os.startfile(target)  # uses Windows "App Paths", so excel.exe / winword.exe work
        except OSError as exc:
            raise EnvironmentProblem(f"Windows could not open {target}: {exc.strerror or exc}") from exc

    def launch_with(self, program: str, arguments: str) -> None:
        try:
            os.startfile(program, "open", arguments)  # Python 3.10+: no shell, the argument is passed as-is
        except OSError as exc:
            raise EnvironmentProblem(f"Windows could not start {program}: {exc.strerror or exc}") from exc

    def close(self, handle: int) -> None:
        ctypes.windll.user32.PostMessageW(handle, WM_CLOSE, 0, 0)

    # ───────────── UI Automation ─────────────
    @staticmethod
    def _control(element) -> ControlInfo:
        info = element.element_info
        rect = info.rectangle
        return ControlInfo(info.name or "", info.control_type or "", info.automation_id or "",
                           (rect.left, rect.top, rect.right, rect.bottom), bool(info.enabled))

    def controls(self, handle: int, limit: int = 80) -> list[ControlInfo]:
        wrapper = self._wrapper(handle)
        try:
            elements = wrapper.descendants(depth=8)
        except TypeError:  # older pywinauto without depth=
            elements = wrapper.descendants()
        result = []
        for element in elements:
            try:
                control = self._control(element)
            except Exception:
                continue
            if control.name or control.automation_id:
                result.append(control)
            if len(result) >= limit:
                break
        return result

    def invoke_control(self, handle: int, name: str, control_type: str | None = None,
                       check=None) -> ControlInfo:
        window = self._desktop().window(handle=handle)
        criteria = {"control_type": control_type} if control_type else {}
        element = None
        for attempt in ({"title": name}, {"title_re": f"(?i).*{re.escape(name)}.*"}):
            try:
                element = window.child_window(found_index=0, **attempt, **criteria).wrapper_object()
                break
            except Exception:
                continue
        if element is None:
            raise EnvironmentProblem(f"No control named “{name}” in this window. Use desktop.list_controls "
                                     "to see the names that exist.")
        info = self._control(element)
        if not info.enabled:
            raise EnvironmentProblem(f"“{name}” is disabled right now.")
        if check is not None:
            check(info)  # e.g. the real name is "Send" although "Se" was asked for
        try:
            element.invoke()
        except Exception:
            element.click_input()  # real mouse click on the control's centre
        time.sleep(0.25)
        return info

    def control_at(self, x: int, y: int) -> ControlInfo | None:
        try:
            _ensure_com()
            from pywinauto.controls.uiawrapper import UIAWrapper
            from pywinauto.uia_element_info import UIAElementInfo

            return self._control(UIAWrapper(UIAElementInfo.from_point(int(x), int(y))))
        except Exception:
            return None

    def focused_text(self) -> str | None:
        """Text of the control that has keyboard focus (edit boxes, documents), if it can be read."""
        try:
            _ensure_com()
            from pywinauto.uia_defines import IUIA

            element = IUIA().iuia.GetFocusedElement()
        except Exception:
            return None
        texts = self._read_element(element)
        return texts[0] if texts else None

    def _read_element(self, element) -> list[str]:
        """All non-empty texts an element exposes (Text pattern, Value pattern)."""
        found = []
        for reader in (self._text_pattern, self._value_pattern):
            try:
                text = reader(element)
            except Exception:
                continue
            if text and text.strip():
                found.append(text)
        return found

    def window_texts(self, handle: int) -> list[str]:
        """Text inside a window's document and edit boxes (e.g. Notepad's editor)."""
        texts: list[str] = []
        try:
            wrapper = self._wrapper(handle)
        except EnvironmentProblem:
            return texts
        for control_type in ("Document", "Edit"):
            try:
                elements = wrapper.descendants(control_type=control_type)
            except Exception:
                continue
            for element in elements[:5]:
                try:
                    texts += self._read_element(element.element_info.element)
                    label = element.window_text()
                    if label and label.strip():
                        texts.append(label)
                except Exception:
                    continue
        return texts

    @staticmethod
    def _value_pattern(element) -> str | None:
        from pywinauto.uia_defines import get_elem_interface

        return str(get_elem_interface(element, "Value").CurrentValue)

    @staticmethod
    def _text_pattern(element) -> str | None:
        from pywinauto.uia_defines import get_elem_interface

        return str(get_elem_interface(element, "Text").DocumentRange.GetText(-1))

    # ───────────── input ─────────────
    def type_text(self, text: str, interval: float = 0.04) -> None:
        """Key-by-key typing. Plain ASCII uses real key codes (VK_PACKET unicode events get
        dropped and reordered by Windows 11 Notepad); anything else is pasted."""
        if not all(ch.isascii() and (ch.isprintable() or ch in "\n\t") for ch in text):
            self.paste_text(text)
            return
        _ensure_com()
        from pywinauto.keyboard import send_keys

        send_keys(_escape_send_keys(text), with_spaces=True, with_tabs=True, with_newlines=True,
                  pause=max(0.0, interval), vk_packet=False)

    def paste_text(self, text: str) -> None:
        """Insert text via the clipboard (Ctrl+V), then put back what was on the clipboard before."""
        import win32clipboard
        import win32con

        previous = None
        try:
            win32clipboard.OpenClipboard()
            try:
                if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
                    previous = win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text)
            finally:
                win32clipboard.CloseClipboard()
            self._guard(lambda: self._pyautogui.hotkey("ctrl", "v"))
            time.sleep(0.3)  # let the app read the clipboard before it is restored
        finally:
            try:
                win32clipboard.OpenClipboard()
                try:
                    win32clipboard.EmptyClipboard()
                    if previous is not None:
                        win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, previous)
                finally:
                    win32clipboard.CloseClipboard()
            except Exception:
                pass

    def press(self, keys: list[str]) -> None:
        unknown = [k for k in keys if k not in self._pyautogui.KEYBOARD_KEYS]
        if unknown:
            raise ValueError(f"Unknown key name(s): {', '.join(unknown)}")
        self._guard(lambda: self._pyautogui.hotkey(*keys))

    def _guard(self, action):
        """The pyautogui corner fail-safe becomes DeskAgent's emergency stop."""
        try:
            return action()
        except self._pyautogui.FailSafeException as exc:
            from deskagent.core.errors import EmergencyStopActive

            raise EmergencyStopActive("Mouse pushed into the top-left corner: fail-safe stop.") from exc

    def move_to(self, x: int, y: int) -> None:
        self._guard(lambda: self._pyautogui.moveTo(int(x), int(y), _pause=False))

    def caps_lock_on(self) -> bool:
        import ctypes

        return bool(ctypes.windll.user32.GetKeyState(0x14) & 1)

    def release_all(self) -> None:
        """Let go of every mouse button and modifier key (after a stop, nothing stays held down)."""
        pg = self._pyautogui
        for button in ("left", "right", "middle"):
            try:
                pg.mouseUp(button=button, _pause=False)
            except Exception:  # noqa: BLE001
                pass
        for key in ("shift", "ctrl", "alt", "win", "shiftright", "ctrlright", "altright"):
            try:
                pg.keyUp(key, _pause=False)
            except Exception:  # noqa: BLE001
                pass

    def mouse_click(self, button: str = "left", clicks: int = 1) -> None:
        self._guard(lambda: self._pyautogui.click(clicks=clicks, interval=0.08, button=button, _pause=False))

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1, duration: float = 0.3) -> None:
        pg = self._pyautogui
        pg.moveTo(int(x), int(y), duration=max(0.0, duration), tween=pg.easeInOutQuad)
        pg.click(int(x), int(y), clicks=clicks, interval=0.08, button=button)

    def scroll(self, clicks: int, x: int | None = None, y: int | None = None) -> None:
        self._guard(lambda: self._pyautogui.scroll(int(clicks), x=x, y=y, _pause=False))

    def last_input_tick(self) -> int | None:
        """Windows' last real-input time: changes for your mouse/keyboard, not for DeskAgent's cursor moves."""
        from deskagent.humanspeed.activity import windows_last_input_tick

        return windows_last_input_tick()

    def cursor(self) -> tuple[int, int]:
        position = self._pyautogui.position()
        return int(position[0]), int(position[1])

    # ───────────── screen ─────────────
    def screenshot(self, region: Rect | None = None) -> Image.Image:
        with _mss() as sct:
            if region is None:
                area = sct.monitors[0]  # the whole virtual screen (all monitors)
            else:
                left, top, right, bottom = region
                area = {"left": left, "top": top, "width": max(1, right - left), "height": max(1, bottom - top)}
            shot = sct.grab(area)
            return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

    def monitors(self) -> list[MonitorInfo]:
        with _mss() as sct:
            return [MonitorInfo(i, (m["left"], m["top"], m["left"] + m["width"], m["top"] + m["height"]),
                                primary=(m["left"] == 0 and m["top"] == 0))
                    for i, m in enumerate(sct.monitors[1:], start=1)]


def create_desktop() -> WindowsDesktop | None:
    """The Windows backend, or None where desktop control is not possible (not Windows, missing packages)."""
    if sys.platform != "win32":
        return None
    try:
        return WindowsDesktop()
    except Exception:
        import logging

        logging.getLogger("deskagent.computer").exception("Desktop control unavailable")
        return None
