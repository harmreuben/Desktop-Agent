import json
import random
import statistics
import threading
import time

import pytest

from deskagent.core.cancellation import CancellationToken, PauseGate
from deskagent.core.errors import EmergencyStopActive, OperationCancelled
from deskagent.core.task_state import TaskStatus
from deskagent.database.speed_repository import SpeedRepository
from deskagent.humanspeed.activity import AgentActivity, TakeoverMonitor
from deskagent.humanspeed.motion import HumanInput, mouse_path, wait_until_responding, wait_until_stable
from deskagent.humanspeed.params import SpeedParams, params_for
from deskagent.orchestration.engine import PAUSE_ON_INPUT_KEY, AgentEngine
from deskagent.tools.base import Tool
from deskagent.tools.builtin import default_registry
from tests.fakes import FakeDesktop
from tests.integration.test_tools_and_planner import ScriptedLLM

HUMAN = SpeedParams(46, 50, 60)
SLOW = SpeedParams(80, 30, 85)
FAST = SpeedParams(20, 10, 15)

# ───────────── slider → timing ─────────────


def test_profiles_order_slow_to_fast():
    for attr in ("settle", "key_interval", "click_delay", "ready_timeout"):
        assert getattr(SLOW, attr) > getattr(HUMAN, attr) > getattr(FAST, attr), attr
    assert SLOW.move_duration(800) > HUMAN.move_duration(800) > FAST.move_duration(800)


def test_move_duration_grows_with_distance_but_not_proportionally():
    short, long = HUMAN.move_duration(100), HUMAN.move_duration(1600)
    assert 0 < short < long < short * 16
    assert HUMAN.move_duration(0) == 0
    assert 0.08 <= SpeedParams(0, 0, 0).move_duration(5) and SpeedParams(100, 0, 0).move_duration(5000) <= 2.2


def test_human_profile_values_are_reasonable():
    assert 0.6 < HUMAN.move_duration(800) < 0.9  # slow enough to follow with your eyes
    assert 0.33 <= HUMAN.key_interval <= 1.0  # 1 to 3 keys a second: every key visible
    assert 0.4 < HUMAN.settle < 0.7
    assert "Mouse: about" in HUMAN.describe()


def test_typing_variation_controls_rhythm():
    rng = random.Random(1)
    even = [SpeedParams(46, 0, 60).key_delay("a", rng) for _ in range(300)]
    varied = [SpeedParams(46, 100, 60).key_delay("a", rng) for _ in range(300)]
    assert statistics.pstdev(even) < 1e-9 < statistics.pstdev(varied)
    beats = [SpeedParams(46, 100, 60).key_delay(" ", rng) for _ in range(300)]
    assert max(beats) > max(varied)  # occasional pause after a word
    assert all(0.34 <= d <= 1.0 for d in varied + beats)  # always 1 to 3 keys a second


def test_paste_rules():
    assert not HUMAN.should_paste("short") and HUMAN.should_paste("x" * 40) and HUMAN.should_paste("café")
    assert SpeedParams(typing_mode="clipboard").should_paste("hi")
    assert not SpeedParams(typing_mode="type").should_paste("x" * 400)


def test_params_follow_active_profile_and_app_overrides(db):
    repo = SpeedRepository(db)
    assert params_for(db).profile == "human"
    repo.set_active("fast")
    assert params_for(db, "notepad.exe").pause_intensity == 15
    repo.add_override("Excel", "EXCEL.EXE", "slow", "clipboard", 400)
    excel = params_for(db, "excel.exe")
    assert (excel.profile, excel.typing_mode, excel.extra_delay_ms) == ("slow", "clipboard", 400)
    assert excel.settle > SLOW.settle  # extra delay added
    repo.add_override("Paint", "MSPAINT.EXE", None, "type", 0)
    assert params_for(db, "mspaint.exe").profile == "fast" and params_for(db, "mspaint.exe").typing_mode == "type"

# ───────────── mouse paths ─────────────


@pytest.mark.parametrize("params", [FAST, HUMAN, SLOW])
def test_path_lands_exactly_and_moves_forward(params):
    rng = random.Random(7)
    start, end = (100, 900), (1500, 200)
    path = mouse_path(start, end, params, rng)
    assert (path[-1][0], path[-1][1]) == end
    assert len(path) >= 2 and all(b[2] >= a[2] for a, b in zip(path, path[1:]))
    progress = [((x - start[0]) * (end[0] - start[0]) + (y - start[1]) * (end[1] - start[1])) for x, y, _ in path]
    assert all(b >= a - 1500 for a, b in zip(progress, progress[1:]))  # never doubles back


