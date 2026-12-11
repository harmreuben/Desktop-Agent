"""The desktop-control lock.

Only one owner (a task, or the user via the UI) may drive the mouse and
keyboard at a time. Every input-producing tool must hold this lock. The
emergency stop clears the owner and refuses new owners until it is reset.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

from deskagent.core.cancellation import CancellationToken
from deskagent.core.errors import EmergencyStopActive, LockTimeout, PermissionDenied


class DesktopControlLock:
    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._owner: str | None = None
        self._depth = 0
        self._emergency = False

    @property
    def owner(self) -> str | None:
        with self._cond:
            return self._owner

    @property
    def emergency_stopped(self) -> bool:
        with self._cond:
            return self._emergency

    def acquire(
        self,
        owner: str,
        timeout: float | None = None,
        token: CancellationToken | None = None,
        poll: float = 0.1,
    ) -> None:
        """Take control. Re-entrant for the same owner. Raises on timeout/stop/cancel."""
        if not owner:
            raise ValueError("owner is required")
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._cond:
            while True:
                if self._emergency:
                    raise EmergencyStopActive("Emergency stop is active; desktop control refused.")
                if token is not None:
                    token.raise_if_cancelled()
                if self._owner is None or self._owner == owner:
                    self._owner = owner
                    self._depth += 1
                    return
                wait_for = poll
                if deadline is not None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise LockTimeout(
                            f"Desktop control is held by '{self._owner}'; '{owner}' timed out."
                        )
                    wait_for = min(poll, remaining)
                self._cond.wait(wait_for)

    def release(self, owner: str) -> None:
        with self._cond:
            if self._owner is None:
                return  # already released (e.g. by emergency stop)
            if self._owner != owner:
                raise PermissionDenied(
                    f"'{owner}' cannot release desktop control held by '{self._owner}'."
                )
            self._depth -= 1
            if self._depth <= 0:
                self._owner = None
                self._depth = 0
                self._cond.notify_all()

    def assert_held(self, owner: str) -> None:
        """Input tools call this right before sending mouse/keyboard events."""
        with self._cond:
            if self._emergency:
                raise EmergencyStopActive("Emergency stop is active.")
            if self._owner != owner:
                raise PermissionDenied(f"'{owner}' does not hold desktop control.")

    @contextmanager
    def hold(
        self, owner: str, timeout: float | None = None, token: CancellationToken | None = None
    ) -> Iterator[None]:
        self.acquire(owner, timeout=timeout, token=token)
        try:
            yield
        finally:
            self.release(owner)

    async def acquire_async(
        self, owner: str, timeout: float | None = None, token: CancellationToken | None = None
    ) -> None:
        await asyncio.to_thread(self.acquire, owner, timeout, token)

    def emergency_stop(self) -> str | None:
        """Force-release control and refuse new owners. Returns the previous owner."""
        with self._cond:
            previous = self._owner
            self._emergency = True
            self._owner = None
            self._depth = 0
            self._cond.notify_all()
            return previous

    def reset_emergency(self) -> None:
        with self._cond:
            self._emergency = False
            self._cond.notify_all()
