"""Cancellation tokens and a pause gate.

Both work from asyncio code *and* from worker threads (pywinauto, Excel COM
and OCR run in threads), so they are built on ``threading`` primitives.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable

from deskagent.core.errors import OperationCancelled


class CancellationToken:
    """Cancelled once, never un-cancelled. Cancelling a parent cancels its children."""

    def __init__(self, parent: CancellationToken | None = None) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._reason: str | None = None
        self._callbacks: list[Callable[[], None]] = []
        self._children: list[CancellationToken] = []
        if parent is not None:
            parent._add_child(self)

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    @property
    def reason(self) -> str | None:
        return self._reason

    def cancel(self, reason: str = "cancelled") -> None:
        with self._lock:
            if self._event.is_set():
                return
            self._reason = reason
            self._event.set()
            callbacks = list(self._callbacks)
            children = list(self._children)
            self._callbacks.clear()
        for callback in callbacks:
            try:
                callback()
            except Exception:  # a broken listener must not block cancellation
                pass
        for child in children:
            child.cancel(reason)

    def child(self) -> CancellationToken:
        return CancellationToken(parent=self)

    def _add_child(self, child: CancellationToken) -> None:
        with self._lock:
            if not self._event.is_set():
                self._children.append(child)
                return
            reason = self._reason or "cancelled"
        child.cancel(reason)

    def add_callback(self, callback: Callable[[], None]) -> None:
        with self._lock:
            if not self._event.is_set():
                self._callbacks.append(callback)
                return
        callback()

    def remove_callback(self, callback: Callable[[], None]) -> None:
        with self._lock:
            if callback in self._callbacks:
                self._callbacks.remove(callback)

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise OperationCancelled(self._reason or "cancelled")

    def wait(self, timeout: float | None = None) -> bool:
        """Block a worker thread until cancelled or timeout. Returns True if cancelled."""
        return self._event.wait(timeout)

    def sleep(self, seconds: float) -> None:
        """Thread sleep that wakes and raises immediately on cancellation."""
        if self._event.wait(max(0.0, seconds)):
            self.raise_if_cancelled()

    async def asleep(self, seconds: float) -> None:
        """asyncio sleep that wakes and raises immediately on cancellation."""
        self.raise_if_cancelled()
        loop = asyncio.get_running_loop()
        woke: asyncio.Future[None] = loop.create_future()

        def _wake() -> None:
            loop.call_soon_threadsafe(lambda: woke.done() or woke.set_result(None))

        self.add_callback(_wake)
        try:
            await asyncio.wait({woke}, timeout=max(0.0, seconds))
        finally:
            self.remove_callback(_wake)
            if not woke.done():
                woke.cancel()
        self.raise_if_cancelled()


class PauseGate:
    """Open = work may continue. Closed = work waits at the next safe point."""

    def __init__(self) -> None:
        self._open = threading.Event()
        self._open.set()
        # Called by the waiting worker thread itself: parked(True) when it stops, parked(False) when it goes on.
        self.on_park = None

    @property
    def paused(self) -> bool:
        return not self._open.is_set()

    def pause(self) -> None:
        self._open.clear()

    def resume(self) -> None:
        self._open.set()

    def checkpoint(self, token: CancellationToken | None = None, poll: float = 0.1) -> None:
        """Call between safe operations in worker threads."""
        if self._open.is_set():
            if token is not None:
                token.raise_if_cancelled()
            return
        listener = self.on_park
        if listener is not None:
            listener(True)
        try:
            while not self._open.wait(poll):
                if token is not None:
                    token.raise_if_cancelled()
        finally:
            if listener is not None:
                listener(False)
        if token is not None:
            token.raise_if_cancelled()

    async def acheckpoint(self, token: CancellationToken | None = None, poll: float = 0.1) -> None:
        """Call between safe operations in asyncio code."""
        while not self._open.is_set():
            if token is not None:
                token.raise_if_cancelled()
            await asyncio.sleep(poll)
        if token is not None:
            token.raise_if_cancelled()
