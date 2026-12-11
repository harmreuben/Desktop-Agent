"""Global emergency-stop hotkey: Ctrl+Alt+Shift+S, works whichever window is in front.

Uses the Windows RegisterHotKey API on its own thread. No admin rights and no
keyboard hooks: Windows only tells DeskAgent about this one key combination.
"""

from __future__ import annotations

import logging
import sys
import threading
from collections.abc import Callable

log = logging.getLogger("deskagent.computer")

HOTKEY_LABEL = "Ctrl+Alt+Shift+S"
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x0001, 0x0002, 0x0004, 0x4000
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
_HOTKEY_ID = 0xDE57


HOTKEY_KEY = "safety.estop_hotkey"
DEFAULT_COMBO = "ctrl+alt+shift+s"
_MODS = {"ctrl": MOD_CONTROL, "control": MOD_CONTROL, "alt": MOD_ALT, "shift": MOD_SHIFT}
_NAMED = {**{f"f{n}": 0x6F + n for n in range(1, 13)}, "pause": 0x13, "end": 0x23, "home": 0x24,
          "insert": 0x2D, "space": 0x20}


def parse_hotkey(combo: str) -> tuple[int, int, str]:
    """"ctrl+alt+shift+s" -> (modifiers, virtual key, "Ctrl+Alt+Shift+S"). At least two modifiers are required, so
    the shortcut can never be pressed by accident while typing."""
    parts = [p.strip().lower() for p in combo.replace(" ", "").split("+") if p.strip()]
    if not parts:
        raise ValueError("Type a shortcut such as Ctrl+Alt+Shift+S.")
    *mods, key = parts
    if len(mods) < 2 or any(m not in _MODS for m in mods) or len(set(mods)) != len(mods):
        raise ValueError("Use at least two of Ctrl, Alt and Shift plus one key, e.g. Ctrl+Alt+Shift+S.")
    if len(key) == 1 and key.isalnum():
        vk = ord(key.upper())
    elif key in _NAMED:
        vk = _NAMED[key]
    else:
        raise ValueError(f"“{key}” is not a key the shortcut can use (letters, digits, F1-F12, Pause, Home, End).")
    flags = 0
    for m in mods:
        flags |= _MODS[m]
    label = "+".join([m.capitalize() if m != "ctrl" else "Ctrl" for m in mods] + [key.upper() if len(key) == 1
                                                                                  else key.capitalize()])
    return flags, vk, label


class EmergencyHotkey:
    def __init__(self, on_press: Callable[[], None], combo: str = DEFAULT_COMBO) -> None:
        self.on_press = on_press
        self.modifiers, self.vk, self.label = parse_hotkey(combo)
        self.registered = False
        self.error: str | None = None
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._ready = threading.Event()

    def start(self) -> bool:
        if sys.platform != "win32":
            self.error = "only available on Windows"
            return False
        self._thread = threading.Thread(target=self._run, name="deskagent-hotkey", daemon=True)
        self._thread.start()
        self._ready.wait(3)
        return self.registered

    def _run(self) -> None:
        import ctypes
        from ctypes import wintypes

        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        self._thread_id = kernel32.GetCurrentThreadId()
        ok = user32.RegisterHotKey(None, _HOTKEY_ID, self.modifiers | MOD_NOREPEAT, self.vk)
        self.registered = bool(ok)
        if not ok:
            self.error = f"{self.label} is already used by another program"
            log.warning("Emergency hotkey not registered: %s", self.error)
            self._ready.set()
            return
        self._ready.set()
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY and msg.wParam == _HOTKEY_ID:
                    try:
                        self.on_press()
                    except Exception:
                        log.exception("Emergency stop handler failed")
        finally:
            user32.UnregisterHotKey(None, _HOTKEY_ID)

    def stop(self) -> None:
        if sys.platform == "win32" and self._thread_id:
            import ctypes

            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        if self._thread:
            self._thread.join(2)