def test_smoother_paths_are_slower_and_curvier():
    rng = random.Random(3)
    def max_bend(params):
        path = mouse_path((0, 0), (1000, 0), params, random.Random(5))
        return max(abs(y) for _, y, _ in path), path[-1][2]
    straight_bend, straight_time = max_bend(SpeedParams(0, 0, 0))
    smooth_bend, smooth_time = max_bend(SpeedParams(100, 0, 0))
    assert straight_bend == 0 and smooth_bend > 0 and smooth_time > straight_time
    assert mouse_path((5, 5), (5, 5), HUMAN, rng) == [(5, 5, 0.0)]


def test_easing_starts_and_ends_slowly():
    path = mouse_path((0, 0), (1000, 0), SpeedParams(80, 0, 0), random.Random(1))
    steps = [b[0] - a[0] for a, b in zip(path, path[1:])]
    assert steps[0] < max(steps) and steps[-1] < max(steps)

# ───────────── human input ─────────────


def human(fake, params=SpeedParams(0, 0, 0), **kw):
    return HumanInput(fake, params, kw.pop("token", CancellationToken()), rng=random.Random(2), **kw)


def test_click_moves_along_a_path_then_clicks():
    fake = FakeDesktop()
    human(fake, SpeedParams(46, 0, 0)).click(800, 400)
    assert fake.moves[-1] == (800, 400) and len(fake.moves) > 3
    assert fake.log[-1][0] == "click" and fake.log[-1][1:3] == (800, 400)


def test_typing_sends_each_key():
    fake = FakeDesktop()
    fake.add_window("Notepad", "notepad.exe")
    h = human(fake)
    assert h.enter_text("hey") == "typed"
    assert [e for e in fake.log if e[0] == "type"] == [("type", "h"), ("type", "e"), ("type", "y")]
    assert h.enter_text("x" * 30) == "pasted"


def test_you_grabbing_the_mouse_pauses_then_move_finishes_from_new_spot():
    fake = FakeDesktop()
    gate = PauseGate()
    events = []

    def grab(desktop, point):
        if len(desktop.moves) == 3 and not events:
            desktop._cursor = (5, 900)  # you yank the mouse away

    fake.on_move = grab

    def on_user_input(kind):
        events.append(kind)
        gate.pause()
        threading.Timer(0.2, gate.resume).start()  # you click Resume

    h = human(fake, SpeedParams(46, 0, 0), gate=gate, on_user_input=on_user_input)
    started = time.monotonic()
    h.move(900, 500)
    assert events == ["mouse"] and h.takeovers == 1
    assert fake.moves[-1] == (900, 500)
    assert time.monotonic() - started >= 0.2  # it really waited for you


def test_cancel_and_pause_stop_mid_movement():
    fake = FakeDesktop()
    token = CancellationToken()
    fake.on_move = lambda d, p: token.cancel("stop") if len(d.moves) == 2 else None
    with pytest.raises(OperationCancelled):
        human(fake, SpeedParams(80, 0, 0), token=token).move(1500, 900)
    assert len(fake.moves) == 2  # stopped right away, not at the end of the move


def test_activity_marks_agent_input():
    fake = FakeDesktop()
    activity = AgentActivity()
    seen = []
    fake.on_move = lambda d, p: seen.append(activity.acting)
    human(fake, SpeedParams(30, 0, 0), activity=activity).move(400, 300)
    assert seen and all(seen) and activity.last_cursor == (400, 300)


def test_wait_until_stable_and_responding():
    fake = FakeDesktop()
    handle = fake.add_window("Book1 - Excel (Not Responding)", "excel.exe")
    token = CancellationToken()
    assert wait_until_stable(fake, None, token, timeout=1.0)
    frames = iter(range(100))
    fake.screenshot = lambda region=None: FakeDesktop.screenshot(_bump(fake, next(frames)))
    assert not wait_until_stable(fake, None, token, timeout=0.4)  # keeps changing
    threading.Timer(0.3, lambda: fake.windows[handle].update(title="Book1 - Excel")).start()
    assert wait_until_responding(fake, handle, token, timeout=2.0)


def _bump(fake, n):
    fake.version = n
    return fake

# ───────────── takeover monitor ─────────────


