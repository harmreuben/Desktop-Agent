import json
import threading

import pytest
from PIL import Image, ImageDraw, ImageFont

from deskagent.computer import protection
from deskagent.computer.screen import changed_fraction, has_changed
from deskagent.core.desktop_lock import DesktopControlLock
from deskagent.core.errors import EmergencyStopActive, EnvironmentProblem, LockTimeout, PermissionDenied
from deskagent.core.task_state import TaskStatus
from deskagent.orchestration.engine import AgentEngine
from deskagent.security.file_access import default_policy
from deskagent.tools import desktop as desktop_tools
from deskagent.tools.base import ToolContext
from deskagent.tools.builtin import default_registry
from tests.fakes import FakeDesktop
from tests.integration.test_tools_and_planner import ScriptedLLM


@pytest.fixture
def fake():
    d = FakeDesktop()
    d.add_window("Windows PowerShell", "powershell.exe")
    d.add_window("Untitled - Notepad", "notepad.exe",
                 controls=[("File", "MenuItem"), ("Save", "Button"), ("Don't Save", "Button"), ("Text editor", "Document")])
    return d


@pytest.fixture
def tctx(fake, tmp_path):
    home = tmp_path / "home"
    (home / "Documents" / "Reports").mkdir(parents=True)
    ws = tmp_path / "ws"
    return ToolContext(policy=default_policy(home, ws, tmp_path / "data"), workspace=ws, home=home,
                       desktop=fake, desktop_lock=DesktopControlLock(), owner="task:1",
                       artifacts=tmp_path / "shots")


def registry():
    return desktop_tools.register_desktop_tools(default_registry())


def run(name, args, tctx):
    tool = registry().get(name)
    parsed = tool.parse_args(args)
    result = tool.run(parsed, tctx)
    return result, tool.verify(parsed, result, tctx)

# ───────────── safety rules ─────────────


@pytest.mark.parametrize("process", ["cmd.exe", "PowerShell.exe", "WindowsTerminal.exe", "regedit.exe",
                                     "Taskmgr.exe", "SystemSettings.exe", "KeePass.exe", "pythonw.exe"])
def test_protected_processes(process):
    with pytest.raises(PermissionDenied):
        protection.check_window(process, "anything")


def test_protected_titles_and_normal_apps():
    with pytest.raises(PermissionDenied):
        protection.check_window("explorer.exe", "Run")
    protection.check_window("notepad.exe", "deskagent notes.txt - Notepad")  # a file named deskagent is fine


@pytest.mark.parametrize("name", ["Delete", "Don't Save", "Don’t save", "Send", "Pay now", "Place order",
                                  "Empty Recycle Bin", "Submit", "Uninstall"])
def test_dangerous_buttons(name):
    with pytest.raises(PermissionDenied):
        protection.check_control_name(name)


@pytest.mark.parametrize("name", ["Save", "File", "Open", "Bold", "Sum", "Sender column", "Insert"])
def test_safe_buttons(name):
    protection.check_control_name(name)


def test_keys():
    assert protection.normalise_keys("Ctrl + S") == ["ctrl", "s"]
    assert protection.normalise_keys("Control+Shift+Escape".replace("Escape", "n")) == ["ctrl", "shift", "n"]
    for bad in ("alt+f4", "Delete", "shift+delete", "win+r", "ctrl+shift+esc"):
        with pytest.raises(PermissionDenied):
            protection.normalise_keys(bad)
    with pytest.raises(ValueError):
        protection.normalise_keys("+")

# ───────────── screen helpers and OCR ─────────────


def test_change_detection():
    a = Image.new("RGB", (400, 300), "white")
    b = a.copy()
    assert changed_fraction(a, b) == 0 and not has_changed(a, b)
    ImageDraw.Draw(b).rectangle((50, 50, 150, 120), fill="black")
    assert has_changed(a, b)


