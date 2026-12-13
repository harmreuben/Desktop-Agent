"""Start page (quick start, console menu, pace), Chat modes, Midnight theme and coding folders."""

import pytest

from deskagent.app.main_window import MainWindow
from deskagent.app.pages.start import QUICK_STARTS, StartPage, new_session_id
from deskagent.app.theme import THEMES
from deskagent.ai.factory import ConnectionResult
from deskagent.database.providers_repository import ProviderRepository
from deskagent.database.speed_repository import SpeedRepository


@pytest.fixture
def window(qapp, ctx, yes, tmp_path):
    w = MainWindow(ctx, confirm=yes, startup_dir=tmp_path / "Startup",
                   tester=lambda pid: ConnectionResult(True, f"Connected to provider {pid}"))
    yield w
    w.timer.stop()
    w.close()


def test_session_id_shape():
    sid = new_session_id()
    assert sid.startswith("DA-") and len(sid.split("-")) == 3 and new_session_id() != sid


def test_quick_start_opens_chat_with_a_starter(window):
    start = window.pages["start"]
    start.buttons["1"].click()
    chat = window.pages["chat"]
    assert window.current_key() == "chat"
    assert chat.input.toPlainText() == "In my project " and chat.mode.currentData() == "auto"


def test_review_option_sets_review_mode_and_cursor_in_the_gap(window):
    start = window.pages["start"]
    start.input.setText("5")
    start.input.returnPressed.emit()
    chat = window.pages["chat"]
    assert chat.mode.currentData() == "review"
    assert chat.input.textCursor().position() == len("Review the project ")


def test_every_option_has_a_card_and_bad_input_is_explained(window):
    start = window.pages["start"]
    for option in QUICK_STARTS:
        assert start.buttons[option.key].accessibleName() == option.label and option.blurb
    assert not start.choose("42") and "not an option" in start.reply.text()
    assert start.buttons["8"].isEnabled()
    assert start.choose("7") and window.current_key() == "tasks"
    window.navigate("start")
    assert start.choose("s") and window.current_key() == "settings"


def test_pace_changes_the_active_speed_profile(window, ctx):
    start = window.pages["start"]
    start.pace.setCurrentIndex(start.pace.findData("fast"))
    assert SpeedRepository(ctx.db).active().name == "fast"
    assert "Fast" in start.pace_chip.text()


def test_header_shows_session_and_provider(window, ctx):
    start = window.pages["start"]
    assert window.session_id in start.meta.text() and "no AI provider" in start.meta.text()
    ProviderRepository(ctx.db).save(name="Gemini", provider_type="gemini", base_url=None,
                                    default_model="gemini-x")
    start.refresh()
    assert "Gemini · gemini-x" in start.meta.text()


def test_check_ai_connection(qapp, ctx):
    page = StartPage(ctx, lambda *_: None, lambda _k: None, "DA-1", background=False,
                     tester=lambda pid: ConnectionResult(True, "Connected · OK"))
    page.check_ai()
    assert page.status.tone == "warning"  # no provider yet
    ProviderRepository(ctx.db).save(name="Gemini", provider_type="gemini", base_url=None, default_model="g")
    page.check_ai()
    assert page.status.tone == "success" and "Connected" in page.status.text()


def test_midnight_theme_applies_and_persists(window, ctx, qapp):
    general = window.pages["settings"].general
    general.midnight.setChecked(True)
    assert ctx.preferences.get("ui.theme") == "midnight"
    assert THEMES["midnight"]["bg"] in qapp.styleSheet() and "QFrame#console" in qapp.styleSheet()
    general.dark.setChecked(True)
    assert ctx.preferences.get("ui.theme") == "dark"


def test_chat_mode_goes_into_the_task(window, ctx):
    chat = window.pages["chat"]
    chat.mode.setCurrentIndex(chat.mode.findData("plan"))
    chat.input.setPlainText("plan my week")
    chat.send()
    [task] = ctx.tasks.list_tasks()
    assert task.mode == "plan" and task.instruction == "plan my week"


def test_coding_folders_add_and_remove(window, ctx, tmp_path):
    general = window.pages["settings"].general
    general.home = tmp_path / "home"
    code = tmp_path / "home" / "Documents" / "Code"
    code.mkdir(parents=True)
    general.choose_folder = lambda: str(code)
    general._add_code_folder()
    assert general.code_msg.tone == "success" and general.code_list.count() == 2
    general.choose_folder = lambda: str(tmp_path / "home")
    general._add_code_folder()
    assert general.code_msg.tone == "danger" and general.code_list.count() == 2
    general.code_list.setCurrentRow(0)
    general._remove_code_folder()
    assert general.code_msg.tone == "warning"  # the built-in folder stays
    general.code_list.setCurrentRow(1)
    general._remove_code_folder()
    assert general.code_msg.tone == "success" and general.code_list.count() == 1


def test_chat_on_screen_option(window, ctx):
    chat = window.pages["chat"]
    chat.mode.setCurrentIndex(chat.mode.findData("screen"))
    chat.input.setPlainText("open Notepad and write a shopping list")
    chat.send()
    [task] = ctx.tasks.list_tasks()
    assert task.on_screen and task.mode == "auto"


def test_screen_tile_and_default_setting(window, ctx):
    window.pages["start"].choose("9")
    assert window.pages["chat"].mode.currentData() == "screen"
    general = window.pages["settings"].general
    general.screen_default.setChecked(True)
    assert ctx.preferences.get("agent.screen_default") is True


def test_limits_can_be_changed_in_settings(window, ctx):
    general = window.pages["settings"].general
    general.max_task_minutes.setValue(45)
    general.max_task_steps.setValue(150)
    assert ctx.preferences.get("agent.max_task_minutes") == 45 and ctx.preferences.get("agent.max_task_steps") == 150


def test_update_button_opens_the_update_window(window, ctx, tmp_path):
    general = window.pages["settings"].general
    general.update_dir.setText(str(tmp_path))
    general.start_update(launcher=lambda *a, **k: None)
    assert "not found" in general.update_status.text()
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "update.ps1").write_text("# update")
    started = []
    general.start_update(launcher=lambda cmd, **k: started.append(cmd))
    assert started and started[0][-2:] == ["-Project", str(tmp_path)]
    assert started[0][0] == "powershell" and str(tmp_path / "scripts" / "update.ps1") in started[0]


def test_checklist_and_update_scripts_ship_with_the_project():
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    for name in ("scripts/update.ps1", "scripts/pc_checklist.ps1", "Run PC checklist.cmd", "Update DeskAgent.cmd"):
        assert (root / name).is_file(), name
    checklist = (root / "scripts" / "pc_checklist.ps1").read_text()
    assert "-m desktop" in checklist and "cursor_accuracy.py" in checklist and "doctor" in checklist
    update = (root / "scripts" / "update.ps1").read_text()
    assert "robocopy" in update and "did not arrive" in update and "$env:TEMP" in update  # never half-updated


def test_words_typed_in_the_command_bar_go_to_chat_ready_to_send(window):
    start = window.pages["start"]
    start.input.setText("Open Excel and total the rent for December")
    start.input.returnPressed.emit()
    assert window.current_key() == "chat"
    assert window.pages["chat"].input.toPlainText() == "Open Excel and total the rent for December"
