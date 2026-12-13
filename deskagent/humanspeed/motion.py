"""Human-paced input: curved, eased mouse movement; varied typing; settling and readiness waits.

Every small step checks for cancel, emergency stop and pause, so the agent stops
mid-movement, not after it. If the cursor is not where the agent left it, you moved
it: the agent pauses (if enabled) and then carries on from wherever the mouse is.
"""

from __future__ import annotations

import random
import sys
import time
from collections.abc import Callable

from deskagent.computer.backend import Rect
from deskagent.computer.screen import has_changed
from deskagent.core.cancellation import CancellationToken, PauseGate
from deskagent.core.errors import EnvironmentProblem
from deskagent.humanspeed.activity import MOVE_TOLERANCE, AgentActivity, distance
from deskagent.humanspeed.params import SpeedParams

STEP_HZ = 100  # points per second along a move; timed against a precise clock, so the motion is even


class _FineTimer:
    """On Windows, ask for 1 ms timer ticks while the cursor moves (the default 15.6 ms makes the steps
    uneven, which shows as stutter). Released straight after the move."""

    def __enter__(self):
        self._on = False
        if sys.platform == "win32":
            try:
                import ctypes

                self._on = ctypes.windll.winmm.timeBeginPeriod(1) == 0
            except Exception:  # noqa: BLE001
                self._on = False
        return self

    def __exit__(self, *exc):
        if self._on:
            try:
                import ctypes

                ctypes.windll.winmm.timeEndPeriod(1)
            except Exception:  # noqa: BLE001
                pass
        return False


def mouse_path(start: tuple[int, int], end: tuple[int, int], params: SpeedParams,
               rng: random.Random) -> list[tuple[int, int, float]]:
    """Points (x, y, seconds since start) along a gently curved, eased path. Ends exactly on ``end``."""
    dist = distance(start, end)
    duration = params.move_duration(dist)
    if duration <= 0:
        return [(end[0], end[1], 0.0)]
    steps = max(2, int(duration * STEP_HZ))
    # Bend the path sideways a little (a straight line is not how hands move).
    bend = dist * params.curve * rng.uniform(-1.0, 1.0)
    bend = max(-80.0, min(80.0, bend))
    mx, my = (start[0] + end[0]) / 2, (start[1] + end[1]) / 2
    nx, ny = -(end[1] - start[1]) / dist, (end[0] - start[0]) / dist
    cx, cy = mx + nx * bend, my + ny * bend
    points = []
    for i in range(1, steps + 1):
        s = i / steps
        e = params.ease(s)
        x = (1 - e) ** 2 * start[0] + 2 * (1 - e) * e * cx + e ** 2 * end[0]
        y = (1 - e) ** 2 * start[1] + 2 * (1 - e) * e * cy + e ** 2 * end[1]
        points.append((round(x), round(y), s * duration))
    points[-1] = (end[0], end[1], duration)
    return points


AIM_TOLERANCE = 2      # pixels: how far the cursor may end from its target before it is corrected
AIM_CORRECTIONS = 2    # small corrections before the move is reported as failed


class CursorMissed(EnvironmentProblem):
    """The cursor did not end where it was sent (wrong scaling, a blocked move, another program)."""