def _monitor(state, activity=None):
    return TakeoverMonitor(activity=activity or AgentActivity(), cursor=lambda: state["cursor"],
                           last_input=lambda: state["tick"], task_in_control=lambda: state["task"],
                           enabled=lambda: state["enabled"], on_takeover=state["hits"].append)


def test_monitor_detects_mouse_and_keyboard_only_while_a_task_has_control():
    state = {"cursor": (100, 100), "tick": 1000, "task": False, "enabled": True, "hits": []}
    monitor = _monitor(state)
    state["cursor"] = (600, 600)
    assert monitor.tick() is None  # no task in control: your mouse is yours
    state["task"] = True
    state["cursor"] = (100, 100)
    monitor.tick()  # baseline
    state["cursor"] = (110, 105)
    assert monitor.tick() is None  # tiny drift is ignored
    state["cursor"] = (900, 400)
    state["tick"] = 1500  # you really moved it: Windows saw hardware input
    assert monitor.tick() == "mouse"
    monitor.tick()  # new baseline
    state["tick"] = 2000
    assert monitor.tick() == "keyboard"
    state["enabled"] = False
    state["tick"] = 3000
    assert monitor.tick() is None
    assert state["hits"] == ["mouse", "keyboard"]


def test_monitor_ignores_the_agents_own_input():
    activity = AgentActivity()
    state = {"cursor": (0, 0), "tick": 1, "task": True, "enabled": True, "hits": []}
    monitor = _monitor(state, activity)
    monitor.tick()
    activity.begin()
    state["cursor"], state["tick"] = (700, 700), 50
    assert monitor.tick() is None
    activity.end((700, 700))
    assert monitor.tick() is None  # just after the agent's input
    assert state["hits"] == []

def test_windows_snapping_the_pointer_is_not_you():
    """A new dialog with "Snap To default button" moves the pointer, but no hardware input happened."""
    state = {"cursor": (100, 100), "tick": 1000, "task": True, "enabled": True, "hits": []}
    monitor = _monitor(state)
    monitor.tick()  # baseline
    state["cursor"] = (800, 450)  # jumped onto the dialog's button
    assert monitor.tick() is None
    state["cursor"], state["tick"] = (300, 300), 1200  # now you really move it
    assert monitor.tick() == "mouse"
    assert state["hits"] == ["mouse"]

def test_a_move_carries_on_when_windows_snaps_the_pointer():
    """With Windows' input counter unchanged, a pointer jump mid-move is Windows, not you: no pause."""
    fake = FakeDesktop()
    fake.last_input_tick = lambda: 1000  # no hardware input happens

    def snap(desktop, point):
        if len(desktop.moves) == 3:
            desktop._cursor = (640, 400)  # a dialog's "Snap To" default button
    fake.on_move = snap
    events = []
    h = human(fake, SpeedParams(46, 0, 0), on_user_input=events.append)
    h.move(900, 500)
    assert events == [] and h.takeovers == 0 and fake.cursor() == (900, 500)

# ───────────── engine ─────────────


def _plan(*steps):
    return json.dumps({"goal": "g", "steps": [{"description": d, "tool": t, "arguments": a} for d, t, a in steps]})


def test_pause_holds_task_between_steps_and_resume_continues(ctx, tmp_path):
    engine = AgentEngine(ctx, lambda: ScriptedLLM(_plan(("Hi", "agent.reply", {"text": "hi"}))), home=tmp_path)
    events = []
    ctx.bus.subscribe("agent.paused", lambda e: events.append(e.payload["paused"]))
    engine.pause("lunch", actor="you")
    task = ctx.tasks.create_task("hi", "desktop")
    worker = threading.Thread(target=engine.run_task, args=(task.id,))
    worker.start()
    time.sleep(0.4)
    try:
        assert worker.is_alive()
        assert ctx.tasks.get(task.id).status in (TaskStatus.PLANNING, TaskStatus.PAUSED)
    finally:
        engine.resume()
    worker.join(3)
    assert ctx.tasks.get(task.id).status == TaskStatus.COMPLETED
    assert events == [True, False] and ctx.audit.recent(action="agent.pause")


def test_user_input_pauses_only_when_enabled(ctx, tmp_path):
    engine = AgentEngine(ctx, lambda: None, home=tmp_path)
    ctx.preferences.set(PAUSE_ON_INPUT_KEY, False)
    engine.user_input_detected("mouse")
    assert not engine.paused
    ctx.preferences.set(PAUSE_ON_INPUT_KEY, True)
    engine.user_input_detected("mouse")
    assert engine.paused and engine.pause_reason == "you used the mouse"


