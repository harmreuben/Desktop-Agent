import asyncio
import threading

import pytest

from deskagent.core.cancellation import CancellationToken
from deskagent.core.desktop_lock import DesktopControlLock
from deskagent.core.errors import (
    EmergencyStopActive, LockTimeout, OperationCancelled, PermissionDenied,
)


def test_only_one_owner_at_a_time():
    lock = DesktopControlLock()
    lock.acquire("task-1")
    with pytest.raises(LockTimeout):
        lock.acquire("task-2", timeout=0.1)
    lock.release("task-1")
    lock.acquire("task-2", timeout=0.1)
    assert lock.owner == "task-2"


def test_reentrant_for_same_owner():
    lock = DesktopControlLock()
    with lock.hold("task-1"):
        with lock.hold("task-1"):
            assert lock.owner == "task-1"
        assert lock.owner == "task-1"
    assert lock.owner is None


def test_waiting_owner_gets_lock_when_released():
    lock = DesktopControlLock()
    lock.acquire("task-1")
    got_it = threading.Event()

    def waiter():
        lock.acquire("task-2", timeout=2)
        got_it.set()

    thread = threading.Thread(target=waiter)
    thread.start()
    assert not got_it.wait(0.2)
    lock.release("task-1")
    assert got_it.wait(1)
    thread.join()


def test_cannot_release_someone_elses_lock():
    lock = DesktopControlLock()
    lock.acquire("task-1")
    with pytest.raises(PermissionDenied):
        lock.release("task-2")


def test_assert_held():
    lock = DesktopControlLock()
    with pytest.raises(PermissionDenied):
        lock.assert_held("task-1")
    with lock.hold("task-1"):
        lock.assert_held("task-1")


def test_emergency_stop_releases_and_blocks_new_owners():
    lock = DesktopControlLock()
    lock.acquire("task-1")
    assert lock.emergency_stop() == "task-1"
    assert lock.owner is None
    with pytest.raises(EmergencyStopActive):
        lock.acquire("task-2", timeout=0.1)
    with pytest.raises(EmergencyStopActive):
        lock.assert_held("task-1")
    lock.reset_emergency()
    lock.acquire("task-2", timeout=0.1)


def test_emergency_stop_wakes_waiters():
    lock = DesktopControlLock()
    lock.acquire("task-1")
    errors = []

    def waiter():
        try:
            lock.acquire("task-2", timeout=5)
        except Exception as exc:
            errors.append(exc)

    thread = threading.Thread(target=waiter)
    thread.start()
    lock.emergency_stop()
    thread.join(2)
    assert not thread.is_alive()
    assert isinstance(errors[0], EmergencyStopActive)


def test_cancelled_waiter_gives_up():
    lock = DesktopControlLock()
    lock.acquire("task-1")
    token = CancellationToken()
    threading.Timer(0.05, token.cancel).start()
    with pytest.raises(OperationCancelled):
        lock.acquire("task-2", token=token)


def test_release_after_emergency_stop_is_harmless():
    lock = DesktopControlLock()
    lock.acquire("task-1")
    lock.emergency_stop()
    lock.release("task-1")


def test_async_acquire():
    async def scenario():
        lock = DesktopControlLock()
        await lock.acquire_async("task-1", timeout=1)
        assert lock.owner == "task-1"

    asyncio.run(scenario())