class HumanInput:
    def __init__(self, desktop, params: SpeedParams, token: CancellationToken, *,
                 gate: PauseGate | None = None, activity: AgentActivity | None = None,
                 on_user_input: Callable[[str], None] | None = None, rng: random.Random | None = None,
                 last_input: Callable[[], int | None] | None = None) -> None:
        self.desktop = desktop
        self.params = params
        self.token = token
        self.gate = gate
        self.activity = activity or AgentActivity()
        self.on_user_input = on_user_input
        self.rng = rng or random.Random()
        self.takeovers = 0
        self.last_error: float | None = None   # pixels between target and where the cursor really ended
        # Windows' real-input counter (changes only for your mouse/keyboard); comes from the real desktop, fakes have none
        self.last_input = last_input if last_input is not None else getattr(desktop, "last_input_tick", None)

    # ── control points ──
    def _wait_if_paused(self) -> None:
        if self.gate is not None:
            self.gate.checkpoint(self.token)
        self.token.raise_if_cancelled()

    def _tick(self) -> int | None:
        try:
            return self.last_input() if self.last_input is not None else None
        except Exception:  # noqa: BLE001
            return None

    def _user_moved_mouse(self) -> None:
        self.takeovers += 1
        if self.on_user_input is not None:
            self.on_user_input("mouse")
        self.activity.end()
        try:
            self._wait_if_paused()  # blocks here until you resume (or stop)
        finally:
            self.activity.begin()

    # ── mouse ──
    def move(self, x: int, y: int) -> None:
        self.activity.begin()
        try:
            for _attempt in range(3):
                start = self.desktop.cursor()
                last = start
                start_tick = self._tick()
                interrupted = False
                path = mouse_path(start, (x, y), self.params, self.rng)
                with _FineTimer():
                    began = time.perf_counter()
                    for index, (px, py, t) in enumerate(path):
                        self._wait_if_paused()
                        late = time.perf_counter() - began - t
                        if late > 0.03 and index < len(path) - 1:
                            continue  # behind schedule: skip this point instead of slowing down unevenly
                        if distance(self.desktop.cursor(), last) > MOVE_TOLERANCE:
                            tick = self._tick()
                            if start_tick is None or tick is None or tick != start_tick:
                                self._user_moved_mouse()
                                interrupted = True
                                break
                            # Windows moved the pointer itself (a dialog's "Snap To"), not you: carry on.
                        self.desktop.move_to(px, py)
                        last = (px, py)
                        self.activity.moved_cursor(last)
                        if index + 1 < len(path):  # wait until the next point's moment, measured from the start
                            wait = path[index + 1][2] - (time.perf_counter() - began)
                            if wait > 0:
                                self.token.sleep(wait)
                if not interrupted:
                    break
            else:
                self.desktop.move_to(x, y)  # still interrupted after resuming: finish directly
                self.activity.moved_cursor((x, y))
            self._verify_position(x, y)
        finally:
            self.activity.end(self.desktop.cursor())

    def _verify_position(self, x: int, y: int) -> None:
        """Read where the cursor really is; correct small misses; never report a move that did not land."""
        for attempt in range(AIM_CORRECTIONS + 1):
            actual = self.desktop.cursor()
            error = distance(actual, (x, y))
            if error <= AIM_TOLERANCE:
                self.last_error = error
                return
            if attempt == AIM_CORRECTIONS:
                break
            self._wait_if_paused()
            self.desktop.move_to(x, y)
            self.activity.moved_cursor((x, y))
            self.token.sleep(0.02)
        self.last_error = error
        raise CursorMissed(f"The cursor was sent to ({x}, {y}) but is at {actual} ({error:.0f} px away). "
                           "Check the display scaling, or whether another program is moving the mouse.")

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1, *,
              expect_process: str | None = None) -> None:
        """Move, check the cursor really is on the target (and, with ``expect_process``, that this app's window
        is the one under it), then click once. Never clicks a spot it cannot confirm."""
        self.move(x, y)
        self.token.sleep(self.params.click_delay)
        self._wait_if_paused()
        self._verify_position(x, y)  # nothing moved it during the pause before the click
        if expect_process is not None:
            under = self.desktop.window_at(x, y)
            if under is None or under.process.lower() != expect_process.lower():
                found = under.describe() if under is not None else "nothing"
                raise CursorMissed(f"Not clicked: the spot ({x}, {y}) is covered by {found}, "
                                   f"not the {expect_process} window.")
        self.activity.begin()
        try:
            self.desktop.mouse_click(button, clicks)
        finally:
            self.activity.end(self.desktop.cursor())

    def scroll(self, amount: int, x: int, y: int) -> None:
        self.move(x, y)
        self.activity.begin()
        try:
            step = 1 if amount > 0 else -1
            for _ in range(abs(amount)):
                self._wait_if_paused()
                self.desktop.scroll(step, x, y)
                self.token.sleep(self.params.key_interval)
        finally:
            self.activity.end()

    # ── keyboard ──
    def type(self, text: str, guard: Callable[[], bool] | None = None) -> int:
        """Type key by key. ``guard`` is checked before every key (6.0): when it says no (the window lost the
        keyboard) typing stops before that key. Returns how many characters were typed."""
        text = text.replace("\r\n", "\n")
        self.activity.begin()
        try:
            for count, char in enumerate(text):
                self._wait_if_paused()
                if guard is not None and not guard():
                    return count
                self.desktop.type_text(char, 0.0)
                self.token.sleep(self.params.key_delay(char, self.rng))
            return len(text)
        finally:
            self.activity.end()

    def paste(self, text: str) -> None:
        self._wait_if_paused()
        self.activity.begin()
        try:
            self.desktop.paste_text(text)
        finally:
            self.activity.end()

    def enter_text(self, text: str) -> str:
        """Paste or type, following the speed settings. Returns 'pasted' or 'typed'."""
        if self.params.should_paste(text):
            self.paste(text)
            return "pasted"
        self.type(text)
        return "typed"

    def press(self, keys: list[str]) -> None:
        self._wait_if_paused()
        self.activity.begin()
        try:
            self.desktop.press(keys)
        finally:
            self.activity.end()

    # ── waiting ──
    def settle(self, region: Rect | None = None) -> bool:
        """Give the app time to react, then wait (briefly) until the screen stops changing."""
        self.token.sleep(self.params.settle)
        return wait_until_stable(self.desktop, region, self.token, timeout=self.params.settle * 3)


def wait_until_stable(desktop, region: Rect | None, token: CancellationToken, timeout: float,
                      interval: float = 0.15, needed: int = 2) -> bool:
    """True once the screen (or region) shows no change for ``needed`` checks in a row."""
    deadline = time.monotonic() + max(0.0, timeout)
    previous = desktop.screenshot(region)
    calm = 0
    while time.monotonic() < deadline:
        token.sleep(interval)
        current = desktop.screenshot(region)
        calm = calm + 1 if not has_changed(previous, current) else 0
        if calm >= needed:
            return True
        previous = current
    return False


def wait_until_responding(desktop, handle: int, token: CancellationToken, timeout: float) -> bool:
    """Windows adds “(Not Responding)” to the title of a hung app; wait for it to recover."""
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        window = next((w for w in desktop.list_windows() if w.handle == handle), None)
        if window is None or "(not responding)" not in window.title.lower():
            return window is not None
        if time.monotonic() >= deadline:
            return False
        token.sleep(0.25)