def test_emergency_stop_while_paused_cancels_and_unpauses(ctx, tmp_path):
    engine = AgentEngine(ctx, lambda: ScriptedLLM(_plan(("Hi", "agent.reply", {"text": "hi"}))), home=tmp_path)
    engine.pause()
    task = ctx.tasks.create_task("hi", "desktop")
    worker = threading.Thread(target=engine.run_task, args=(task.id,))
    worker.start()
    time.sleep(0.3)
    engine.emergency_stop()
    worker.join(3)
    assert ctx.tasks.get(task.id).status == TaskStatus.CANCELLED and not engine.paused


def test_fail_safe_corner_triggers_emergency_stop(ctx, tmp_path):
    class Corner(Tool):
        name = "test.corner"
        description = "hits the fail-safe"

        def run(self, args, c):
            raise EmergencyStopActive("Mouse pushed into the top-left corner: fail-safe stop.")

    registry = default_registry()
    registry.register(Corner())
    engine = AgentEngine(ctx, lambda: ScriptedLLM(_plan(("x", "test.corner", {}))), registry=registry,
                         home=tmp_path, desktop=FakeDesktop())
    task = ctx.tasks.create_task("x", "desktop")
    engine.run_task(task.id)
    assert ctx.tasks.get(task.id).status == TaskStatus.CANCELLED
    assert engine.emergency_stopped and ctx.audit.recent(action="agent.emergency_stop")[0]["actor"] == "fail-safe corner"


def test_takeover_monitor_wiring(ctx, tmp_path):
    fake = FakeDesktop()
    engine = AgentEngine(ctx, lambda: None, home=tmp_path, desktop=fake)
    monitor = engine.takeover_monitor()
    ctx.desktop_lock.acquire("task:5")
    monitor.tick()
    fake._cursor = (800, 800)
    assert monitor.tick() == "mouse" and engine.paused
    assert AgentEngine(ctx, lambda: None, home=tmp_path).takeover_monitor() is None


# ── cursor accuracy (the move is checked, not assumed) ──

def _fast():
    return FAST


def test_cursor_position_is_checked_and_reported():
    fake = FakeDesktop()
    human = HumanInput(fake, _fast(), CancellationToken(), rng=random.Random(1))
    human.move(640, 410)
    assert fake.cursor() == (640, 410) and human.last_error == 0


def test_a_small_miss_is_corrected():
    fake = FakeDesktop()
    misses = {"left": 1}

    def nudged(desk, point):  # the last step lands 6 px off once (e.g. a rounding error)
        if point == (300, 300) and misses["left"]:
            misses["left"] -= 1
            desk._cursor = (306, 300)

    fake.on_move = nudged
    human = HumanInput(fake, _fast(), CancellationToken(), rng=random.Random(2))
    human.move(300, 300)
    assert fake.cursor() == (300, 300) and human.last_error == 0


def test_wrong_scaling_is_reported_not_hidden():
    from deskagent.humanspeed.motion import CursorMissed

    fake = FakeDesktop()
    original = fake.move_to

    def scaled(x, y):  # 125 % display scaling handled wrongly: every move lands too far
        original(round(x * 1.25), round(y * 1.25))

    fake.move_to = scaled
    human = HumanInput(fake, _fast(), CancellationToken(), rng=random.Random(3))
    with pytest.raises(CursorMissed, match="display scaling"):
        human.click(400, 300)
    assert not any(entry[0] == "click" for entry in fake.log)  # never clicked a spot it could not confirm


def test_click_refused_when_another_app_covers_the_spot():
    from deskagent.humanspeed.motion import CursorMissed

    fake = FakeDesktop()
    fake.add_window("Untitled - Notepad", "notepad.exe")
    fake.add_window("Calculator", "calc.exe")  # now in front, covering everything
    human = HumanInput(fake, _fast(), CancellationToken(), rng=random.Random(4))
    with pytest.raises(CursorMissed, match="covered by"):
        human.click(200, 200, expect_process="notepad.exe")
    assert not any(entry[0] == "click" for entry in fake.log)