def test_ocr_reads_rendered_text():
    from deskagent.computer.ocr import read_text

    img = Image.new("RGB", (700, 160), "white")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arial.ttf", 32)
    except OSError:
        try:
            font = ImageFont.truetype("DejaVuSans.ttf", 32)
        except OSError:
            font = ImageFont.load_default(size=32)
    draw.text((20, 20), "Untitled - Notepad", fill="black", font=font)
    draw.text((20, 90), "Total sales: 42", fill="black", font=font)
    text = read_text(img)
    assert "Notepad" in text and "42" in text
    assert text.index("Notepad") < text.index("42")  # reading order kept

# ───────────── tools ─────────────


def test_list_windows(tctx):
    result, ok = run("desktop.list_windows", {}, tctx)
    assert ok and "Untitled - Notepad" in result.observation and "(active)" in result.observation


def test_open_app_and_folder(tctx, fake, monkeypatch):
    monkeypatch.setattr(desktop_tools, "APP_WAIT", 2.0)
    fake.launchable["calc.exe"] = ("Calculator", "applicationframehost.exe")
    result, ok = run("desktop.open_app", {"app": "Calc"}, tctx)
    assert ok and result.data["new"] and "Calculator" in result.observation
    result, ok = run("desktop.open_app", {"app": "Documents/Reports"}, tctx)
    assert ok and result.data["title"] == "Reports"
    with pytest.raises(PermissionDenied, match="does not open"):  # 3.0: any app by name, but never a terminal
        run("desktop.open_app", {"app": "cmd"}, tctx)
    with pytest.raises(PermissionDenied):
        run("desktop.open_app", {"app": "Windows PowerShell"}, tctx)
    assert tctx.desktop_lock.owner is None  # lock released after each action


def test_open_app_outside_home_refused(tctx, tmp_path):
    with pytest.raises(PermissionDenied):
        run("desktop.open_app", {"app": str(tmp_path / "elsewhere")}, tctx)


def test_focus_and_missing_window(tctx, fake):
    fake.active = None
    result, ok = run("desktop.focus_window", {"window_title": "notepad"}, tctx)
    assert ok and fake.active_window().title == "Untitled - Notepad"
    with pytest.raises(EnvironmentProblem, match="Open windows: .*Notepad"):
        run("desktop.focus_window", {"window_title": "Excel"}, tctx)


def test_focus_refused_by_windows_is_reported(tctx, fake):
    fake.active = None
    fake.refuse_focus = True
    with pytest.raises(EnvironmentProblem, match="Could not bring"):
        run("desktop.focus_window", {"window_title": "Notepad"}, tctx)


def test_protected_window_refused_before_any_input(tctx, fake):
    with pytest.raises(PermissionDenied):
        run("desktop.type_text", {"window_title": "PowerShell", "text": "rm -r *"}, tctx)
    assert not any(entry[0] in ("type", "paste") for entry in fake.log)


def test_type_text_verified_by_reading_back(tctx, fake):
    result, ok = run("desktop.type_text", {"window_title": "Notepad", "text": "Hello (team) 50% {done}"}, tctx)
    assert ok and "read back" in result.observation
    assert fake.windows[fake.active]["text"] == "Hello (team) 50% {done}"
    result, ok = run("desktop.type_text", {"window_title": "Notepad", "text": "New", "replace_all": True}, tctx)
    assert ok and fake.windows[fake.active]["text"] == "New"


def test_type_text_that_does_not_land_is_not_verified(tctx, fake):
    fake.swallow_typing = True
    result, ok = run("desktop.type_text", {"window_title": "Notepad", "text": "lost"}, tctx)
    assert not result.ok and not ok and "NOT FOUND" in result.observation


def test_type_text_falls_back_to_screen_change(tctx, fake):
    fake.can_read_text = False
    result, ok = run("desktop.type_text", {"window_title": "Notepad", "text": "x"}, tctx)
    assert ok and "screen changed" in result.observation


def test_click_control(tctx, fake):
    result, ok = run("desktop.click_control", {"window_title": "Notepad", "control_name": "File"}, tctx)
    assert ok and ("invoke", "File") in fake.log and "Screen changed: yes" in result.observation
    with pytest.raises(PermissionDenied):
        run("desktop.click_control", {"window_title": "Notepad", "control_name": "Don't Save"}, tctx)
    assert ("invoke", "Don't Save") not in fake.log
    with pytest.raises(EnvironmentProblem, match="No control"):
        run("desktop.click_control", {"window_title": "Notepad", "control_name": "Nope"}, tctx)


