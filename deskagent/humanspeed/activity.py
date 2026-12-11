"""Telling the agent's own input apart from yours, and pausing when you take over.

While a task controls the desktop, DeskAgent knows exactly where it last put the
mouse and when it last pressed a key. If the mouse is somewhere else, or Windows
reports keyboard/mouse input while the agent wasn't sending any, that was you:
the agent pauses instead of fighting you for control.
"""

from __future__ import annotations

import ctypes
import math
import sys
import threading
import time
from collections.abc import Callable

MOVE_TOLERANCE = 25      # pixels the cursor may drift before it counts as you moving it
QUIET_AFTER_INPUT = 0.3  # seconds after the agent's own input during which input is attributed to it


class AgentActivity:
    """Shared record of the agent's own input."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._depth = 0
        self.last_cursor: tuple[int, int] | None = None
        self.last_input_end = 0.0

    @property
    def acting(self) -> bool:
        with self._lock:
            return self._depth > 0 or time.monotonic() - self.last_input_end < QUIET_AFTER_INPUT

    def begin(self) -> None:
        with self._lock:
            self._depth += 1

    def end(self, cursor: tuple[int, int] | None = None) -> None:
        with self._lock:
            self._depth = max(0, self._depth - 1)
            self.last_input_end = time.monotonic()
            if cursor is not None:
                self.last_cursor = cursor

    def moved_cursor(self, cursor: tuple[int, int]) -> None:
        with self._lock:
            self.last_cursor = cursor


def windows_last_input_tick() -> int | None:
    """Milliseconds-since-boot of the last keyboard/mouse input (Windows), else None."""
    if sys.platform != "win32":
        return None

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

    info = LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return None
    return int(info.dwTime)


def distance(a: tuple[int, int], b: tuple[int, int]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


class TakeoverMonitor:
    """Watches for your input while a task holds the desktop; calls ``on_takeover`` once per takeover."""

    def __init__(self, *, activity: AgentActivity, cursor: Callable[[], tuple[int, int]],
                 last_input: Callable[[], int | None], task_in_control: Callable[[], bool],
                 enabled: Callable[[], bool], on_takeover: Callable[[str], None], interval: float = 0.1) -> None:
        self.activity = activity
        self.cursor = cursor
        self.last_input = last_input
        self.task_in_control = task_in_control
        self.enabled = enabled
        self.on_takeover = on_takeover
        self.interval = interval
        self._baseline: tuple[tuple[int, int], int | None] | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def tick(self) -> str | None:
        """One check. Returns 'mouse' or 'keyboard' when you took over, else None."""
        if not self.enabled() or not self.task_in_control():
            self._baseline = None
            return None
        cursor, tick = self.cursor(), self.last_input()
        if self.activity.acting or self._baseline is None:
            self._baseline = (cursor, tick)
            return None
        base_cursor, base_tick = self._baseline
        expected = self.activity.last_cursor or base_cursor
        real_input = tick is None or base_tick is None or tick != base_tick
        if distance(cursor, base_cursor) > MOVE_TOLERANCE and distance(cursor, expected) > MOVE_TOLERANCE:
            if not real_input:
                # Windows moved the pointer itself (e.g. "Snap To" the default button of a new dialog), not you.
                self._baseline = (cursor, base_tick)
                return None
            kind = "mouse"
        elif tick is not None and base_tick is not None and tick != base_tick:
            kind = "keyboard"
        else:
            return None
        self._baseline = None
        self.on_takeover(kind)
        return kind

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="deskagent-takeover", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self.tick()
            except Exception:
                self._baseline = None  # e.g. screen locked; try again next tick

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(2)
