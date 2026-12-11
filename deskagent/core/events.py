"""In-process event bus connecting the engine to the UI, Telegram and logs.

Handlers may be plain functions (called immediately in the publisher's
thread) or coroutines (scheduled on the bus's asyncio loop, if one is attached).
A failing handler never breaks the publisher or other handlers.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import threading
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from deskagent.core.clock import utc_now_iso

log = logging.getLogger("deskagent.events")

WILDCARD = "*"


@dataclass(frozen=True)
class Event:
    topic: str
    payload: dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(default_factory=utc_now_iso)


Handler = Callable[[Event], None] | Callable[[Event], Awaitable[None]]


class EventBus:
    def __init__(self, loop: asyncio.AbstractEventLoop | None = None) -> None:
        self._lock = threading.Lock()
        self._handlers: dict[str, list[Handler]] = defaultdict(list)
        self._loop = loop

    def attach_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self, topic: str, handler: Handler) -> Callable[[], None]:
        with self._lock:
            self._handlers[topic].append(handler)

        def unsubscribe() -> None:
            with self._lock:
                if handler in self._handlers.get(topic, []):
                    self._handlers[topic].remove(handler)

        return unsubscribe

    def publish(self, topic: str, **payload: Any) -> Event:
        event = Event(topic=topic, payload=payload)
        with self._lock:
            handlers = list(self._handlers.get(topic, [])) + list(self._handlers.get(WILDCARD, []))
        for handler in handlers:
            self._dispatch(handler, event)
        return event

    def _dispatch(self, handler: Handler, event: Event) -> None:
        try:
            if inspect.iscoroutinefunction(handler):
                if self._loop is None or self._loop.is_closed():
                    log.warning("Async handler for '%s' skipped: no event loop attached.", event.topic)
                    return
                future = asyncio.run_coroutine_threadsafe(handler(event), self._loop)
                future.add_done_callback(lambda f: self._report(f, event))
            else:
                handler(event)  # type: ignore[misc]
        except Exception:
            log.exception("Event handler failed for topic '%s'.", event.topic)

    @staticmethod
    def _report(future: Any, event: Event) -> None:
        if not future.cancelled() and future.exception() is not None:
            log.error("Async event handler failed for '%s': %r", event.topic, future.exception())