def test_partial_name_resolving_to_dangerous_control_is_caught(tctx, fake):
    fake.windows[fake.active]["controls"] = [__import__("deskagent.computer.backend", fromlist=["ControlInfo"]).ControlInfo("Delete all", "Button")]
    with pytest.raises(PermissionDenied):
        run("desktop.click_control", {"window_title": "Notepad", "control_name": "all"}, tctx)
    assert ("invoke", "Delete all") not in fake.log  # checked BEFORE clicking, not after


def test_press_keys(tctx, fake):
    result, ok = run("desktop.press_keys", {"window_title": "Notepad", "keys": "Ctrl+S"}, tctx)
    assert ok and ("press", ("ctrl", "s")) in fake.log
    with pytest.raises(PermissionDenied):
        run("desktop.press_keys", {"window_title": "Notepad", "keys": "alt+f4"}, tctx)


def test_click_at_needs_visible_change_and_safe_target(tctx, fake):
    from deskagent.computer.backend import ControlInfo

    result, ok = run("desktop.click_at", {"x": 100, "y": 200}, tctx)
    assert ok
    fake.click_changes_screen = False
    result, ok = run("desktop.click_at", {"x": 100, "y": 200}, tctx)
    assert result.ok and not ok  # nothing happened → not verified
    fake.control_at_point = ControlInfo("Send", "Button")
    with pytest.raises(PermissionDenied):
        run("desktop.click_at", {"x": 1, "y": 1}, tctx)
    fake.control_at_point = None
    fake.active = next(h for h, w in fake.windows.items() if w["process"] == "powershell.exe")
    with pytest.raises(PermissionDenied):
        run("desktop.click_at", {"x": 1, "y": 1}, tctx)


def test_window_state_scroll_screenshot_controls(tctx, fake):
    _, ok = run("desktop.window_state", {"window_title": "Notepad", "state": "maximized"}, tctx)
    assert ok
    _, ok = run("desktop.scroll", {"window_title": "Notepad", "amount": -5}, tctx)
    assert ok
    result, ok = run("desktop.screenshot", {"window_title": "Notepad"}, tctx)
    assert ok and result.data["path"].endswith(".png")
    result, ok = run("desktop.list_controls", {"window_title": "Notepad"}, tctx)
    assert ok and "Button “Save”" in result.observation


def test_read_screen_blank(tctx):
    result, ok = run("desktop.read_screen", {}, tctx)
    assert ok and "No readable text" in result.observation


def test_lock_held_by_someone_else_times_out(tctx, monkeypatch):
    monkeypatch.setattr(desktop_tools, "LOCK_TIMEOUT", 0.2)
    tctx.desktop_lock.acquire("task:99")
    with pytest.raises(LockTimeout):
        run("desktop.type_text", {"window_title": "Notepad", "text": "x"}, tctx)


def test_emergency_stop_blocks_input(tctx, fake):
    tctx.desktop_lock.emergency_stop()
    with pytest.raises(EmergencyStopActive):
        run("desktop.type_text", {"window_title": "Notepad", "text": "x"}, tctx)
    assert not any(entry[0] in ("type", "paste") for entry in fake.log)


def test_no_desktop_explains(tctx):
    tctx.desktop = None
    with pytest.raises(EnvironmentProblem, match="needs Windows"):
        run("desktop.list_windows", {}, tctx)

# ───────────── engine ─────────────


def _engine(ctx, fake, llm, tmp_path):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    return AgentEngine(ctx, lambda: llm, home=home, desktop=fake,
                       policy=default_policy(home, ctx.settings.resolved_workspace_dir,
                                             ctx.settings.resolved_data_dir))


def plan(*steps):
    return json.dumps({"goal": "g", "steps": [{"description": d, "tool": t, "arguments": a}
                                               for d, t, a in steps]})


