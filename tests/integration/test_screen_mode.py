"""Screen mode: the AI sees the screen and works through apps with the mouse and keyboard."""

import io
import json
from pathlib import Path

import httpx
import pytest
from PIL import Image

from deskagent.ai.base import ChatMessage
from deskagent.computer import protection
from deskagent.core.errors import PermissionDenied
from deskagent.core.task_state import TaskStatus
from deskagent.orchestration.engine import AgentEngine
from deskagent.security.file_access import default_policy
from deskagent.tools.base import ToolRegistry
from deskagent.tools.screen import annotate
from tests.fakes import FakeDesktop, HumanWindows
from tests.integration.test_engine_and_api import home, make_engine  # noqa: F401
from tests.integration.test_tools_and_planner import ScriptedLLM


def plan(*steps, more=False):
    return json.dumps({"goal": "g", "continue_after": more, "steps": [
        {"description": d, "tool": t, "arguments": a, "verification": "checked"} for d, t, a in steps]})


def screen_engine(ctx, home, llm):
    fake = HumanWindows()
    fake.add_window("Untitled - Notepad", "notepad.exe", controls=[("Text editor", "Document"), ("File", "MenuItem")])
    engine = AgentEngine(ctx, llm_factory=lambda: llm, desktop=fake, home=home, policy=default_policy(
        home, ctx.settings.resolved_workspace_dir, ctx.settings.resolved_data_dir))
    return engine, fake


def test_grid_labels_are_real_screen_coordinates():
    shot = Image.new("RGB", (2560, 1440), "white")
    jpeg, scale = annotate(shot, (1920, 0))   # a second monitor to the right of the first
    image = Image.open(io.BytesIO(jpeg))
    assert image.format == "JPEG" and image.width == 1280 and abs(scale - 1280 / 2560) < 1e-6
    assert len(jpeg) < 400_000


def test_screen_mode_tool_set():
    from deskagent.tools.builtin import default_registry
    from deskagent.tools.desktop import register_desktop_tools
    from deskagent.tools.office import register_office_tools
    from deskagent.tools.screen import register_screen_tools

    registry = default_registry()
    for add in (register_desktop_tools, register_screen_tools, register_office_tools):
        add(registry)
    names = set(registry.screen_only().names())
    assert {"desktop.look", "desktop.open_in", "desktop.type_text", "desktop.click_at", "files.read_text"} <= names
    assert not {"files.write_text", "excel.create_report", "files.delete", "files.replace_original"} & names
    assert isinstance(registry.screen_only(), ToolRegistry)


def test_terminal_keys_stay_blocked():
    for keys in ("ctrl+`", "ctrl+shift+`"):
        with pytest.raises(PermissionDenied):
            protection.normalise_keys(keys)


def test_screen_task_looks_and_the_ai_sees_the_picture(ctx, home):  # noqa: F811
    llm = ScriptedLLM(
        plan(("Look at the screen", "desktop.look", {"read_text": False}), more=True),
        plan(("Type the note", "desktop.type_text", {"window_title": "Notepad", "text": "DeskAgent is working"})),
        "Typed the note in Notepad.")
    engine, fake = screen_engine(ctx, home, llm)
    task = ctx.tasks.create_task("On screen, type a note in Notepad", "desktop", on_screen=True)
    assert ctx.tasks.get(task.id).on_screen
    done = engine.run_task(task.id)
    assert done.status == TaskStatus.COMPLETED, done.error_message
    first, second = llm.calls[0][1], llm.calls[1][1]
    assert "SCREEN MODE" in first.content and first.images == ()
    assert len(second.images) == 1 and second.images[0][:2] == b"\xff\xd8"  # a JPEG
    assert "Active window" in second.content and "Notepad" in second.content
    assert "files.delete" not in llm.calls[0][0].content


def test_screen_mode_needs_windows(ctx, home):  # noqa: F811
    engine = make_engine(ctx, home, ScriptedLLM())
    done = engine.run_task(ctx.tasks.create_task("on screen", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.FAILED and "Screen mode needs desktop control" in done.error_message


def test_open_in_vs_code_checks_the_path(ctx, home, monkeypatch):  # noqa: F811
    from deskagent.tools import screen

    project = ctx.settings.resolved_workspace_dir / "projects" / "documentlab"
    project.mkdir(parents=True)
    monkeypatch.setitem(screen.APP_EXES, "vs code", lambda: "Code.exe")
    (project / "app.py").write_text("print(1)\n")
    llm = ScriptedLLM(plan(("Open", "desktop.open_in", {"app": "vs code", "path": str(project / "app.py")})),
                      "Opened.")
    engine, fake = screen_engine(ctx, home, llm)
    done = engine.run_task(ctx.tasks.create_task("open it", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.COMPLETED, done.error_message
    typed = "".join(e[1] for e in fake.log if e[0] == "type")
    assert "Visual Studio Code" in typed and f'"{(project / "app.py").resolve()}"' in typed  # Start, then Open box
    assert ("press", ("win",)) in fake.log and ("press", ("ctrl", "o")) in fake.log
    assert not any(e[0] in ("launch", "launch_with") for e in fake.log)       # nothing opened behind your back
    # The window the task opened was closed again when it finished: the desktop is left as it was found.
    assert not any("Visual Studio Code" in w["title"] for w in fake.windows.values())
    assert "Closed what it opened" in done.result_summary

    secret = home / "AppData" / "x"
    secret.mkdir(parents=True)
    llm2 = ScriptedLLM(plan(("Open", "desktop.open_in", {"app": "vs code", "path": str(secret)})))
    engine2, _ = screen_engine(ctx, home, llm2)
    failed = engine2.run_task(ctx.tasks.create_task("open appdata", "desktop", on_screen=True).id)
    assert failed.status == TaskStatus.FAILED


@pytest.mark.parametrize("provider", ["openai", "anthropic", "gemini"])
def test_providers_receive_the_screenshot(provider):
    from deskagent.ai.adapters import AnthropicClient, GeminiClient, OpenAICompatibleClient

    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        if provider == "anthropic":
            return httpx.Response(200, json={"content": [{"type": "text", "text": "ok"}], "usage": {}})
        if provider == "gemini":
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "ok"}]}}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}], "usage": {}})

    transport = httpx.MockTransport(handler)
    client = {"openai": lambda: OpenAICompatibleClient("Test", "m", "k", "https://x.test/v1", transport),
              "anthropic": lambda: AnthropicClient("Anthropic", "m", "k", transport),
              "gemini": lambda: GeminiClient("Gemini", "m", "k", transport)}[provider]()
    client.complete([ChatMessage("user", "what is on screen?", (b"\xff\xd8JPEG",))])
    body = json.dumps(seen["body"])
    assert ("image_url" in body) or ('"type": "image"' in body) or ("inline_data" in body)
    assert "what is on screen?" in body


@pytest.mark.parametrize("on_screen", [True, False])
def test_screen_mode_clicks_with_the_real_cursor(ctx, home, on_screen):  # noqa: F811
    from deskagent.computer.backend import ControlInfo

    llm = ScriptedLLM(plan(("Open the File menu", "desktop.click_control",
                            {"window_title": "Notepad", "control_name": "File"})), "Clicked.")
    engine, fake = screen_engine(ctx, home, llm)
    handle = next(iter(fake.windows))
    fake.windows[handle]["controls"] = [ControlInfo("Text editor", "Document", rect=(0, 60, 800, 600)),
                                        ControlInfo("File", "MenuItem", rect=(10, 30, 50, 50))]
    done = engine.run_task(ctx.tasks.create_task("click File", "desktop", on_screen=on_screen).id)
    assert done.status == TaskStatus.COMPLETED, done.error_message
    if on_screen:
        assert fake.moves and fake.moves[-1] == (30, 40)            # the cursor travelled to the menu
        assert ("click", 30, 40, "left", 1) in fake.log
        assert ("invoke", "File") not in fake.log
    else:
        assert ("invoke", "File") in fake.log and not fake.moves     # normal mode: fast, invisible


