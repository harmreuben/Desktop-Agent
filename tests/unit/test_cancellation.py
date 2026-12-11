import asyncio
import threading
import time

import pytest

from deskagent.core.cancellation import CancellationToken, PauseGate
from deskagent.core.errors import OperationCancelled


def test_cancel_sets_reason_and_raises():
    token = CancellationToken()
    assert not token.cancelled
    token.cancel("emergency stop")
    assert token.cancelled and token.reason == "emergency stop"
    with pytest.raises(OperationCancelled, match="emergency stop"):
        token.raise_if_cancelled()


def test_cancel_is_idempotent_and_keeps_first_reason():
    token = CancellationToken()
    token.cancel("first")
    token.cancel("second")
    assert token.reason == "first"


def test_parent_cancels_children_including_late_children():
    parent = CancellationToken()
    child = parent.child()
    grandchild = child.child()
    parent.cancel("stop")
    assert child.cancelled and grandchild.cancelled
    late = parent.child()
    assert late.cancelled and late.reason == "stop"


def test_child_cancel_does_not_cancel_parent():
    parent = CancellationToken()
    parent.child().cancel()
    assert not parent.cancelled


def test_thread_sleep_wakes_immediately_on_cancel():
    token = CancellationToken()
    threading.Timer(0.05, token.cancel, args=("stop",)).start()
    started = time.monotonic()
    with pytest.raises(OperationCancelled):
        token.sleep(5)
    assert time.monotonic() - started < 1


def test_async_sleep_wakes_immediately_on_cancel():
    async def scenario():
        token = CancellationToken()
        asyncio.get_running_loop().call_later(0.05, token.cancel, "stop")
        started = time.monotonic()
        with pytest.raises(OperationCancelled):
            await token.asleep(5)
        return time.monotonic() - started

    assert asyncio.run(scenario()) < 1


def test_async_sleep_completes_when_not_cancelled():
    async def scenario():
        await CancellationToken().asleep(0.01)

    asyncio.run(scenario())


def test_pause_gate_blocks_until_resumed():
    gate = PauseGate()
    gate.pause()
    passed = threading.Event()

    def worker():
        gate.checkpoint()
        passed.set()

    thread = threading.Thread(target=worker)
    thread.start()
    assert not passed.wait(0.2)
    gate.resume()
    assert passed.wait(1)
    thread.join()


def test_paused_work_can_still_be_cancelled():
    gate, token = PauseGate(), CancellationToken()
    gate.pause()
    threading.Timer(0.05, token.cancel, args=("stop",)).start()
    with pytest.raises(OperationCancelled):
        gate.checkpoint(token, poll=0.01)


def test_async_pause_gate():
    async def scenario():
        gate = PauseGate()
        gate.pause()
        asyncio.get_running_loop().call_later(0.05, gate.resume)
        await asyncio.wait_for(gate.acheckpoint(poll=0.01), timeout=1)

    asyncio.run(scenario())