def test_engine_registers_desktop_tools_and_runs_them(ctx, fake, tmp_path):
    llm = ScriptedLLM(plan(("Type", "desktop.type_text", {"window_title": "Notepad", "text": "Hi"}),
                           ("Read", "desktop.list_windows", {})), "Typed Hi into Notepad.")
    engine = _engine(ctx, fake, llm, tmp_path)
    assert "desktop.click_control" in engine.registry.names()
    assert "desktop.list_controls" in llm.calls[0][0].content if llm.calls else True
    task = ctx.tasks.create_task("type hi in notepad", "desktop")
    done = engine.run_task(task.id)
    assert done.status == TaskStatus.COMPLETED
    assert "click_control" in llm.calls[0][0].content  # planner was told about desktop tools
    assert ctx.desktop_lock.owner is None


def test_engine_without_desktop_has_no_desktop_tools(ctx, tmp_path):
    engine = AgentEngine(ctx, lambda: ScriptedLLM(), home=tmp_path)
    assert not any(n.startswith("desktop.") for n in engine.registry.names())


def test_emergency_stop_cancels_running_task_and_releases_control(ctx, fake, tmp_path):
    from deskagent.tools.base import Tool, ToolResult

    started = threading.Event()

    class Hold(Tool):
        name = "test.hold"
        description = "holds the desktop"

        def run(self, args, c):
            with c.desktop_lock.hold(c.owner):
                started.set()
                c.token.sleep(10)
            return ToolResult(True, "done")

    reg = desktop_tools.register_desktop_tools(default_registry())
    reg.register(Hold())
    engine = AgentEngine(ctx, lambda: ScriptedLLM(plan(("Hold", "test.hold", {}))), registry=reg,
                         home=tmp_path, desktop=fake)
    task = ctx.tasks.create_task("hold", "desktop")
    worker = threading.Thread(target=engine.run_task, args=(task.id,))
    worker.start()
    assert started.wait(5)
    assert ctx.desktop_lock.owner == f"task:{task.id}"
    assert engine.emergency_stop() == [task.id]
    worker.join(3)
    assert not worker.is_alive()
    assert ctx.tasks.get(task.id).status == TaskStatus.CANCELLED
    assert ctx.desktop_lock.owner is None and engine.emergency_stopped
    assert ctx.audit.recent(action="agent.emergency_stop")
    engine.resume_control()
    assert not engine.emergency_stopped


# ───────────── typed-text confirmation (Windows 11 Notepad cases) ─────────────

def test_focused_element_empty_but_editor_has_text(tctx, fake):
    """Notepad: the focused element can report nothing while the editor holds the text."""
    fake.focused_text_override = ""
    fake.window_text_readable = True
    result, ok = run("desktop.type_text", {"window_title": "Notepad", "text": "DeskAgent test abc123"}, tctx)
    assert ok and "read back" in result.observation


def test_text_confirmed_by_reading_the_screen(tctx, fake):
    fake.can_read_text = False
    fake.render_text = True
    result, ok = run("desktop.type_text", {"window_title": "Notepad", "text": "DeskAgent test 4f2a9c"}, tctx)
    assert ok and "seen on screen" in result.observation


def test_not_found_reports_what_the_field_shows(tctx, fake, monkeypatch):
    fake.focused_text_override = "something else entirely"
    fake.swallow_typing = True
    result, ok = run("desktop.type_text", {"window_title": "Notepad", "text": "expected words"}, tctx)
    assert not ok and "The field shows: “something else entirely”" in result.observation


def test_longer_text_is_pasted_short_text_typed(tctx, fake):
    long_text = "This sentence is longer than twenty-four characters."
    result, ok = run("desktop.type_text", {"window_title": "Notepad", "text": long_text}, tctx)
    assert ok and ("paste", long_text) in fake.log and "pasted" in result.observation
    result, ok = run("desktop.type_text", {"window_title": "Notepad", "text": "ok"}, tctx)
    assert ok and ("type", "o") in fake.log and ("type", "k") in fake.log and "typed" in result.observation
    result, ok = run("desktop.type_text", {"window_title": "Notepad", "text": long_text, "method": "type"}, tctx)
    assert ok and sum(1 for e in fake.log if e[0] == "type") >= len(long_text)  # one key at a time
