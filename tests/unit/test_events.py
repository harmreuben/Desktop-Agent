import asyncio
import threading

from deskagent.core.events import EventBus


def test_subscribers_receive_events_and_can_unsubscribe():
    bus, seen = EventBus(), []
    unsubscribe = bus.subscribe("task.status", lambda e: seen.append(e.payload["status"]))
    bus.publish("task.status", status="running")
    unsubscribe()
    bus.publish("task.status", status="completed")
    assert seen == ["running"]


def test_wildcard_receives_everything():
    bus, seen = EventBus(), []
    bus.subscribe("*", lambda e: seen.append(e.topic))
    bus.publish("a")
    bus.publish("b")
    assert seen == ["a", "b"]


def test_failing_handler_does_not_break_others():
    bus, seen = EventBus(), []

    def broken(_event):
        raise RuntimeError("boom")

    bus.subscribe("x", broken)
    bus.subscribe("x", lambda e: seen.append(1))
    bus.publish("x")
    assert seen == [1]


def test_async_handler_runs_on_attached_loop_from_another_thread():
    async def scenario():
        bus, done = EventBus(asyncio.get_running_loop()), asyncio.Event()
        received = []

        async def handler(event):
            received.append(event.payload["n"])
            done.set()

        bus.subscribe("x", handler)
        threading.Thread(target=bus.publish, args=("x",), kwargs={"n": 7}).start()
        await asyncio.wait_for(done.wait(), timeout=2)
        return received

    assert asyncio.run(scenario()) == [7]