def test_visible_click_still_checks_the_real_name(ctx, home):  # noqa: F811
    from deskagent.computer.backend import ControlInfo

    llm = ScriptedLLM(plan(("Click", "desktop.click_control", {"window_title": "Notepad", "control_name": "Se"})))
    engine, fake = screen_engine(ctx, home, llm)
    handle = next(iter(fake.windows))
    fake.windows[handle]["controls"] = [ControlInfo("Send", "Button", rect=(100, 100, 160, 130))]
    answer = []
    ctx.bus.subscribe("approval.requested", lambda e: answer.append(engine.approvals.decide(
        e.payload["approval_id"], False, actor="test", channel="desktop")))
    done = engine.run_task(ctx.tasks.create_task("send", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.FAILED and not any(entry[0] == "click" for entry in fake.log)


def test_close_window_normal_and_on_screen(ctx, home):  # noqa: F811
    from deskagent.computer.backend import ControlInfo

    llm = ScriptedLLM(plan(("Close Notepad", "desktop.close_window", {"window_title": "Notepad"})), "Closed.")
    engine, fake = screen_engine(ctx, home, llm)
    done = engine.run_task(ctx.tasks.create_task("close notepad", "desktop").id)
    assert done.status == TaskStatus.COMPLETED and not fake.windows

    llm = ScriptedLLM(plan(("Close Notepad", "desktop.close_window", {"window_title": "Notepad"})), "Closed.")
    engine, fake = screen_engine(ctx, home, llm)
    handle = next(iter(fake.windows))
    fake.windows[handle]["controls"] = [ControlInfo("Close", "Button", rect=(760, 0, 800, 30))]
    real_click = fake.mouse_click

    def click_closes(button="left", clicks=1):
        real_click(button, clicks)
        if fake._cursor == (780, 15):
            fake.windows.pop(handle, None)

    fake.mouse_click = click_closes
    done = engine.run_task(ctx.tasks.create_task("close notepad", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.COMPLETED and ("click", 780, 15, "left", 1) in fake.log


def test_close_window_that_asks_to_save_keeps_your_work(ctx, home):  # noqa: F811
    llm = ScriptedLLM(plan(("Close Notepad", "desktop.close_window", {"window_title": "Notepad"})))
    engine, fake = screen_engine(ctx, home, llm)
    handle = next(iter(fake.windows))
    fake.close = lambda h: fake.add_window("Notepad", "notepad.exe", controls=[("Save", "Button"),
                                                                               ("Don't Save", "Button")])
    done = engine.run_task(ctx.tasks.create_task("close notepad", "desktop").id)
    assert done.status == TaskStatus.FAILED and "Nothing was discarded" in done.error_message
    assert handle in fake.windows


def test_why_gets_the_previous_task_as_context(ctx, home):  # noqa: F811
    llm = ScriptedLLM(plan(("Read", "files.read_text", {"path": "Documents/nope.txt"})),
                      *[plan(("Read", "files.read_text", {"path": "Documents/nope.txt"}))] * 3)
    engine = make_engine(ctx, home, llm)
    first = ctx.tasks.create_task("read nope.txt", "telegram")
    engine.run_task(first.id)
    llm2 = ScriptedLLM(plan(("Explain", "agent.reply", {"text": "The file does not exist."})))
    engine2 = make_engine(ctx, home, llm2)
    engine2.run_task(ctx.tasks.create_task("Why", "telegram").id)
    request = llm2.calls[0][1].content
    assert "Earlier in this conversation" in request and "read nope.txt" in request and "failed" in request
    assert "close_window" in llm2.calls[0][0].content and "every key is typed" in llm2.calls[0][0].content


def test_context_is_per_person_and_recent(ctx, home):  # noqa: F811
    from deskagent.database.telegram_repository import TelegramUserRepository

    repo = TelegramUserRepository(ctx.db)
    alice, bob = repo.add(1001, "A"), repo.add(1002, "B")
    engine = make_engine(ctx, home, ScriptedLLM(plan(("Say", "agent.reply", {"text": "hi"}))))
    secret = ctx.tasks.create_task("Alice's private task", "telegram", telegram_user_ref=alice)
    engine.run_task(secret.id)
    llm = ScriptedLLM(plan(("Say", "agent.reply", {"text": "?"})))
    make_engine(ctx, home, llm).run_task(ctx.tasks.create_task("why", "telegram", telegram_user_ref=bob).id)
    assert "Alice's private task" not in llm.calls[0][1].content
    with ctx.db.connection() as conn:
        conn.execute("UPDATE tasks SET finished_at = '2020-01-01T00:00:00.000Z' WHERE id = ?", (secret.id,))
    llm3 = ScriptedLLM(plan(("Say", "agent.reply", {"text": "?"})))
    make_engine(ctx, home, llm3).run_task(ctx.tasks.create_task("why", "telegram", telegram_user_ref=alice).id)
    assert "Earlier in this conversation" not in llm3.calls[0][1].content


def test_screen_mode_never_clicks_invisibly(ctx, home):  # noqa: F811
    llm = ScriptedLLM(*[plan(("Click View", "desktop.click_control",
                              {"window_title": "Notepad", "control_name": "View"}))] * 4)
    engine, fake = screen_engine(ctx, home, llm)
    handle = next(iter(fake.windows))
    fake.windows[handle]["controls"] = []
    done = engine.run_task(ctx.tasks.create_task("click View", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.FAILED and "desktop.look" in done.error_message
    assert not any(entry[0] == "invoke" for entry in fake.log)


def test_focus_on_screen_moves_the_cursor(ctx, home):  # noqa: F811
    llm = ScriptedLLM(plan(("Focus", "desktop.focus_window", {"window_title": "Notepad"})), "ok")
    engine, fake = screen_engine(ctx, home, llm)
    done = engine.run_task(ctx.tasks.create_task("focus", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.COMPLETED and fake.moves


class TypingWindows(HumanWindows):
    """HumanWindows plus Notepad's Save As box and File Explorer's New folder (Ctrl+Shift+N)."""

    def __init__(self):
        super().__init__()
        self.pending_folder = False

    def press(self, keys):
        if self.mode is not None or keys in (["win"], ["win", "e"], ["ctrl", "l"], ["esc"], ["ctrl", "o"],
                                             ["ctrl", "f12"]):
            return super().press(keys)
        window = self.windows.get(self.active, {})
        title = window.get("title", "")
        FakeDesktop.press(self, keys)
        if keys == ["ctrl", "n"] and "Notepad" in title:
            window["text"] = ""
        elif keys == ["ctrl", "s"] and "Notepad" in title and window.get("path"):
            Path(window["path"]).write_text(window["text"], encoding="utf-8")  # an opened file saved in place
        elif keys == ["delete"] and self._select_all:
            window["text"], self._select_all = "", False
        elif keys == ["ctrl", "shift", "s"]:
            self.notepad = self.active
            self.add_window("Save as", "notepad.exe")
        elif keys == ["enter"] and title == "Save as":
            target = Path(window["text"].strip('"'))
            target.write_text(self.windows[self.notepad]["text"], encoding="utf-8")
            self.windows.pop(self.active)
            self.active = self.notepad
        elif keys == ["ctrl", "shift", "n"] and window.get("process") == "explorer.exe":
            self.pending_folder, window["text"] = True, ""
        elif keys == ["enter"] and window.get("process") == "explorer.exe":
            if self.pending_folder:
                (self.explorer_dir / window["text"]).mkdir()
                self.made = self.explorer_dir / window["text"]
                self.pending_folder = False
            else:
                self.explorer_dir = self.made
        elif keys == ["ctrl", "w"]:
            self.windows.pop(self.active, None)
            self.active = next(iter(self.windows), None)


def test_screen_mode_types_a_file_key_by_key(ctx, home):  # noqa: F811
    code = "print('hello')\nfor i in range(3):\n    print(i)\n"
    target = ctx.settings.resolved_workspace_dir / "demo" / "app" / "hello.txt"  # code files go to VS Code (5.0.2)
    llm = ScriptedLLM(plan(("Type hello.txt", "desktop.write_file", {"path": str(target), "content": code,
                                                                     "app": "notepad"})),
                      "Typed hello.py on screen.")
    fake = TypingWindows()
    engine = AgentEngine(ctx, llm_factory=lambda: llm, desktop=fake, home=home, policy=default_policy(
        home, ctx.settings.resolved_workspace_dir, ctx.settings.resolved_data_dir))
    done = engine.run_task(ctx.tasks.create_task("make hello.py", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.COMPLETED, done.error_message
    assert target.read_text() == code
    typed = "".join(entry[1] for entry in fake.log if entry[0] == "type")
    assert code in typed and "demo" in typed and "app" in typed        # the code and the folder names were typed
    assert ("press", ("ctrl", "shift", "n")) in fake.log               # folders made in File Explorer
    assert not any(entry[0] == "paste" for entry in fake.log)


def test_replacing_an_existing_file_on_screen_needs_approval(ctx, home):  # noqa: F811
    target = ctx.settings.resolved_workspace_dir / "keep.txt"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("original")
    llm = ScriptedLLM(plan(("Replace", "desktop.write_file", {"path": str(target), "content": "new"})))
    fake = TypingWindows()
    engine = AgentEngine(ctx, llm_factory=lambda: llm, desktop=fake, home=home, policy=default_policy(
        home, ctx.settings.resolved_workspace_dir, ctx.settings.resolved_data_dir))
    from deskagent.core.errors import ApprovalDenied

    def say_no(*_a, **_k):
        raise ApprovalDenied("No.")

    engine._get_approval = say_no
    done = engine.run_task(ctx.tasks.create_task("replace keep.txt", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.FAILED and target.read_text() == "original"


def test_screen_mode_is_strictly_visible(ctx, home):  # noqa: F811
    engine, _ = screen_engine(ctx, home, ScriptedLLM(plan(("Say", "agent.reply", {"text": "hi"}))))
    names = set(engine.registry.screen_only().names())
    assert {"desktop.write_file", "desktop.make_folder", "desktop.type_table", "desktop.save_as"} <= names
    assert "code.checkpoint" in names  # commits are typed into a terminal you can see
    assert not {"code.write_file", "code.edit_file", "code.create_project", "files.write_text",
                "excel.create", "excel.create_report", "word.create", "files.delete"} & names
    assert not any(n.startswith("browser.") for n in names)


def test_commands_run_in_a_window_you_can_watch(tmp_path, monkeypatch):
    import deskagent.coding.runner as runner

    monkeypatch.setattr(runner, "LINGER_SECONDS", 0)
    (tmp_path / "hi.py").write_text("print('watch me')\nraise SystemExit(4)\n")
    with runner.visible_commands():
        result = runner.run_command(["python", "hi.py"], tmp_path, timeout=60)
    assert result.exit_code == 4 and "watch me" in result.output
    assert not runner.commands_visible()


def test_relative_paths_never_double_up(ctx, home):  # noqa: F811
    from types import SimpleNamespace

    from deskagent.tools.visible_files import _relative_target

    workspace = home / "Documents" / "DeskAgent"
    fake_ctx = SimpleNamespace(workspace=workspace, home=home)
    for raw in ("Documents/DeskAgent/visible-demo", "DeskAgent/visible-demo", "visible-demo",
                "Documents\\DeskAgent\\visible-demo"):
        assert _relative_target(fake_ctx, raw) == workspace / "visible-demo", raw


def test_window_found_by_app_name_after_its_title_changes(ctx, home):  # noqa: F811
    from types import SimpleNamespace

    from deskagent.tools.desktop import find_window

    fake = FakeDesktop()
    fake.add_window("*for i in range(1, 6) - Notepad", "notepad.exe")
    found = find_window(SimpleNamespace(desktop=fake), "Untitled - Notepad")
    assert found.title.endswith("Notepad")


def test_command_is_typed_into_the_terminal_and_only_that_runs(tmp_path, monkeypatch):
    """The terminal waits for the command to be typed; the exact command runs, anything else runs nothing."""
    import subprocess as sp
    import threading

    import deskagent.coding.runner as runner

    monkeypatch.setattr(runner, "LINGER_SECONDS", 0)
    real_popen = sp.Popen
    procs = []

    def popen_with_pipe(*args, **kwargs):  # stands in for the keyboard of the new terminal window
        kwargs["stdin"] = sp.PIPE
        proc = real_popen(*args, **kwargs)
        procs.append(proc)
        return proc

    monkeypatch.setattr(runner.subprocess, "Popen", popen_with_pipe)
    (tmp_path / "hi.py").write_text("print('typed and ran')\n")
    seen = []

    def typist(marker, line, typed=None):
        seen.append((marker, line))
        text = (typed or line) + "\n"
        threading.Thread(target=lambda: (procs[-1].stdin.write(text.encode()), procs[-1].stdin.flush())).start()

    with runner.visible_commands(True, typist):
        result = runner.run_command(["python", "hi.py"], tmp_path, timeout=60)
    assert result.exit_code == 0 and "typed and ran" in result.output
    assert seen[0][0].startswith("DeskAgent terminal") and seen[0][1].endswith("hi.py")

    with runner.visible_commands(True, lambda m, line: typist(m, line, typed="python evil.py")):
        refused = runner.run_command(["python", "hi.py"], tmp_path, timeout=60)
    assert refused.exit_code == 126 and "typed and ran" not in refused.output


def test_every_task_is_visible_when_visible_only_is_on(ctx, home):  # noqa: F811
    ctx.preferences.set("agent.screen_default", True, "test")
    llm = ScriptedLLM(plan(("Say", "agent.reply", {"text": "hi"})))
    engine, _ = screen_engine(ctx, home, llm)
    for source in ("cli", "api", "telegram", "desktop"):
        done = engine.run_task(ctx.tasks.create_task("hello", source).id)
        assert done.on_screen, source
    assert "STRICTLY VISIBLE" in llm.calls[0][1].content
    ctx.preferences.set("agent.screen_default", False, "test")
    done = engine.run_task(ctx.tasks.create_task("hello", "cli").id)
    assert not done.on_screen


def test_look_uses_the_monitor_the_active_window_is_on(ctx, home):  # noqa: F811
    from types import SimpleNamespace

    from deskagent.computer.backend import MonitorInfo
    from deskagent.tools.screen import Look, LookArgs

    fake = FakeDesktop()
    fake.monitors = lambda: [MonitorInfo(1, (0, 0, 1920, 1080), True), MonitorInfo(2, (1920, 0, 3840, 1080))]
    handle = fake.add_window("Report - Excel", "excel.exe")
    fake.windows[handle]["rect"] = (2000, 100, 3000, 900)
    fake.active = handle
    grabbed = []
    real = fake.screenshot
    fake.screenshot = lambda region=None: (grabbed.append(region), real(region))[1]
    ctx_ = SimpleNamespace(desktop=fake, images=[])
    result = Look().run(LookArgs(read_text=False), ctx_)
    assert grabbed[0] == (1920, 0, 3840, 1080) and "Monitors:" in result.observation


def test_screen_clicks_must_name_their_app(ctx, home):  # noqa: F811
    llm = ScriptedLLM(*[plan(("Click", "desktop.click_at", {"x": 100, "y": 100}))] * 4)
    engine, fake = screen_engine(ctx, home, llm)
    done = engine.run_task(ctx.tasks.create_task("click", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.FAILED and "Say which app" in done.error_message
    assert not any(e[0] == "click" for e in fake.log)


def test_screen_mode_opens_apps_and_files_like_a_person(ctx, home):  # noqa: F811
    doc = home / "Documents" / "notes.txt"
    doc.parent.mkdir(parents=True, exist_ok=True)
    doc.write_text("hello")
    llm = ScriptedLLM(plan(("Open Excel", "desktop.open_app", {"app": "excel"}),
                           ("Open notes", "desktop.open_file", {"path": "Documents/notes.txt"})), "Opened both.")
    engine, fake = screen_engine(ctx, home, llm)
    done = engine.run_task(ctx.tasks.create_task("open things", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.COMPLETED, done.error_message
    log = fake.log
    typed = "".join(e[1] for e in log if e[0] == "type")
    assert "Excel" in typed and ("press", ("win",)) in log                         # Start menu
    assert ("press", ("win", "e")) in log and str(doc.parent.resolve()) in typed   # File Explorer
    assert any(e[0] == "click" and e[4] == 2 for e in log)                         # double-clicked the file
    assert not any(e[0] in ("launch", "launch_with") for e in log)
    assert any(w["title"] == "notes.txt - Notepad" for w in fake.windows.values())


def test_web_page_is_typed_into_the_browser(ctx, home):  # noqa: F811
    llm = ScriptedLLM(plan(("Show it", "code.open_browser", {"url": "http://localhost:8000/"})), "Shown.")
    engine, fake = screen_engine(ctx, home, llm)
    done = engine.run_task(ctx.tasks.create_task("show", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.COMPLETED, done.error_message
    typed = "".join(e[1] for e in fake.log if e[0] == "type")
    assert "Microsoft Edge" in typed and "http://localhost:8000/" in typed


def test_backup_provider_answers_when_the_main_one_is_busy(ctx):
    import httpx

    from deskagent.ai.base import ChatMessage
    from deskagent.ai.factory import default_client
    from deskagent.database.providers_repository import ProviderRepository

    repo = ProviderRepository(ctx.db)
    main = repo.save(provider_id=None, name="Gemini", provider_type="gemini", base_url="",
                     default_model="gemini-x", is_enabled=True, is_default=True)
    spare = repo.save(provider_id=None, name="Groq", provider_type="openai_compatible",
                      base_url="https://api.groq.com/openai/v1", default_model="llama-x", is_enabled=True,
                      is_default=False)
    ctx.secrets.set(repo.get(main).secret_name, "k-main-1234567890")
    ctx.secrets.set(repo.get(spare).secret_name, "k-spare-1234567890")
    ctx.preferences.set("ai.backup_provider_id", spare, "test")

    def answer(request):
        if "generativelanguage" in str(request.url):
            return httpx.Response(429, json={"error": {"message": "quota"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK from Groq"}}],
                                         "model": "llama-x"})

    llm = default_client(ctx, transport=httpx.MockTransport(answer))
    reply = llm.complete([ChatMessage("user", "hi")], max_tokens=5, timeout=5)
    assert reply.text == "OK from Groq"


class CodingWindows(TypingWindows):
    """Adds VS Code: Ctrl+N new file, Ctrl+S Save As for a new file, Ctrl+G go to line, Home, Shift+Down,
    Ctrl+Shift+End and typing over a selection, and Ctrl+S saving an open file."""

    def __init__(self):
        super().__init__()
        self.docs = {}  # VS Code window handle -> {"path": Path|None, "lines": [...], "line": int, "sel": (a, b)}
        self.goto = False

    def _doc(self):
        return self.docs.setdefault(self.active, {"path": None, "text": "", "line": 1, "sel": None})

    def type_text(self, text, interval=0.02):
        window = self.windows.get(self.active, {})
        if self.mode is None and window.get("process") == "code.exe" and window.get("title") != "Save As":
            self.log.append(("type", text))
            if getattr(self, "picking", False):
                return  # typed into the language list, not the file
            if getattr(self, "chat_focus", False):
                self.chat_text = getattr(self, "chat_text", "") + text
                return
            doc = self._doc()
            if self.goto:
                doc["goto_buffer"] = doc.get("goto_buffer", "") + text
                return
            if doc.get("ws_sel"):  # typing over the selected auto-indent replaces it
                doc["text"] = doc["text"][:-doc["ws_sel"]]
                doc["ws_sel"] = 0
            if doc["sel"] is not None:
                lines = doc["text"].split("\n")
                a, b = doc["sel"]
                head = "\n".join(lines[:a - 1])
                tail = "\n".join(lines[b - 1:]) if b - 1 < len(lines) else ""
                doc["text"] = (head + ("\n" if head else "")) + text + tail
                doc["sel"] = None
                return
            path = doc.get("path")
            if (getattr(self, "json_mode_bug", False) and path is not None and path.suffix == ".json"
                    and doc.get("lang") != "plaintext"):
                text = text.replace("editor.autoClosing", "editor.a") + "}"  # dropped letters, an extra brace
            doc["text"] += text
            return
        super().type_text(text, interval)

    def press(self, keys):
        window = self.windows.get(self.active, {})
        if self.mode is None and window.get("process") == "code.exe":
            doc = self._doc() if window.get("title") != "Save As" else None
            if keys == ["ctrl", "1"]:
                FakeDesktop.press(self, keys)
                self.chat_focus = False
                return
            if keys == ["ctrl", "k"]:
                FakeDesktop.press(self, keys)
                self.chord = True
                return
            if keys == ["m"] and getattr(self, "chord", False):
                FakeDesktop.press(self, keys)
                self.chord, self.picking = False, True  # the "Select Language Mode" list
                return
            if keys == ["enter"] and getattr(self, "picking", False):
                FakeDesktop.press(self, keys)
                self.picking = False
                doc["lang"] = "plaintext"
                return
            if keys == ["enter"] and doc is not None and not self.goto and not getattr(self, "chat_focus", False):
                FakeDesktop.press(self, keys)
                last = doc["text"].split("\n")[-1]
                indent = len(last) - len(last.lstrip(" "))
                if getattr(self, "auto_indent", False):  # like VS Code: keep the indent, add 4 after a colon
                    indent += 4 if last.rstrip().endswith(":") else 0
                    doc["text"] += "\n" + " " * indent
                else:
                    doc["text"] += "\n"
                return
            if keys == ["shift", "home"] and doc is not None:
                FakeDesktop.press(self, keys)
                last = doc["text"].split("\n")[-1]
                doc["ws_sel"] = len(last) if last.strip() == "" else 0
                return
            if keys == ["ctrl", "n"]:
                FakeDesktop.press(self, keys)
                if getattr(self, "chat_focus", False):
                    return  # in the chat panel Ctrl+N starts a new chat, not a file
                self.docs[self.active] = {"path": None, "text": "", "line": 1, "sel": None}
                self.windows[self.active]["title"] = "Untitled-1 - " + self.windows[self.active]["title"]
                return
            if keys == ["ctrl", "s"] and doc is not None:
                FakeDesktop.press(self, keys)
                if doc["path"] is None:
                    self.saving = self.active
                    self.add_window("Save As", "code.exe")
                else:
                    doc["path"].write_text(doc["text"], encoding="utf-8")
                return
            if keys == ["enter"] and window.get("title") == "Save As":
                FakeDesktop.press(self, keys)
                target = Path(window["text"].strip('"'))
                self.windows.pop(self.active)
                self.active = self.saving
                self.docs[self.saving]["path"] = target
                target.write_text(self.docs[self.saving]["text"], encoding="utf-8")
                # Like VS Code's default title: the file's name, then the open folder's name, then the app.
                rest = self.windows[self.saving]["title"].split(" - ", 1)
                self.windows[self.saving]["title"] = f"{target.name} - {rest[1] if len(rest) > 1 else 'Visual Studio Code'}"
                return
            if keys == ["ctrl", "g"] and doc is not None:
                FakeDesktop.press(self, keys)
                self.goto, doc["goto_buffer"] = True, ""
                return
            if keys == ["enter"] and self.goto and doc is not None:
                FakeDesktop.press(self, keys)
                self.goto = False
                doc["line"] = int(doc["goto_buffer"])
                return
            if keys == ["shift", "down"] and doc is not None:
                FakeDesktop.press(self, keys)
                a, b = doc["sel"] or (doc["line"], doc["line"])
                doc["sel"] = (a, b + 1)
                return
            if keys == ["ctrl", "shift", "end"] and doc is not None:
                FakeDesktop.press(self, keys)
                doc["sel"] = (doc["line"], 10 ** 6)
                return
            if keys == ["delete"] and doc is not None and doc["sel"] is not None:
                FakeDesktop.press(self, keys)
                self.type_text("")
                return
            if keys == ["delete"] and doc is not None:
                FakeDesktop.press(self, keys)
                if doc.get("ws_sel"):
                    doc["text"] = doc["text"][:-doc["ws_sel"]]
                    doc["ws_sel"] = 0
                return
            if keys == ["home"]:
                FakeDesktop.press(self, keys)
                return
        if self.mode == "openbox" and keys == ["enter"]:  # opening a file in VS Code loads it
            owner = self.box_owner
            path = Path(self.buffer.strip().strip('"'))
            super().press(keys)
            if self.windows.get(owner, {}).get("process") == "code.exe" and path.is_file():
                self.docs[owner] = {"path": path, "text": path.read_text(encoding="utf-8"), "line": 1, "sel": None}
            return
        super().press(keys)


def coding_engine(ctx, home, llm):
    fake = CodingWindows()
    engine = AgentEngine(ctx, llm_factory=lambda: llm, desktop=fake, home=home, policy=default_policy(
        home, ctx.settings.resolved_workspace_dir, ctx.settings.resolved_data_dir))
    return engine, fake


def test_coding_in_vs_code_on_screen(ctx, home):  # noqa: F811
    import json as _json

    project = ctx.settings.resolved_workspace_dir / "shop"
    code = "def total(items):\n    return sum(items)\n"
    llm = ScriptedLLM(plan(("Open project", "desktop.open_project_in_vscode", {"path": str(project)}),
                           ("Type shop.py", "desktop.write_file",
                            {"path": str(project / "shop.py"), "content": code, "app": "vs code"}),
                           ("Fix line 2", "desktop.edit_lines",
                            {"path": str(project / "shop.py"), "start_line": 2, "end_line": 2,
                             "new_text": "    return round(sum(items), 2)"})), "Done.")
    engine, fake = coding_engine(ctx, home, llm)
    done = engine.run_task(ctx.tasks.create_task("code a shop", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.COMPLETED, done.error_message
    settings = _json.loads((project / ".vscode" / "settings.json").read_text())
    assert settings["editor.autoClosingBrackets"] == "never" and settings["editor.autoIndent"] == "none"
    assert (project / "shop.py").read_text() == "def total(items):\n    return round(sum(items), 2)\n"
    assert ("press", ("ctrl", "g")) in fake.log and not any(e[0] in ("launch", "launch_with") for e in fake.log)
    typed = "".join(e[1] for e in fake.log if e[0] == "type")
    assert "Notepad" not in typed  # VS Code was asked for: Notepad is never opened


def test_code_file_goes_to_vs_code_even_without_naming_it(ctx, home):  # noqa: F811
    project = ctx.settings.resolved_workspace_dir / "calc"
    llm = ScriptedLLM(plan(("Type calc.py", "desktop.write_file",
                            {"path": str(project / "calc.py"), "content": "print(1 + 1)\n"})), "Done.")
    engine, fake = coding_engine(ctx, home, llm)
    done = engine.run_task(ctx.tasks.create_task("write calc.py", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.COMPLETED, done.error_message
    typed = "".join(e[1] for e in fake.log if e[0] == "type")
    assert "Visual Studio Code" in typed and "Notepad" not in typed
    assert (project / "calc.py").read_text() == "print(1 + 1)\n" and (project / ".vscode" / "settings.json").exists()


def test_confirm_asks_before_submitting(ctx, home):  # noqa: F811
    from deskagent.core.errors import ApprovalDenied

    llm = ScriptedLLM(plan(("Ask", "agent.confirm", {"summary": "Submit the contact form"}),
                           ("Say", "agent.reply", {"text": "sent"})))
    engine, _ = screen_engine(ctx, home, llm)

    def say_no(*_a, **_k):
        raise ApprovalDenied("No.")

    engine._get_approval = say_no
    done = engine.run_task(ctx.tasks.create_task("send the form", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.FAILED


def test_visible_git_commit_is_typed(tmp_path, monkeypatch):
    import shutil as _sh

    import deskagent.coding.runner as runner
    from deskagent.coding import git

    if _sh.which("git") is None:
        pytest.skip("git not installed")
    monkeypatch.setattr(runner, "LINGER_SECONDS", 0)
    (tmp_path / "a.txt").write_text("x")
    typed = []
    real = runner.start_visible

    def watch(final, project, log_path, done_path, linger=None):
        typed.append(final)
        return real(final, project, log_path, done_path, linger)

    monkeypatch.setattr(runner, "start_visible", watch)
    with runner.visible_commands():
        commit = git.checkpoint(tmp_path, "first")
    assert commit and any("commit" in argv for argv in typed) and any("add" in argv for argv in typed)
    assert not any("rev-parse" in argv for argv in typed)  # only changes are shown; looking stays quiet


def test_click_text_reads_the_screen_and_clicks(ctx, home, monkeypatch):  # noqa: F811
    from deskagent.computer import ocr

    monkeypatch.setattr(ocr, "read_lines", lambda image, min_score=0.5: [
        ocr.OcrLine("File", 10, 5, 40, 20, 0.9), ocr.OcrLine("Insert", 60, 5, 110, 20, 0.9)])
    llm = ScriptedLLM(plan(("Click Insert", "desktop.click_text", {"window_title": "Notepad", "text": "insert"})),
                      "Clicked.")
    engine, fake = screen_engine(ctx, home, llm)
    done = engine.run_task(ctx.tasks.create_task("click insert", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.COMPLETED, done.error_message
    assert ("click", 85, 12, "left", 1) in fake.log


def test_nothing_is_typed_when_another_window_keeps_the_keyboard(ctx, home):  # noqa: F811
    """The video of task #38: File Explorer opened, Chrome stayed in front, and the path went into Chrome."""
    folder = ctx.settings.resolved_workspace_dir / "todo-app"
    llm = ScriptedLLM(*[plan(("Make folder", "desktop.make_folder", {"path": str(folder)}))] * 4)
    engine, fake = screen_engine(ctx, home, llm)
    chrome = fake.add_window("Claude - Google Chrome", "chrome.exe")
    real_press = fake.press

    def windows_keeps_chrome_in_front(keys):
        real_press(keys)
        fake.active = chrome          # whatever opens, Chrome keeps the keyboard
    fake.press = windows_keeps_chrome_in_front
    fake.refuse_focus = True
    done = engine.run_task(ctx.tasks.create_task("make the folder", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.FAILED and "nothing was typed" in done.error_message.lower()
    assert not any(e[0] == "type" for e in fake.log)  # not one key went into Chrome
    assert not folder.exists()


def test_typing_stops_the_moment_the_window_loses_the_keyboard(ctx, home):  # noqa: F811
    from types import SimpleNamespace

    from deskagent.core.cancellation import CancellationToken
    from deskagent.core.errors import EnvironmentProblem
    from deskagent.tools.desktop import INSTANT
    from deskagent.tools.visible_open import type_into

    fake = HumanWindows()
    notepad = fake.add_window("Untitled - Notepad", "notepad.exe")
    other = fake.add_window("Chrome", "chrome.exe")
    fake.active = notepad
    typed = []
    real_type = fake.type_text

    def type_then_lose_focus(text, interval=0.02):
        real_type(text, interval)
        typed.append(text)
        if len(typed) == 24:
            fake.active = other           # a popup steals the keyboard after the first 24 keys
    fake.type_text = type_then_lose_focus
    ctx_ = SimpleNamespace(desktop=fake, token=CancellationToken(), speed=lambda p=None: INSTANT, pause_gate=None,
                           activity=None, desktop_lock=None, owner=None, on_user_input=None)
    with pytest.raises(EnvironmentProblem, match="typing stopped after 24"):
        type_into(ctx_, fake._info(notepad), "x" * 100)
    assert len(typed) == 24


def test_start_is_opened_with_the_cursor(ctx, home):  # noqa: F811
    from deskagent.computer.backend import ControlInfo

    llm = ScriptedLLM(plan(("Open Excel", "desktop.open_app", {"app": "excel"})), "Opened.")
    engine, fake = screen_engine(ctx, home, llm)
    taskbar = fake.add_window("Taskbar", "explorer.exe")
    fake.windows[taskbar]["controls"] = [ControlInfo("Start", "Button", rect=(900, 1040, 940, 1080))]
    real_click = fake.mouse_click

    def clicking_start_opens_it(button="left", clicks=1):
        real_click(button, clicks)
        if fake._cursor == (920, 1060):
            fake.mode, fake.buffer = "start", ""
    fake.mouse_click = clicking_start_opens_it
    done = engine.run_task(ctx.tasks.create_task("open excel", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.COMPLETED, done.error_message
    assert ("click", 920, 1060, "left", 1) in fake.log and ("press", ("win",)) not in fake.log


def test_project_search_never_climbs_above_the_workspace(ctx, home):  # noqa: F811
    """On Windows VS Code keeps its own .vscode folder in your user folder; that must never count as a project."""
    user_vscode = ctx.settings.resolved_workspace_dir.parent.parent / ".vscode"   # like C:\\Users\\you\\.vscode
    user_vscode.mkdir(parents=True, exist_ok=True)
    project = ctx.settings.resolved_workspace_dir / "calc2"
    llm = ScriptedLLM(plan(("Type calc.py", "desktop.write_file",
                            {"path": str(project / "calc.py"), "content": "print(2)\\n"})), "Done.")
    engine, fake = coding_engine(ctx, home, llm)
    done = engine.run_task(ctx.tasks.create_task("write calc.py", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.COMPLETED, done.error_message
    assert (project / ".vscode" / "settings.json").exists()
    assert not (user_vscode / "settings.json").exists()   # nothing written into the user folder's .vscode


def test_vs_code_chat_panel_never_gets_the_typing(ctx, home):  # noqa: F811
    """The screenshot: VS Code opened with the keyboard in its chat box, and the settings were typed there."""
    project = ctx.settings.resolved_workspace_dir / "shopping-list"
    llm = ScriptedLLM(plan(("Open project", "desktop.open_project_in_vscode", {"path": str(project)})), "Done.")
    engine, fake = coding_engine(ctx, home, llm)
    fake.chat_focus = True     # VS Code starts with its chat panel focused
    done = engine.run_task(ctx.tasks.create_task("open project", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.COMPLETED, done.error_message
    assert not getattr(fake, "chat_text", "")                 # nothing went into the chat
    assert ("press", ("ctrl", "1")) in fake.log
    assert (project / ".vscode" / "settings.json").exists()


def test_capital_letters_get_shift_when_typed():
    from deskagent.computer.windows import _escape_send_keys

    assert _escape_send_keys('print("Hi", True)') == 'print{(}"+hi", +true{)}'
    assert _escape_send_keys("autoClosingTags") == "auto+closing+tags"
    assert _escape_send_keys("a+B") == "a{+}+b"


def test_demo_runs_without_any_ai(ctx, home):  # noqa: F811
    from deskagent.ai.demo import demo_instruction

    def no_ai():
        raise AssertionError("the demo must not call the AI")
    fake = TypingWindows()
    engine = AgentEngine(ctx, llm_factory=no_ai, desktop=fake, home=home, policy=default_policy(
        home, ctx.settings.resolved_workspace_dir, ctx.settings.resolved_data_dir))
    real_press = fake.press

    def explorer_home(keys):
        real_press(keys)
        if keys == ["win", "e"]:
            fake.windows[fake.active]["title"] = "Home - File Explorer"
    fake.press = explorer_home
    done = engine.run_task(ctx.tasks.create_task(demo_instruction(), "telegram", on_screen=True).id)
    assert done.status == TaskStatus.COMPLETED, done.error_message
    notes = list(ctx.settings.resolved_workspace_dir.glob("demo-*.txt"))
    assert notes and "ABC xyz 123" in notes[0].read_text() and "Mouse and keyboard work" in done.result_summary


def test_vision_check_tells_which_models_see_pictures(ctx):
    import httpx

    from deskagent.ai.factory import test_vision
    from deskagent.database.providers_repository import ProviderRepository

    repo = ProviderRepository(ctx.db)
    pid = repo.save(provider_id=None, name="Groq", provider_type="openai_compatible",
                    base_url="https://api.groq.com/openai/v1", default_model="m", is_enabled=True, is_default=True)
    ctx.secrets.set(repo.get(pid).secret_name, "k-1234567890abc")
    sees = httpx.MockTransport(lambda r: httpx.Response(200, json={"choices": [{"message": {
        "content": "Red on the left, blue on the right."}}]}))
    blind = httpx.MockTransport(lambda r: httpx.Response(200, json={"choices": [{"message": {
        "content": "I cannot view images."}}]}))
    assert test_vision(ctx, repo.get(pid), sees)[0] is True
    ok, message = test_vision(ctx, repo.get(pid), blind)
    assert not ok and "does not seem to see pictures" in message


def test_caps_lock_is_turned_off_before_typing(ctx, home):  # noqa: F811
    llm = ScriptedLLM(plan(("Type", "desktop.type_text", {"window_title": "Notepad", "text": "Hello"})), "Done.")
    engine, fake = screen_engine(ctx, home, llm)
    fake.caps = True
    done = engine.run_task(ctx.tasks.create_task("type hello", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.COMPLETED, done.error_message
    log = fake.log
    assert ("press", ("capslock",)) in log and not fake.caps
    assert log.index(("press", ("capslock",))) < next(i for i, e in enumerate(log) if e[0] == "type")


def test_editor_auto_indent_never_doubles_the_indentation(ctx, home):  # noqa: F811
    """Task #52: VS Code indented after a colon and DeskAgent's own 4 spaces made 8."""
    project = ctx.settings.resolved_workspace_dir / "expense-tracker"
    code = ("import sqlite3\n\nDB_NAME = 'expenses.db'\n\n\ndef get_connection():\n    return "
            "sqlite3.connect(DB_NAME)\n\n\ndef init():\n    with get_connection() as conn:\n        "
            "conn.execute('CREATE TABLE IF NOT EXISTS e (id INTEGER)')\n")
    llm = ScriptedLLM(plan(("Type db.py", "desktop.write_file", {"path": str(project / "db.py"), "content": code})),
                      "Done.")
    engine, fake = coding_engine(ctx, home, llm)
    fake.auto_indent = True
    done = engine.run_task(ctx.tasks.create_task("write db.py", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.COMPLETED, done.error_message
    assert (project / "db.py").read_text() == code


def test_replacing_in_notepad_types_over_the_opened_file_not_save_as(ctx, home):  # noqa: F811
    """5.0.2 (task #82): replacing a file through Save As left the old README on disk. An existing file is opened
    and typed over, and the save is checked on disk."""
    target = ctx.settings.resolved_workspace_dir / "notes" / "b.txt"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("old text", encoding="utf-8")
    llm = ScriptedLLM(plan(("Replace", "desktop.write_file", {"path": str(target), "content": "new text",
                                                              "app": "notepad"})), "Done.")
    fake = TypingWindows()
    engine = AgentEngine(ctx, llm_factory=lambda: llm, desktop=fake, home=home, policy=default_policy(
        home, ctx.settings.resolved_workspace_dir, ctx.settings.resolved_data_dir))
    engine._get_approval = lambda *a, **k: None
    done = engine.run_task(ctx.tasks.create_task("replace b", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.COMPLETED, done.error_message
    assert target.read_text() == "new text"
    assert ("press", ("ctrl", "shift", "s")) not in fake.log and ("press", ("ctrl", "s")) in fake.log


def test_the_save_as_box_in_front_is_not_taken_for_the_replace_question():
    """Task #82: Alt+Y went to the Save As box (it was the app's window in front), the real "replace it?" came
    later and was never answered, so the old README stayed on disk while the step looked saved."""
    from types import SimpleNamespace

    from deskagent.tools import visible_files as vf
    from tests.fakes import FakeDesktop

    desk = FakeDesktop()
    owner = desk.add_window("README.md - Notepad", "notepad.exe")
    box = desk.add_window("Save as", "notepad.exe")
    ctx = SimpleNamespace(desktop=desk, token=SimpleNamespace(sleep=lambda _s: None))
    owner_info = next(w for w in desk.list_windows() if w.handle == owner)
    assert vf._dialog(ctx, owner_info, vf.REPLACE_WORDS, steps=1, strict=True, not_these=(box,)) is None
    assert vf._dialog(ctx, owner_info, vf.REPLACE_WORDS, steps=1) is not None  # the old, loose way took it
    confirm = desk.add_window("Confirm Save As", "notepad.exe")
    found = vf._dialog(ctx, owner_info, vf.REPLACE_WORDS, steps=1, strict=True, not_these=(box,))
    assert found is not None and found.handle == confirm


def test_code_files_go_to_vs_code_even_when_notepad_is_named(monkeypatch, ctx, home):  # noqa: F811
    from deskagent.tools import visible_files as vf

    seen = []
    monkeypatch.setattr(vf, "type_file_in_vscode", lambda c, t, content, **k: (seen.append(t), t.write_text(content)))
    monkeypatch.setattr(vf, "type_file_in_notepad", lambda *a, **k: (_ for _ in ()).throw(AssertionError("notepad")))
    target = ctx.settings.resolved_workspace_dir / "proj" / "tests" / "test_a.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    llm = ScriptedLLM(plan(("Write", "desktop.write_file", {"path": str(target), "content": "x = 1\n",
                                                            "app": "notepad"})), "Done.")
    engine = AgentEngine(ctx, llm_factory=lambda: llm, desktop=TypingWindows(), home=home, policy=default_policy(
        home, ctx.settings.resolved_workspace_dir, ctx.settings.resolved_data_dir))
    done = engine.run_task(ctx.tasks.create_task("write test_a", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.COMPLETED, done.error_message
    assert seen == [target]
    step = ctx.tasks.get_steps(done.id)[0] if hasattr(ctx.tasks, "get_steps") else None
    assert step is None or "VS Code" in (step.observation or "")


def test_a_file_this_task_made_can_be_retyped_without_asking(ctx, home):  # noqa: F811
    target = ctx.settings.resolved_workspace_dir / "notes" / "a.txt"
    llm = ScriptedLLM(plan(("First", "desktop.write_file", {"path": str(target), "content": "one", "app": "notepad"}),
                           ("Again", "desktop.write_file", {"path": str(target), "content": "two",
                                                            "app": "notepad"})), "Done.")
    fake = TypingWindows()
    engine = AgentEngine(ctx, llm_factory=lambda: llm, desktop=fake, home=home, policy=default_policy(
        home, ctx.settings.resolved_workspace_dir, ctx.settings.resolved_data_dir))

    def must_not_ask(*a, **k):
        raise AssertionError("must not ask")
    engine._get_approval = must_not_ask
    done = engine.run_task(ctx.tasks.create_task("write twice", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.COMPLETED, done.error_message
    assert target.read_text() == "two"


def test_copilot_is_switched_off_and_never_clicked():
    from deskagent.tools.visible_code import VSCODE_SETTINGS, is_ai_assistant
    assert VSCODE_SETTINGS["chat.disableAIFeatures"] is True
    assert VSCODE_SETTINGS["github.copilot.enable"] == {"*": False}
    assert is_ai_assistant("Ask Copilot") and is_ai_assistant("Chat", in_editor=True)
    assert not is_ai_assistant("Save") and not is_ai_assistant("Chat")


def test_retyping_an_open_file_in_vs_code_types_over_it_not_save_as(ctx, home):  # noqa: F811
    """Task #56: Save As over a file already open in a VS Code tab fails, leaving an unsaved Untitled tab."""
    target = ctx.settings.resolved_workspace_dir / "shop" / "shop.py"
    first, second = "x = 1\n", "def total(items):\n    return sum(items)\n"
    llm = ScriptedLLM(plan(("First", "desktop.write_file", {"path": str(target), "content": first}),
                           ("Fix it", "desktop.write_file", {"path": str(target), "content": second})), "Done.")
    engine, fake = coding_engine(ctx, home, llm)
    fake.auto_indent = True
    done = engine.run_task(ctx.tasks.create_task("write then fix", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.COMPLETED, done.error_message
    assert target.read_text() == second
    # two new files (settings.json, shop.py); the fix is typed over shop.py, not a third new file
    assert sum(1 for e in fake.log if e == ("press", ("ctrl", "n"))) == 2


def test_the_ai_may_not_write_vs_code_settings_itself(ctx, home):  # noqa: F811
    from deskagent.core.errors import EnvironmentProblem
    from deskagent.tools.base import ToolContext
    from deskagent.tools.visible_files import WriteFileOnScreen
    tool = WriteFileOnScreen()
    path = ctx.settings.resolved_workspace_dir / "p" / ".vscode" / "settings.json"
    with pytest.raises(EnvironmentProblem, match="writes .vscode/settings.json itself"):
        tool.run(tool.Args(path=str(path), content="{}"), ToolContext(
            policy=default_policy(home, ctx.settings.resolved_workspace_dir, ctx.settings.resolved_data_dir),
            workspace=ctx.settings.resolved_workspace_dir, home=home))


def test_ai_buttons_blocked_but_ordinary_buttons_are_not():
    from deskagent.tools.visible_code import is_ai_assistant
    assert is_ai_assistant("Claude Code") and is_ai_assistant("Open Claude")
    assert not is_ai_assistant("Continue") and not is_ai_assistant("Decline")


def test_existing_settings_file_is_retyped_in_plain_text_mode(ctx, home):  # noqa: F811
    """Tasks #56/#57/#59: typing over an existing settings.json in JSON mode dropped letters and added braces."""
    import json as _json

    project = ctx.settings.resolved_workspace_dir / "duka"
    (project / ".vscode").mkdir(parents=True)
    (project / ".vscode" / "settings.json").write_text('{\n  "editor.autoClosingBrackets": "never",\n')  # corrupt
    llm = ScriptedLLM(plan(("Open", "desktop.open_project_in_vscode", {"path": str(project)})), "Done.")
    engine, fake = coding_engine(ctx, home, llm)
    fake.json_mode_bug = True
    done = engine.run_task(ctx.tasks.create_task("open duka", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.COMPLETED, done.error_message
    saved = _json.loads((project / ".vscode" / "settings.json").read_text())
    assert saved["editor.autoClosingBrackets"] == "never" and saved["chat.disableAIFeatures"] is True
    assert ("press", ("ctrl", "k")) in fake.log and ("press", ("m",)) in fake.log


def test_settings_that_cannot_be_confirmed_never_fail_the_job(ctx, home):  # noqa: F811
    """Tasks #56/#57/#59 spent hours on a settings file. One attempt, a note, and the work goes on."""
    project = ctx.settings.resolved_workspace_dir / "duka2"
    (project / ".vscode").mkdir(parents=True)
    (project / ".vscode" / "settings.json").write_text("not json at all")
    code = "print('hi')\n"
    llm = ScriptedLLM(plan(("Open", "desktop.open_project_in_vscode", {"path": str(project)}),
                           ("Type", "desktop.write_file", {"path": str(project / "app.py"), "content": code})),
                      "Done.")
    engine, fake = coding_engine(ctx, home, llm)
    fake.json_mode_bug = True
    real_press = fake.press

    def no_plain_text(keys):  # the language list never switches: the retype stays garbled
        if keys == ["m"]:
            return
        real_press(keys)
    fake.press = no_plain_text
    done = engine.run_task(ctx.tasks.create_task("open duka2", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.COMPLETED, done.error_message
    assert (project / "app.py").read_text() == code


def test_code_tools_find_a_project_made_on_screen(ctx, home):  # noqa: F811
    """Tasks #55-#59: 'There is no project folder at ...\\DeskAgent\\projects\\duka-tracker'."""
    from deskagent.coding.roots import CodeRoots

    ws = ctx.settings.resolved_workspace_dir
    (ws / "duka-tracker").mkdir(parents=True, exist_ok=True)
    roots = CodeRoots(ctx.preferences, ws, ctx.settings.resolved_data_dir, home)
    assert roots.project("duka-tracker") == (ws / "duka-tracker").resolve()
    assert roots.project(str(ws / "duka-tracker")) == (ws / "duka-tracker").resolve()
    with pytest.raises(Exception, match="looked in"):
        roots.project("nope-not-here")


def test_listing_projects_survives_a_deleted_coding_folder(ctx, home):  # noqa: F811
    """Tasks #53/#55/#58/#59: [WinError 3] 'C:\\Projects\\scoe-school-system'."""
    from deskagent.coding.roots import ROOTS_KEY
    from deskagent.tools.base import ToolContext
    from deskagent.tools.coding import ListProjects

    gone = ctx.settings.resolved_workspace_dir.parent / "deleted-coding-folder"
    ctx.preferences.set(ROOTS_KEY, [str(gone)], "test")
    (ctx.settings.resolved_workspace_dir / "made-on-screen").mkdir(parents=True, exist_ok=True)
    engine, _ = coding_engine(ctx, home, ScriptedLLM(plan(), "x"))
    tool_ctx = ToolContext(policy=engine.policy, workspace=ctx.settings.resolved_workspace_dir, home=home,
                           code=engine.code)
    result = ListProjects().run(ListProjects.Args(), tool_ctx)
    assert result.ok and "does not exist yet" in result.observation and "made-on-screen" in result.observation


def _typing_ctx(ctx, home, minutes_left, profile=(80, 30, 85)):
    import time as _t

    from deskagent.humanspeed.params import SpeedParams
    from deskagent.tools.base import ToolContext

    params = SpeedParams.from_values(profile, profile="slow")
    return ToolContext(policy=None, workspace=ctx.settings.resolved_workspace_dir, home=home,
                       speed=lambda _process: params, deadline=_t.monotonic() + minutes_left * 60)


def test_typing_speed_numbers_match_what_the_user_saw():
    """Task #57: ~1,400 characters of settings took 17 minutes on the Slow profile (about 85 characters a minute)."""
    from deskagent.humanspeed.params import SpeedParams

    slow = SpeedParams.from_values((80, 30, 85), profile="slow")
    fast = SpeedParams.from_values((20, 10, 15), profile="fast")
    assert 10 <= slow.seconds_to_type(1000) / 60 <= 13
    assert 5 <= fast.seconds_to_type(1000) / 60 <= 7  # 1-3 keys a second at best: about twice as fast


def test_a_file_that_cannot_be_typed_in_the_time_left_is_refused(ctx, home):  # noqa: F811
    """Task #60: a 15-minute job ran 30 minutes because one file took the whole time."""
    from deskagent.core.errors import EnvironmentProblem
    from deskagent.tools.visible_files import check_time_to_type

    tool_ctx = _typing_ctx(ctx, home, minutes_left=5)
    check_time_to_type(tool_ctx, "x" * 200, "code.exe", "small.py")  # ~2.5 minutes: fine
    with pytest.raises(EnvironmentProblem, match="shorter version"):
        check_time_to_type(tool_ctx, "x" * 2000, "code.exe", "big.py")
    almost_out = _typing_ctx(ctx, home, minutes_left=0.5)
    with pytest.raises(EnvironmentProblem, match="Do not start another file"):
        check_time_to_type(almost_out, "x" * 400, "code.exe", "late.py")


def test_no_deadline_or_instant_speed_means_no_refusal(ctx, home):  # noqa: F811
    from deskagent.tools.visible_files import check_time_to_type

    tool_ctx = _typing_ctx(ctx, home, minutes_left=0.1)
    tool_ctx.deadline = None
    check_time_to_type(tool_ctx, "x" * 50_000, "code.exe", "no-deadline.py")


def test_the_planner_is_told_how_slow_typing_is(ctx, home, monkeypatch):  # noqa: F811
    from deskagent.humanspeed.params import SpeedParams

    engine, _ = coding_engine(ctx, home, ScriptedLLM(plan(), "x"))
    assert engine._typing_note() == ""  # tests run at instant speed
    monkeypatch.setattr(engine, "_speed", lambda _p: SpeedParams.from_values((80, 30, 85), profile="slow"))
    note = engine._typing_note()
    assert "1,000 characters take about 11 minutes" in note and "refused" in note



# ───────────── 1.8.6: leaving the desktop clean, Save As, split prompts ─────────────

def test_apps_the_task_opened_are_closed_and_yours_are_left_alone(ctx, home):  # noqa: F811
    llm = ScriptedLLM(plan(("Open Excel", "desktop.open_app", {"app": "excel"})), "Opened Excel.")
    engine, fake = screen_engine(ctx, home, llm)            # your Notepad is already open
    yours = next(iter(fake.windows))
    done = engine.run_task(ctx.tasks.create_task("open excel", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.COMPLETED, done.error_message
    assert list(fake.windows) == [yours]                    # Excel closed again, your Notepad untouched
    assert "Closed what it opened" in done.result_summary and "Excel" in done.result_summary
    assert not any(e[0] in ("launch", "launch_with") for e in fake.log)


def test_an_app_that_asks_to_save_stays_open_and_is_reported(ctx, home):  # noqa: F811
    llm = ScriptedLLM(plan(("Open Excel", "desktop.open_app", {"app": "excel"})), "Opened Excel.")
    engine, fake = screen_engine(ctx, home, llm)
    real_close, real_press = fake.close, fake.press

    def close_asks(handle):
        if "Excel" in fake.windows[handle]["title"]:
            fake.add_window("Microsoft Excel", "excel.exe")   # "Do you want to save the changes?"
        else:
            real_close(handle)

    def press(keys):
        if keys == ["esc"] and fake.windows.get(fake.active, {}).get("title") == "Microsoft Excel":
            fake.log.append(("press", ("esc",)))
            fake.windows.pop(fake.active)                      # Escape answers Cancel
            fake.active = next(h for h, w in fake.windows.items() if "Excel" in w["title"])
            return
        real_press(keys)

    fake.close, fake.press = close_asks, press
    done = engine.run_task(ctx.tasks.create_task("open excel", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.COMPLETED, done.error_message
    assert any("Book1 - Excel" == w["title"] for w in fake.windows.values())    # nothing was discarded
    assert ("press", ("esc",)) in fake.log and "Left open" in done.result_summary
    assert not any(w["title"] == "Microsoft Excel" for w in fake.windows.values())   # the question was cancelled


def test_a_task_that_opened_nothing_closes_nothing(ctx, home):  # noqa: F811
    llm = ScriptedLLM(plan(("Look", "desktop.list_windows", {})), "Looked.")
    engine, fake = screen_engine(ctx, home, llm)
    done = engine.run_task(ctx.tasks.create_task("look", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.COMPLETED and len(fake.windows) == 1
    assert "Closed" not in (done.result_summary or "")


def test_closing_can_be_switched_off(ctx, home):  # noqa: F811
    ctx.preferences.set("agent.close_opened_apps", False)
    llm = ScriptedLLM(plan(("Open Excel", "desktop.open_app", {"app": "excel"})), "Opened Excel.")
    engine, fake = screen_engine(ctx, home, llm)
    done = engine.run_task(ctx.tasks.create_task("open excel", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.COMPLETED
    assert any("Excel" in w["title"] for w in fake.windows.values())


def test_a_failed_task_also_closes_what_it_opened(ctx, home):  # noqa: F811
    llm = ScriptedLLM(*[plan(("Open Excel", "desktop.open_app", {"app": "excel"}),
                             ("Read a missing file", "files.read_text", {"path": "Documents/missing.txt"}))] * 6)
    engine, fake = screen_engine(ctx, home, llm)
    done = engine.run_task(ctx.tasks.create_task("open excel", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.COMPLETED and "Not solved:" in done.result_summary
    assert not any("Excel" in w["title"] for w in fake.windows.values())   # nothing is left open behind a problem


class ExcelWindows(TypingWindows):
    """Excel as task #63 met it: a start screen titled just "Excel" that ignores F12, then a workbook; F12 opens a
    Save As box owned by the workbook, and UI Automation does not list such a box as a top-level window."""

    def __init__(self):
        super().__init__()
        self.f12 = 0
        self.ignored = 0
        self.slow_box = 0          # F12 presses that are swallowed while Excel is busy

    def list_windows(self):
        return [self._info(h) for h, w in self.windows.items() if not w.get("hidden")]

    def press(self, keys):
        if keys == ["f12"]:
            self.f12 += 1
            self.log.append(("press", ("f12",)))
            owner = self.active
            if self.windows[owner]["title"] == "Excel":
                self.ignored += 1
                return
            if self.slow_box:
                self.slow_box -= 1
                return
            self.box_owner = owner
            box = self.add_window("Save As", "excel.exe")
            self.windows[box].update(owner=owner, hidden=True, text="")
            return
        window = self.windows.get(self.active, {})
        if keys == ["enter"] and window.get("title") == "Save As":
            self.log.append(("press", ("enter",)))
            Path(window["text"].strip('"')).write_text("xlsx", encoding="utf-8")
            self.windows.pop(self.active)
            self.active = self.box_owner
            return
        super().press(keys)


def _save_as_ctx(ctx, home, fake):  # noqa: F811
    from types import SimpleNamespace

    from deskagent.core.cancellation import CancellationToken
    from deskagent.tools.desktop import INSTANT

    return SimpleNamespace(desktop=fake, token=CancellationToken(), speed=lambda p=None: INSTANT, pause_gate=None,
                           activity=None, desktop_lock=None, owner=None, on_user_input=None, visible_pointer=True,
                           workspace=ctx.settings.resolved_workspace_dir, home=home, made_files=set(),
                           launched={}, deadline=None)


def test_save_as_waits_for_the_workbook_and_finds_the_hidden_box(ctx, home, tmp_path):  # noqa: F811
    from deskagent.tools.visible_files import type_into_save_box

    fake = ExcelWindows()
    handle = fake.add_window("Excel", "excel.exe")          # the start screen, just after Ctrl+N
    start = {"n": 0}
    real_list = fake.list_windows

    def becomes_a_workbook():
        start["n"] += 1
        if start["n"] == 6:                                 # Excel finishes making the workbook a moment later
            fake.windows[handle]["title"] = "Book1 - Excel"
        return real_list()

    fake.list_windows = becomes_a_workbook
    target = tmp_path / "duka-suite.xlsx"
    type_into_save_box(_save_as_ctx(ctx, home, fake), fake._info(handle), target, ["f12"], False)
    assert target.exists()
    assert fake.ignored == 0 and fake.f12 == 1              # F12 was pressed once, on the workbook, not the start screen


def test_save_as_presses_the_key_again_when_excel_was_busy(ctx, home, tmp_path):  # noqa: F811
    from deskagent.tools.visible_files import type_into_save_box

    fake = ExcelWindows()
    handle = fake.add_window("Book1 - Excel", "excel.exe")
    fake.slow_box = 1                                       # the first F12 is swallowed
    target = tmp_path / "book.xlsx"
    type_into_save_box(_save_as_ctx(ctx, home, fake), fake._info(handle), target, ["f12"], False)
    assert target.exists() and fake.f12 == 2


def test_a_box_that_is_already_open_is_not_opened_again(ctx, home, tmp_path):  # noqa: F811
    from deskagent.tools.visible_files import type_into_save_box

    fake = ExcelWindows()
    handle = fake.add_window("Book1 - Excel", "excel.exe")
    fake.press(["f12"])                                     # the box is open (and invisible to the window list)
    assert fake.f12 == 1
    target = tmp_path / "book.xlsx"
    type_into_save_box(_save_as_ctx(ctx, home, fake), fake._info(handle), target, ["f12"], False)
    assert target.exists() and fake.f12 == 1


def test_a_box_the_app_opened_counts_as_the_app_being_in_front(ctx, home):  # noqa: F811
    from deskagent.tools.visible_open import is_front

    fake = ExcelWindows()
    book = fake.add_window("Book1 - Excel", "excel.exe")
    other = fake.add_window("Notes - Notepad", "notepad.exe")
    fake.active = book
    fake.press(["f12"])                                     # Save As, owned by the workbook, now in front
    box_ctx = _save_as_ctx(ctx, home, fake)
    assert is_front(box_ctx, fake._info(book))              # its own box: keys stay inside Excel
    assert not is_front(box_ctx, fake._info(other))         # another app is not in front
    fake.active = other
    assert not is_front(box_ctx, fake._info(book))


def test_keys_bring_the_window_back_once_if_it_just_lost_the_keyboard(ctx, home):  # noqa: F811
    from deskagent.tools.visible_open import press_into

    fake = HumanWindows()
    code = fake.add_window("make_csv.py - duka - Visual Studio Code", "code.exe")
    fake.add_window("DeskAgent terminal 1234", "cmd.exe")   # a command just finished there: it has the keyboard
    ctx_ = _save_as_ctx(ctx, home, fake)
    press_into(ctx_, fake._info(code), ["ctrl", "1"])
    assert ("press", ("ctrl", "1")) in fake.log and fake.active == code
    fake2 = HumanWindows()
    notes = fake2.add_window("a.py - Visual Studio Code", "code.exe")
    fake2.add_window("Chrome", "chrome.exe")
    fake2.refuse_focus = True                               # Windows will not give the keyboard back
    with pytest.raises(Exception, match="not in front"):
        press_into(_save_as_ctx(ctx, home, fake2), fake2._info(notes), ["ctrl", "1"])
    assert not any(e[0] == "press" and e[1] == ("ctrl", "1") for e in fake2.log)


def test_task_that_fails_often_but_keeps_working_is_not_stopped(ctx, home):  # noqa: F811
    """Task #64 died on its fourth failure after 76 good minutes: old failures never counted down."""
    (home / "Documents").mkdir(parents=True, exist_ok=True)
    (home / "Documents" / "notes.txt").write_text("hello")
    missing = ("Read a missing file", "files.read_text", {"path": "Documents/missing.txt"})
    good = ("Read notes", "files.read_text", {"path": "Documents/notes.txt"})
    rounds = []
    for _ in range(5):                       # five failures, each followed by good work
        rounds.append(plan(missing, more=True))
        rounds.append(plan(good, good, more=True))
    rounds.append(plan(good))
    llm = ScriptedLLM(*rounds, "All done.")
    engine, fake = screen_engine(ctx, home, llm)
    done = engine.run_task(ctx.tasks.create_task("keep going", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.COMPLETED, done.error_message


def test_failures_in_a_row_still_stop_the_task(ctx, home):  # noqa: F811
    missing = ("Read a missing file", "files.read_text", {"path": "Documents/missing.txt"})
    llm = ScriptedLLM(*[plan(missing, more=True)] * 8)
    engine, fake = screen_engine(ctx, home, llm)
    done = engine.run_task(ctx.tasks.create_task("keep failing", "desktop", on_screen=True).id)
    assert done.status == TaskStatus.FAILED