def test_task_shows_paused_while_it_waits_and_running_after(ctx, tmp_path):
    seen = []
    engine = AgentEngine(ctx, lambda: ScriptedLLM(_plan(("A", "agent.reply", {"text": "a"}),
                                                        ("B", "agent.reply", {"text": "b"}))), home=tmp_path)
    task = ctx.tasks.create_task("two steps", "desktop")
    ctx.bus.subscribe("task.status", lambda e: seen.append(e.payload.get("status")))
    engine.pause("checking")
    worker = threading.Thread(target=engine.run_task, args=(task.id,))
    worker.start()
    deadline = time.monotonic() + 10  # a busy PC may take a while to reach the pause point
    while time.monotonic() < deadline and ctx.tasks.get(task.id).status != TaskStatus.PAUSED:
        time.sleep(0.05)
    try:
        assert ctx.tasks.get(task.id).status == TaskStatus.PAUSED
    finally:
        engine.resume()
    worker.join(3)
    assert ctx.tasks.get(task.id).status == TaskStatus.COMPLETED
    assert "paused" in seen and seen.index("paused") < len(seen) - 1


def test_time_and_step_limits_stop_a_task(ctx, tmp_path):
    many = _plan(*[(f"S{i}", "agent.reply", {"text": str(i)}) for i in range(5)])
    ctx.preferences.set("agent.max_task_steps", 3, "test")
    engine = AgentEngine(ctx, lambda: ScriptedLLM(many), home=tmp_path)
    done = engine.run_task(ctx.tasks.create_task("many steps", "desktop").id)
    assert done.status == TaskStatus.FAILED and "limit of 3 steps" in done.error_message
    assert len([s for s in ctx.tasks.steps(done.id) if s["status"] == "succeeded"]) == 3

    ctx.preferences.set("agent.max_task_steps", 300, "test")
    ctx.preferences.set("agent.max_task_minutes", 0.000001, "test")
    engine = AgentEngine(ctx, lambda: ScriptedLLM(many), home=tmp_path)
    done = engine.run_task(ctx.tasks.create_task("slow", "desktop").id)
    assert done.status == TaskStatus.FAILED and "time limit" in done.error_message


def test_held_keys_and_buttons_are_released(ctx, tmp_path):
    fake = FakeDesktop()
    engine = AgentEngine(ctx, lambda: ScriptedLLM(_plan(("Hi", "agent.reply", {"text": "hi"}))), home=tmp_path,
                         desktop=fake)
    engine.run_task(ctx.tasks.create_task("hi", "desktop").id)
    assert ("release_all",) in fake.log            # after every task
    fake.log.clear()
    engine.emergency_stop()
    assert ("release_all",) in fake.log            # and at once on Emergency Stop
    engine.resume_control()


def test_take_control_holds_until_given_back(ctx, tmp_path):
    fake = FakeDesktop()
    engine = AgentEngine(ctx, lambda: ScriptedLLM(_plan(("A", "agent.reply", {"text": "a"}))), home=tmp_path,
                         desktop=fake)
    engine.take_control()
    assert engine.paused and ("release_all",) in fake.log
    engine.user_input_detected("mouse")      # moving the mouse never gives control back by itself
    assert engine.paused
    engine.give_back_control()
    assert not engine.paused


def test_emergency_shortcut_can_be_changed_but_not_to_a_risky_one():
    from deskagent.computer.hotkey import parse_hotkey

    assert parse_hotkey("ctrl+alt+shift+s")[2] == "Ctrl+Alt+Shift+S"
    mods, vk, label = parse_hotkey("Ctrl + Alt + F12")
    assert vk == 0x7B and label == "Ctrl+Alt+F12"
    for bad in ("s", "ctrl+s", "ctrl+alt+", "ctrl+alt+tab", "win+alt+x"):
        with pytest.raises(ValueError):
            parse_hotkey(bad)


def test_cursor_moves_evenly_in_small_steps():
    """Each point of a move happens at its own moment, measured from the start, so the motion is even."""
    from deskagent.core.cancellation import CancellationToken
    from deskagent.humanspeed.motion import HumanInput
    from deskagent.humanspeed.params import SpeedParams

    fake = FakeDesktop()
    stamps = []
    real_move = fake.move_to

    def timed_move(x, y):
        stamps.append(time.perf_counter())
        real_move(x, y)
    fake.move_to = timed_move
    human = HumanInput(fake, SpeedParams(46, 50, 60, profile="human_like"), CancellationToken())
    human.move(900, 500)
    gaps = [b - a for a, b in zip(stamps, stamps[1:])]
    assert len(stamps) >= 40 and fake.cursor() == (900, 500)
    assert max(gaps) < 0.05            # no long stall in the middle of a move
    assert 0.4 < stamps[-1] - stamps[0] < 1.2
