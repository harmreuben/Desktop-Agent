"""Real desktop tests. They move the mouse, type and open windows, so they only run on request:

    .\\scripts\\run_tests.ps1 -Desktop

Close Notepad before running. Don't touch the mouse or keyboard while they run (about a minute).
"""

from __future__ import annotations

import shutil
import time
import uuid
from pathlib import Path

import pytest

pytestmark = [pytest.mark.windows, pytest.mark.desktop]


@pytest.fixture(scope="module")
def desktop():
    from deskagent.computer.windows import create_desktop

    backend = create_desktop()
    assert backend is not None, "desktop control could not start: see the log"
    return backend


@pytest.fixture
def tctx(desktop, tmp_path):
    from deskagent.core.desktop_lock import DesktopControlLock
    from deskagent.security.file_access import default_policy
    from deskagent.tools.base import ToolContext

    home = Path.home()
    ws = tmp_path / "ws"
    return ToolContext(policy=default_policy(home, ws, tmp_path / "data"), workspace=ws, home=home,
                       desktop=desktop, desktop_lock=DesktopControlLock(), owner="task:test",
                       artifacts=tmp_path / "shots")


def run(name, args, tctx):
    from deskagent.tools.builtin import default_registry
    from deskagent.tools.desktop import register_desktop_tools

    tool = register_desktop_tools(default_registry()).get(name)
    parsed = tool.parse_args(args)
    result = tool.run(parsed, tctx)
    return result, tool.verify(parsed, result, tctx)


def _processes(name: str) -> set[int]:
    import psutil

    return {p.pid for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower() == name}


def test_windows_screen_and_monitors(desktop):
    shot = desktop.screenshot()
    assert shot.width > 100 and shot.height > 100
    assert len(desktop.monitors()) >= 1
    assert any(w.title for w in desktop.list_windows())


def test_mouse_moves_to_target(desktop):
    from deskagent.computer.backend import MonitorInfo

    monitor: MonitorInfo = desktop.monitors()[0]
    left, top, right, bottom = monitor.rect
    x, y = left + (right - left) // 2, top + (bottom - top) // 2
    import random

    from deskagent.core.cancellation import CancellationToken
    from deskagent.humanspeed.motion import HumanInput
    from deskagent.humanspeed.params import SpeedParams

    start = desktop.cursor()
    human = HumanInput(desktop, SpeedParams(46, 50, 60), CancellationToken(), rng=random.Random())
    began = time.monotonic()
    human.move(x, y)  # curved, eased, human-paced
    assert desktop.cursor() == (x, y)
    assert time.monotonic() - began > 0.1  # it took a natural amount of time, not a teleport
    human.move(*start)


def test_emergency_hotkey_registers():
    from deskagent.computer.hotkey import EmergencyHotkey

    hotkey = EmergencyHotkey(lambda: None)
    try:
        assert hotkey.start(), hotkey.error
    finally:
        hotkey.stop()


def test_notepad_open_type_read_and_window_states(desktop, tctx):
    if _processes("notepad.exe"):
        pytest.skip("Close Notepad first: this test opens its own Notepad window.")
    before = _processes("notepad.exe")
    marker = f"DeskAgent test {uuid.uuid4().hex[:6]}"
    try:
        result, ok = run("desktop.open_app", {"app": "notepad"}, tctx)
        assert ok, result.observation
        # Work in a fresh, empty document/tab so nothing of yours is touched.
        # press_keys brings Notepad to the front first, so Ctrl+N cannot land in another app.
        result, ok = run("desktop.press_keys", {"window_title": "Notepad", "keys": "ctrl+n"}, tctx)
        assert ok, result.observation
        time.sleep(1.0)

        result, ok = run("desktop.type_text", {"window_title": "Notepad", "text": marker}, tctx)
        assert ok, result.observation

        # Key-by-key typing at human pace (real key codes), not just pasting.
        result, ok = run("desktop.type_text", {"window_title": "Notepad", "text": " typed by hand 42",
                                               "method": "type"}, tctx)
        assert ok, result.observation

        result, ok = run("desktop.read_screen", {"window_title": "Notepad"}, tctx)
        assert ok and "deskagent" in result.data["text"].lower(), result.observation  # OCR may change letter case

        result, ok = run("desktop.list_controls", {"window_title": "Notepad"}, tctx)
        assert ok and result.data["names"], result.observation

        for state in ("maximized", "normal"):
            result, ok = run("desktop.window_state", {"window_title": "Notepad", "state": state}, tctx)
            assert ok, f"{state}: {result.observation}"

        result, ok = run("desktop.screenshot", {"window_title": "Notepad"}, tctx)
        assert ok and Path(result.data["path"]).exists()
    finally:
        # Empty our own test document, then close only the Notepad we started.
        try:
            window = next(w for w in desktop.list_windows() if "notepad" in w.title.lower())
            desktop.focus(window.handle)
            desktop.press(["ctrl", "a"])
            desktop.press(["backspace"])
        except StopIteration:
            pass
        import psutil

        for pid in _processes("notepad.exe") - before:
            try:
                psutil.Process(pid).kill()
            except psutil.Error:
                pass


def test_protected_window_is_refused(desktop, tctx):
    from deskagent.core.errors import PermissionDenied
    from deskagent.tools.desktop import find_window

    terminals = [w for w in desktop.list_windows()
                 if w.process in ("powershell.exe", "windowsterminal.exe", "cmd.exe")]
    if not terminals:
        pytest.skip("No terminal window open to test against.")
    with pytest.raises(PermissionDenied):
        find_window(tctx, terminals[0].title)


def test_explorer_opens_folder_and_lists_controls(desktop, tctx):
    folder = Path.home() / "Documents" / f"DeskAgent-test-{uuid.uuid4().hex[:6]}"
    folder.mkdir(parents=True)
    (folder / "hello-from-deskagent.txt").write_text("hi", encoding="utf-8")
    handle = None
    try:
        result, ok = run("desktop.open_app", {"app": str(folder)}, tctx)
        assert ok, result.observation
        handle = result.data["handle"]
        time.sleep(1.5)
        result, ok = run("desktop.list_controls", {"window_title": folder.name, "limit": 300}, tctx)
        assert ok and any("hello-from-deskagent" in n for n in result.data["names"]), result.observation
    finally:
        if handle:
            desktop.close(handle)
            time.sleep(1.0)
        shutil.rmtree(folder, ignore_errors=True)
