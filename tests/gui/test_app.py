"""Desktop app tests: every control does what it says and the result persists."""

import pytest

from deskagent.app.main_window import PAGES, MainWindow
from deskagent.app.pages.settings import SettingsPage
from deskagent.app.pages.speed import SpeedPage
from deskagent.app.pages.tasks import TasksPage
from deskagent.app.pages.telegram import TelegramPage
from deskagent.app.setup_logic import SETUP_DONE_KEY
from deskagent.app.theme import THEMES, apply_theme, build_qss
from deskagent.app.wizard import SKIP, SetupWizard
from deskagent.core.task_state import TaskStatus
from deskagent.database.providers_repository import ProviderRepository
from deskagent.database.speed_repository import SpeedRepository
from deskagent.database.telegram_repository import TelegramUserRepository
from deskagent.security.secrets import KnownSecret

TOKEN = "123456789:AAH-abcdefghijklmnopqrstuvwxyz12345"


@pytest.fixture
def window(qapp, ctx, yes, tmp_path):
    w = MainWindow(ctx, confirm=yes, startup_dir=tmp_path / "Startup")
    yield w
    w.timer.stop()
    w.close()


# ───────────── window & navigation ─────────────

def test_window_opens_on_start_and_navigates_everywhere(window):
    assert window.current_key() == "start"
    for key, _label in PAGES:
        window.navigate(key)
        assert window.stack.currentWidget() is window.pages[key]
    window._tick()  # auto refresh must not fail


def test_dashboard_reflects_real_configuration(window, ctx):
    dash = window.pages["dashboard"]
    assert dash.ai_name.text() == "None configured" and dash.ai_status.tone == "warning"
    pid = ProviderRepository(ctx.db).save(name="OpenRouter", provider_type="openai_compatible",
                                          base_url="https://openrouter.ai/api/v1", default_model="m/x")
    ctx.secrets.set(ProviderRepository(ctx.db).get(pid).secret_name, "key-123456")
    TelegramUserRepository(ctx.db).add(111222333)
    ctx.tasks.create_task("Open Excel", "desktop")
    dash.refresh()
    assert dash.ai_name.text() == "OpenRouter" and dash.ai_status.tone == "success"
    assert dash.tg_users.text() == "1 authorised account"
    assert dash.task_counts.text().startswith("1 queued")
    assert dash.recent.rowCount() == 1
    assert dash.speed_name.text() == "Human-like"


def test_dashboard_buttons_navigate(window):
    window.navigate("dashboard")
    from PySide6.QtWidgets import QPushButton

    buttons = {b.accessibleName() or b.text(): b for b in window.pages["dashboard"].findChildren(QPushButton)}
    buttons["Change speed"].click()
    assert window.current_key() == "speed"


def test_theme_switch_applies_and_persists(window, ctx, qapp):
    general = window.pages["settings"].general
    general.light.setChecked(True)
    assert ctx.preferences.get("ui.theme") == "light"
    assert THEMES["light"]["bg"] in qapp.styleSheet()
    general.dark.setChecked(True)
    assert ctx.preferences.get("ui.theme") == "dark"


def test_both_themes_build(qapp):
    for name in THEMES:
        assert "QPushButton#primary" in build_qss(name)
    assert apply_theme(qapp, "nonsense") == "dark"


# ───────────── Human-Speed ─────────────

def test_choosing_profile_activates_it(qapp, ctx, yes):
    page = SpeedPage(ctx, yes)
    page.profile_combo.setCurrentIndex(page.profile_combo.findData("slow"))
    assert SpeedRepository(ctx.db).active().name == "slow"
    assert page.sliders["mouse"].value() == 80
    assert not page.save_btn.isEnabled()


def test_moving_slider_then_saving_creates_custom_profile(qapp, ctx, yes, settings):
    page = SpeedPage(ctx, yes)
    page.sliders["mouse"].setValue(71)
    assert page.profile_combo.currentData() == "custom"
    assert page.save_btn.isEnabled() and page.profile_msg.tone == "warning"
    page.save_btn.click()
    from deskagent.database.connection import Database

    reopened = SpeedRepository(Database(settings.db_path))  # as after a restart
    assert reopened.active().name == "custom"
    assert reopened.active().values == (71, 50, 60)
    fresh = SpeedPage(ctx, yes)
    assert fresh.sliders["mouse"].value() == 71


def test_app_overrides_add_validate_remove(qapp, ctx, yes):
    page = SpeedPage(ctx, yes)
    page.app_name.setText("Excel")
    page.process_name.setText("excel")  # invalid: no .exe
    page.add_override()
    assert page.app_msg.tone == "danger" and page.overrides.rowCount() == 0
    page.process_name.setText("excel.exe")
    page.app_profile.setCurrentIndex(page.app_profile.findData("slow"))
    page.extra_delay.setValue(200)
    page.add_override()
    assert page.app_msg.tone == "success" and page.overrides.rowCount() == 1
    assert page.overrides.item(0, 1).text() == "EXCEL.EXE"
    page.overrides.selectRow(0)
    page.remove_override()
    assert page.overrides.rowCount() == 0


def test_remove_override_respects_no(qapp, ctx, no):
    SpeedRepository(ctx.db).add_override("Excel", "EXCEL.EXE", None)
    page = SpeedPage(ctx, no)
    page.overrides.selectRow(0)
    page.remove_override()
    assert page.overrides.rowCount() == 1


# ───────────── AI providers ─────────────

def _settings_page(ctx, confirm, tmp_path):
    return SettingsPage(ctx, on_theme=lambda _n: None, run_wizard=lambda: None,
                        confirm=confirm, startup_dir=tmp_path / "Startup")


def test_add_openrouter_provider_with_key(qapp, ctx, yes, tmp_path):
    page = _settings_page(ctx, yes, tmp_path)
    tab = page.providers
    tab.preset.setCurrentIndex(tab.preset.findData("OpenRouter"))
    tab.new_from_preset()
    assert tab.base_url.text() == "https://openrouter.ai/api/v1"
    tab.model.setText("vendor/model-name")
    tab.key.setText("sk-or-v1-testkey123456")
    tab.save_btn.click()
    [provider] = ProviderRepository(ctx.db).list()
    assert provider.name == "OpenRouter" and provider.is_default
    assert provider.default_model == "vendor/model-name"
    assert ctx.secrets.get(provider.secret_name) == "sk-or-v1-testkey123456"
    assert tab.key.text() == ""  # never left on screen
    assert tab.key_status.tone == "success"
    assert tab.message.tone == "success"


def test_provider_validation_error_is_shown(qapp, ctx, yes, tmp_path):
    page = _settings_page(ctx, yes, tmp_path)
    tab = page.providers
    tab.new_from_preset()
    tab.name.setText("")
    tab.save_btn.click()
    assert tab.message.tone == "danger"
    assert ProviderRepository(ctx.db).list() == []


def test_delete_provider_also_deletes_key(qapp, ctx, yes, tmp_path):
    repo = ProviderRepository(ctx.db)
    pid = repo.save(name="OpenAI", provider_type="openai", base_url=None, default_model=None)
    secret = repo.get(pid).secret_name
    ctx.secrets.set(secret, "key-abcdef")
    page = _settings_page(ctx, yes, tmp_path)
    tab = page.providers
    tab.delete_btn.click()
    assert repo.list() == [] and ctx.secrets.get(secret) is None


def test_edit_keeps_existing_key_when_field_blank(qapp, ctx, yes, tmp_path):
    repo = ProviderRepository(ctx.db)
    pid = repo.save(name="OpenAI", provider_type="openai", base_url=None, default_model=None)
    ctx.secrets.set(repo.get(pid).secret_name, "key-keepme")
    page = _settings_page(ctx, yes, tmp_path)
    tab = page.providers
    tab.model.setText("new-model")
    tab.save_btn.click()
    assert repo.get(pid).default_model == "new-model"
    assert ctx.secrets.get(repo.get(pid).secret_name) == "key-keepme"


# ───────────── security, storage, general ─────────────

def test_approval_pin(qapp, ctx, yes, tmp_path):
    page = _settings_page(ctx, yes, tmp_path)
    sec = page.security
    sec.pin.setText("12")
    sec.save_pin()
    assert sec.pin_status.tone == "danger" and not ctx.secrets.has(KnownSecret.APPROVAL_PIN)
    sec.pin.setText("482913")
    sec.save_pin()
    assert ctx.secrets.get(KnownSecret.APPROVAL_PIN) == "482913"
    assert sec.pin_status.tone == "success"
    assert any(sec.audit_table.item(r, 1).text() == "secret.set" for r in range(sec.audit_table.rowCount()))


def test_cleanup_button(qapp, ctx, yes, tmp_path):
    page = _settings_page(ctx, yes, tmp_path)
    storage = page.storage
    storage.clean_up()
    assert storage.clean_msg.tone == "success"
    assert storage.db_size.text().endswith("KB")


def test_start_at_sign_in_toggle(qapp, ctx, yes, tmp_path):
    page = _settings_page(ctx, yes, tmp_path)
    general = page.general
    launcher = tmp_path / "Startup" / "DeskAgent.cmd"
    general.autostart.setChecked(True)
    assert launcher.exists() and "-m deskagent app" in launcher.read_text(encoding="utf-8")
    general.autostart.setChecked(False)
    assert not launcher.exists()


# ───────────── Telegram ─────────────

def test_telegram_token_and_accounts(qapp, ctx, yes):
    page = TelegramPage(ctx, yes)
    page.token_input.setText("not-a-token")
    page.save_token()
    assert page.token_status.tone == "danger" and not ctx.secrets.has(KnownSecret.TELEGRAM_BOT_TOKEN)
    page.token_input.setText(TOKEN)
    page.save_token()
    assert ctx.secrets.get(KnownSecret.TELEGRAM_BOT_TOKEN) == TOKEN
    assert page.token_status.tone == "success" and page.token_input.text() == ""

    page.tg_id.setText("abc")
    page.add_user()
    assert page.user_msg.tone == "danger"
    page.tg_id.setText("123456789")
    page.tg_name.setText("My phone")
    page.add_user()
    assert TelegramUserRepository(ctx.db).authorised_ids() == {123456789}
    page.user_table.selectRow(0)
    page.remove_user()
    assert TelegramUserRepository(ctx.db).authorised_ids() == set()

    page.remove_token()
    assert not ctx.secrets.has(KnownSecret.TELEGRAM_BOT_TOKEN)


# ───────────── tasks ─────────────

def test_cancel_task_from_task_manager(qapp, ctx, yes):
    task = ctx.tasks.create_task("Prepare the sales report", "telegram")
    page = TasksPage(ctx, yes)
    assert page.table.rowCount() == 1
    page.table.selectRow(0)
    assert page.cancel_btn.isEnabled()
    assert "Prepare the sales report" in page.detail.toPlainText()
    page.cancel_btn.click()
    assert ctx.tasks.get(task.id).status == TaskStatus.CANCELLED
    page.table.selectRow(0)
    assert not page.cancel_btn.isEnabled()  # finished tasks cannot be cancelled again


def test_task_filter(qapp, ctx, yes):
    a = ctx.tasks.create_task("a", "cli")
    ctx.tasks.create_task("b", "cli")
    ctx.tasks.transition(a.id, TaskStatus.CANCELLED)
    page = TasksPage(ctx, yes)
    page.filter.setCurrentIndex(page.filter.findData("cancelled"))
    assert page.table.rowCount() == 1


# ───────────── first-run wizard ─────────────

def test_wizard_saves_everything(qapp, ctx):
    wizard = SetupWizard(ctx)
    wizard.provider.preset.setCurrentIndex(wizard.provider.preset.findData("OpenRouter"))
    wizard.provider.model.setText("vendor/model")
    wizard.provider.key.setText("sk-or-v1-abcdefghijkl")
    wizard.telegram.token.setText(TOKEN)
    wizard.telegram.user_id.setText("555666777")
    wizard.security.pin.setText("2468")
    wizard.accept()
    assert wizard.result() == 1
    assert ctx.preferences.get(SETUP_DONE_KEY) is True
    provider = ProviderRepository(ctx.db).default()
    assert provider.name == "OpenRouter" and provider.default_model == "vendor/model"
    assert ctx.secrets.get(provider.secret_name) == "sk-or-v1-abcdefghijkl"
    assert ctx.secrets.get(KnownSecret.TELEGRAM_BOT_TOKEN) == TOKEN
    assert ctx.secrets.get(KnownSecret.APPROVAL_PIN) == "2468"
    assert TelegramUserRepository(ctx.db).authorised_ids() == {555666777}


def test_wizard_skip_everything(qapp, ctx):
    wizard = SetupWizard(ctx)
    wizard.provider.preset.setCurrentIndex(wizard.provider.preset.findData(SKIP))
    assert not wizard.provider.key.isEnabled()
    wizard.accept()
    assert ctx.preferences.get(SETUP_DONE_KEY) is True
    assert ProviderRepository(ctx.db).list() == []


def test_wizard_page_validation(qapp, ctx):
    wizard = SetupWizard(ctx)
    wizard.telegram.user_id.setText("not a number")
    assert wizard.telegram.validatePage() is False
    assert wizard.telegram.error.tone == "danger"
    wizard.security.pin.setText("12ab")
    assert wizard.security.validatePage() is False


def test_wizard_bad_input_saves_nothing(qapp, ctx):
    wizard = SetupWizard(ctx)
    wizard.provider.key.setText("sk-or-v1-abcdefghijkl")
    wizard.security.pin.setText("1")  # invalid
    wizard.accept()
    assert wizard.result() == 0
    assert ctx.preferences.get(SETUP_DONE_KEY) is False
    assert ProviderRepository(ctx.db).list() == []


def test_wizard_offers_ollama_cloud(qapp, ctx):
    wizard = SetupWizard(ctx)
    wizard.provider.preset.setCurrentIndex(wizard.provider.preset.findData("Ollama Cloud"))
    wizard.provider.model.setText("gemma4:31b")
    wizard.provider.key.setText("ollama-key-123456")
    wizard.accept()
    provider = ProviderRepository(ctx.db).default()
    assert provider.name == "Ollama Cloud" and provider.base_url == "https://ollama.com/v1"
    assert ctx.secrets.get(provider.secret_name) == "ollama-key-123456"


# ───────────── Phase 3: chat, test connection, local API ─────────────

def _engine(ctx, tmp_path, *replies):
    from deskagent.orchestration.engine import AgentEngine
    from deskagent.security.file_access import default_policy
    from tests.integration.test_tools_and_planner import ScriptedLLM

    home = tmp_path / "home"
    (home / "Documents").mkdir(parents=True, exist_ok=True)
    (home / "Documents" / "a.csv").write_text("x,1\n", encoding="utf-8")
    llm = ScriptedLLM(*replies)
    ws = ctx.settings.resolved_workspace_dir
    return AgentEngine(ctx, lambda: llm, policy=default_policy(home, ws, ctx.settings.resolved_data_dir),
                       home=home)


def test_chat_runs_task_and_shows_plan_steps_result(qapp, ctx, tmp_path):
    import json

    from deskagent.app.pages.chat import ChatPage

    plan = json.dumps({"goal": "List documents", "steps": [
        {"description": "List Documents", "tool": "files.list_dir", "arguments": {"path": "Documents"}}]})
    engine = _engine(ctx, tmp_path, plan, "Your Documents folder has one file: a.csv.")
    page = ChatPage(ctx, engine)
    page.input.setPlainText("What is in my Documents?")
    page.send()
    assert page.input.toPlainText() == "" and page.stop_btn.isEnabled()
    [task_id] = page.my_tasks
    engine.run_task(task_id)  # what the background engine does
    text = page.view.toPlainText()
    for expected in ("What is in my Documents?", "Planning", "Plan: List documents", "✓ List Documents",
                     "Your Documents folder has one file: a.csv."):
        assert expected in text
    assert not page.stop_btn.isEnabled()


def test_chat_ignores_other_tasks_and_warns_without_provider(qapp, ctx, tmp_path):
    from deskagent.app.pages.chat import ChatPage

    page = ChatPage(ctx, _engine(ctx, tmp_path))
    assert page.notice.tone == "warning"
    ctx.bus.publish("task.result", task_id=999, summary="not mine", ok=True)
    assert "not mine" not in page.view.toPlainText()
    page.send()  # empty input does nothing
    assert page.my_tasks == set()


def test_chat_shows_failure_in_red(qapp, ctx, tmp_path):
    from deskagent.app.pages.chat import ChatPage

    page = ChatPage(ctx, _engine(ctx, tmp_path, *["no json here"] * 20))  # every reply unusable
    page.engine.PLAN_RETRY_WAIT = 0
    page.input.setPlainText("do something")
    page.send()
    page.engine.run_task(next(iter(page.my_tasks)))
    assert "could not produce a valid plan" in page.view.toPlainText()


def test_test_connection_button(qapp, ctx, yes, tmp_path):
    from deskagent.ai.factory import ConnectionResult

    calls = []

    def fake_tester(provider_id):
        calls.append(provider_id)
        return ConnectionResult(True, "Connected to Ollama Cloud · gemma4:31b · 300 ms")

    page = SettingsPage(ctx, lambda _n: None, lambda: None, yes, tmp_path / "S", fake_tester, background=False)
    tab = page.providers
    tab.test()
    assert tab.test_result.tone == "warning"  # nothing saved yet
    tab.preset.setCurrentIndex(tab.preset.findData("Ollama Cloud"))
    tab.new_from_preset()
    tab.model.setText("gemma4:31b")
    tab.key.setText("ollama-key-xyz")
    tab.test()
    assert tab.test_result.tone == "warning" and calls == []  # must save first
    tab.save_btn.click()
    tab.test_btn.click()
    assert calls and tab.test_result.tone == "success" and "Connected" in tab.test_result.text()
    assert ctx.audit.recent(action="provider.test")


def test_test_connection_failure_shown(qapp, ctx, yes, tmp_path):
    from deskagent.ai.factory import ConnectionResult

    page = SettingsPage(ctx, lambda _n: None, lambda: None, yes, tmp_path / "S",
                        lambda pid: ConnectionResult(False, "rejected the API key"), background=False)
    tab = page.providers
    tab.new_from_preset()
    tab.model.setText("m")
    tab.save_btn.click()
    tab.test_btn.click()
    assert tab.test_result.tone == "danger"


def test_local_api_toggle_and_token(qapp, ctx, yes, tmp_path):
    from deskagent.api.server import ENABLED_KEY

    page = SettingsPage(ctx, lambda _n: None, lambda: None, yes, tmp_path / "S")
    general = page.general
    general.api_enabled.setChecked(True)
    assert ctx.preferences.get(ENABLED_KEY) is True
    token = ctx.secrets.get(KnownSecret.LOCAL_API_TOKEN)
    assert token
    general._show_token()
    assert general.api_token.text() == token
    general._new_token()
    assert ctx.secrets.get(KnownSecret.LOCAL_API_TOKEN) != token


def test_dashboard_engine_status(qapp, ctx, yes, tmp_path):
    engine = _engine(ctx, tmp_path)
    w = MainWindow(ctx, confirm=yes, startup_dir=tmp_path / "S", engine=engine)
    dash = w.pages["dashboard"]
    dash.refresh()
    assert "Engine stopped" in dash.agent_status.text()
    engine.start()
    try:
        dash.refresh()
        assert "Ready" in dash.agent_status.text() and dash.agent_status.tone == "success"
    finally:
        engine.stop()
        w.timer.stop()


# ───────────── Detect from key ─────────────

def _providers_tab(ctx, yes, tmp_path, lister):
    page = SettingsPage(ctx, lambda _n: None, lambda: None, yes, tmp_path / "S",
                        background=False, lister=lister)
    return page, page.providers


def test_detect_gemini_key_fills_everything(qapp, ctx, yes, tmp_path):
    calls = []

    def lister(ptype, base, key, name):
        calls.append((ptype, base, key))
        return ["gemini-2.5-pro", "gemini-flash-latest"]

    page, tab = _providers_tab(ctx, yes, tmp_path, lister)
    tab.new_from_preset()  # starts on the OpenRouter preset
    tab.key.setText("AIzaSyA1234567890abcdefghij")
    tab.detect_btn.click()
    assert tab.type.currentData() == "gemini" and tab.name.text() == "Google Gemini"
    assert tab.base_url.text() == "" and not tab.base_url.isEnabled()
    assert calls == [("gemini", None, "AIzaSyA1234567890abcdefghij")]
    assert tab.model.text() == "gemini-flash-latest" and tab.models.isVisibleTo(page)
    assert tab.message.tone == "success"
    tab.save_btn.click()
    provider = ProviderRepository(ctx.db).default()
    assert provider.provider_type == "gemini" and provider.default_model == "gemini-flash-latest"
    assert provider.base_url is None
    assert ctx.secrets.get(provider.secret_name) == "AIzaSyA1234567890abcdefghij"


def test_detect_keeps_users_own_name_and_choice_from_list(qapp, ctx, yes, tmp_path):
    page, tab = _providers_tab(ctx, yes, tmp_path, lambda *a: ["a/model-x", "b/model-mini"])
    tab.new_from_preset()
    tab.name.setText("My router")
    tab.key.setText("sk-or-v1-abcdef123456")
    tab.detect()
    assert tab.name.text() == "My router" and tab.model.text() == "b/model-mini"
    tab.models.setCurrentIndex(tab.models.findText("a/model-x"))
    tab.models.activated.emit(tab.models.currentIndex())
    assert tab.model.text() == "a/model-x"


def test_detect_unknown_key_needs_preset_then_uses_it(qapp, ctx, yes, tmp_path):
    seen = []
    page, tab = _providers_tab(ctx, yes, tmp_path, lambda t, b, k, n: seen.append((t, b)) or ["gemma4:31b"])
    tab.new_from_preset()
    tab.base_url.clear()
    tab.key.setText("0f3c9b2a7d4e41f8a1")
    tab.detect()
    assert tab.message.tone == "warning" and "preset" in tab.message.text() and not seen
    tab.preset.setCurrentIndex(tab.preset.findData("Ollama Cloud"))
    tab.new_from_preset()
    tab.key.setText("0f3c9b2a7d4e41f8a1")
    tab.detect()
    assert seen == [("openai_compatible", "https://ollama.com/v1")] and tab.model.text() == "gemma4:31b"


def test_detect_reports_errors(qapp, ctx, yes, tmp_path):
    from deskagent.core.errors import PermissionDenied

    def failing(*_a):
        raise PermissionDenied("Gemini rejected the API key (403): bad")

    page, tab = _providers_tab(ctx, yes, tmp_path, failing)
    tab.new_from_preset()
    tab.key.setText("AIzaSyA1234567890abcdefghij")
    tab.detect()
    assert tab.message.tone == "danger" and "rejected" in tab.message.text()
    assert tab.detect_btn.isEnabled()


def test_detect_uses_saved_key_when_field_empty(qapp, ctx, yes, tmp_path):
    repo = ProviderRepository(ctx.db)
    pid = repo.save(name="Gemini", provider_type="gemini", base_url=None, default_model=None)
    ctx.secrets.set(repo.get(pid).secret_name, "AIzaSyA1234567890abcdefghij")
    got = []
    page, tab = _providers_tab(ctx, yes, tmp_path, lambda t, b, k, n: got.append(k) or ["gemini-flash-latest"])
    tab.detect()
    assert got == ["AIzaSyA1234567890abcdefghij"] and tab.model.text() == "gemini-flash-latest"


def test_invalid_saved_key_shown_in_red(qapp, ctx, yes, tmp_path):
    repo = ProviderRepository(ctx.db)
    pid = repo.save(name="Gemini", provider_type="gemini", base_url=None, default_model="Gemini")
    ctx.secrets.set(repo.get(pid).secret_name, 'curl "https://x" -H "k: v"')
    page, tab = _providers_tab(ctx, yes, tmp_path, lambda *a: [])
    assert tab.key_status.tone == "danger" and "not valid" in tab.key_status.text()


# ───────────── Paste example code ─────────────

GEMINI_EXAMPLE = '''curl "https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-latest:generateContent" \\
  -H 'Content-Type: application/json' \\
  -H 'X-goog-api-key: AQ.FAKEkey1234567890abcdefghijklmnop' \\
  -X POST \\
  -d '{"contents": [{"parts": [{"text": "hi"}]}]}'
'''


def _import_tab(ctx, yes, tmp_path, lister=lambda *a: ["a/b"]):
    from deskagent.ai.factory import ConnectionResult

    tested = []
    page = SettingsPage(ctx, lambda _n: None, lambda: None, yes, tmp_path / "S",
                        tester=lambda pid: tested.append(pid) or ConnectionResult(True, "Connected"),
                        background=False, lister=lister)
    return page, page.providers, tested


def test_paste_gemini_example_saves_and_tests(qapp, ctx, yes, tmp_path):
    page, tab, tested = _import_tab(ctx, yes, tmp_path)
    assert tab.import_snippet(GEMINI_EXAMPLE)
    [provider] = ProviderRepository(ctx.db).list()
    assert (provider.name, provider.provider_type, provider.default_model, provider.is_default) == \
        ("Google Gemini", "gemini", "gemini-flash-latest", True)
    assert ctx.secrets.get(provider.secret_name) == "AQ.FAKEkey1234567890abcdefghijklmnop"
    assert tested == [provider.id] and tab.test_result.tone == "success"
    assert tab.key.text() == ""


def test_paste_again_updates_instead_of_duplicating(qapp, ctx, yes, tmp_path):
    repo = ProviderRepository(ctx.db)
    pid = repo.save(name="Gemini", provider_type="gemini", base_url=None, default_model="old")
    ctx.secrets.set(repo.get(pid).secret_name, 'curl "bad" -H "x: y"')
    page, tab, _ = _import_tab(ctx, yes, tmp_path)
    tab.import_snippet(GEMINI_EXAMPLE)
    [provider] = repo.list()
    assert provider.id == pid and provider.name == "Gemini" and provider.default_model == "gemini-flash-latest"
    assert ctx.secrets.get(provider.secret_name).startswith("AQ.")
    assert tab.key_status.tone == "success"


def test_command_pasted_into_key_box_is_imported(qapp, ctx, yes, tmp_path):
    page, tab, tested = _import_tab(ctx, yes, tmp_path)
    tab.new_from_preset()
    tab.key.setText(GEMINI_EXAMPLE)
    tab.save_btn.click()
    assert ProviderRepository(ctx.db).default().provider_type == "gemini" and tested


def test_placeholder_example_asks_for_key_and_saves_nothing(qapp, ctx, yes, tmp_path):
    page, tab, tested = _import_tab(ctx, yes, tmp_path)
    tab.import_snippet(GEMINI_EXAMPLE.replace("AQ.FAKEkey1234567890abcdefghijklmnop", "$GEMINI_API_KEY"))
    assert tab.message.tone == "warning" and "placeholder" in tab.message.text()
    assert ProviderRepository(ctx.db).list() == [] and not tested
    assert tab.model.text() == "gemini-flash-latest"


def test_example_without_model_looks_models_up_then_saves(qapp, ctx, yes, tmp_path):
    page, tab, tested = _import_tab(ctx, yes, tmp_path, lister=lambda *a: ["x/big", "x/fast-mini"])
    tab.import_snippet('curl https://openrouter.ai/api/v1/chat/completions -H "Authorization: Bearer sk-or-v1-abcdef123456"')
    provider = ProviderRepository(ctx.db).default()
    assert provider.name == "OpenRouter" and provider.default_model == "x/fast-mini" and tested


def test_paste_bad_text_shows_error(qapp, ctx, yes, tmp_path):
    page, tab, _ = _import_tab(ctx, yes, tmp_path)
    assert not tab.import_snippet("curl -X POST")
    assert tab.message.tone == "danger"


def test_aq_keys_are_detected_as_gemini():
    from deskagent.ai.discovery import detect_provider

    assert detect_provider("AQ.Ab8FAKE123") == "Google Gemini"


def test_suggested_replacement_button_and_stale_result_cleared(qapp, ctx, yes, tmp_path):
    from deskagent.ai.factory import ConnectionResult

    answers = [ConnectionResult(False, "no longer available", suggested_model="gemini-3.5-flash-lite"),
               ConnectionResult(True, "Connected")]
    page = SettingsPage(ctx, lambda _n: None, lambda: None, yes, tmp_path / "S",
                        tester=lambda pid: answers.pop(0), background=False)
    tab = page.providers
    tab.preset.setCurrentIndex(tab.preset.findData("Google Gemini"))
    tab.new_from_preset()
    tab.model.setText("gemini-2.5-flash-lite")
    tab.key.setText("AQ.FAKEkey1234567890abcdef")
    tab.save_btn.click()
    tab.test_btn.click()
    assert tab.use_suggested_btn.isVisibleTo(page) and "gemini-3.5-flash-lite" in tab.use_suggested_btn.text()
    tab.use_suggested_btn.click()
    assert ProviderRepository(ctx.db).default().default_model == "gemini-3.5-flash-lite"
    assert tab.test_result.tone == "success" and not tab.use_suggested_btn.isVisibleTo(page)
    tab.model.setText("something-else")
    assert tab.test_result.text() == ""  # old result cleared when the model changes


def test_backup_model_field_and_button(qapp, ctx, yes, tmp_path):
    page = SettingsPage(ctx, lambda _n: None, lambda: None, yes, tmp_path / "S", background=False,
                        lister=lambda *a: ["gemini-3.5-flash", "gemini-3.5-flash-lite"])
    tab = page.providers
    tab.new_from_preset()
    tab.key.setText("AQ.FAKEkey1234567890abcdef")
    tab.detect()
    assert tab.model.text() == "gemini-3.5-flash"
    tab.models.setCurrentIndex(tab.models.findText("gemini-3.5-flash-lite"))
    tab.backup_btn.click()
    tab.save_btn.click()
    provider = ProviderRepository(ctx.db).default()
    assert provider.fallback_model == "gemini-3.5-flash-lite"
    page2 = SettingsPage(ctx, lambda _n: None, lambda: None, yes, tmp_path / "S")
    assert page2.providers.backup_model.text() == "gemini-3.5-flash-lite"


# ───────────── Phase 4: emergency stop and Live desktop ─────────────

def test_emergency_stop_button_toggles_and_audits(qapp, ctx, yes, tmp_path):
    from tests.fakes import FakeDesktop

    fake = FakeDesktop()
    fake.add_window("Untitled - Notepad", "notepad.exe")
    engine = _engine(ctx, tmp_path)
    w = MainWindow(ctx, confirm=yes, startup_dir=tmp_path / "S", engine=engine, desktop=fake,
                   hotkey_label="Ctrl+Alt+Shift+S")
    try:
        assert "Emergency stop" in w.stop_btn.text() and "Ctrl+Alt+Shift+S" in w.stop_hint.text()
        w.stop_btn.click()
        assert ctx.desktop_lock.emergency_stopped and w.stop_btn.text() == "Resume control"
        w.navigate("live")
        assert w.pages["live"].control_status.tone == "danger"
        w.stop_btn.click()
        assert not ctx.desktop_lock.emergency_stopped and "Emergency stop" in w.stop_btn.text()
        assert ctx.audit.recent(action="agent.emergency_stop") and ctx.audit.recent(action="agent.resume_control")
    finally:
        w.timer.stop()


def test_stop_from_hotkey_updates_button(qapp, ctx, yes, tmp_path):
    engine = _engine(ctx, tmp_path)
    w = MainWindow(ctx, confirm=yes, startup_dir=tmp_path / "S", engine=engine)
    try:
        engine.emergency_stop(actor="hotkey", source="hotkey")  # what the global hotkey calls
        qapp.processEvents()
        assert w.stop_btn.text() == "Resume control"
    finally:
        w.timer.stop()


def test_live_desktop_shows_control_and_capture(qapp, ctx, tmp_path):
    from deskagent.app.pages.live_desktop import LiveDesktopPage
    from tests.fakes import FakeDesktop

    fake = FakeDesktop()
    fake.add_window("Book1 - Excel", "excel.exe")
    page = LiveDesktopPage(ctx, None, fake)
    assert page.control_status.tone == "success" and "Book1 - Excel" in page.active_window.text()
    ctx.desktop_lock.acquire("task:7")
    page.refresh()
    assert page.control_status.tone == "warning" and "task 7" in page.control_status.text()
    ctx.desktop_lock.release("task:7")
    page.capture()
    assert page.image.pixmap() is not None and not page.image.pixmap().isNull()


def test_live_desktop_without_windows(qapp, ctx):
    from deskagent.app.pages.live_desktop import LiveDesktopPage

    page = LiveDesktopPage(ctx, None, None)
    assert not page.capture_btn.isEnabled() and "needs Windows" in page.image.text()


# ───────────── Phase 5: Human-Speed page, pause/resume ─────────────

def test_speed_page_explains_values_live(qapp, ctx, yes):
    page = SpeedPage(ctx, yes)
    first = page.effect.text()
    assert "Mouse: about" in first and "Pause after each action" in first
    page.sliders["pause"].setValue(100)
    assert page.effect.text() != first


def test_auto_pause_setting_persists(qapp, ctx, yes):
    page = SpeedPage(ctx, yes)
    assert page.pause_on_input.isChecked()
    page.pause_on_input.setChecked(False)
    assert ctx.preferences.get("speed.pause_on_user_input") is False
    assert not SpeedPage(ctx, yes).pause_on_input.isChecked()


def test_try_it_moves_mouse_with_unsaved_values(qapp, ctx, yes):
    from tests.fakes import FakeDesktop

    fake = FakeDesktop()
    fake._cursor = (500, 400)
    page = SpeedPage(ctx, yes, desktop=fake, background=False)
    page.sliders["mouse"].setValue(0)
    page.try_btn.click()
    assert fake.moves[-1] == (500, 400) and (720, 560) in fake.moves  # went round the square and back
    assert page.profile_msg.tone == "success" and page.try_btn.isEnabled()
    assert ctx.desktop_lock.owner is None
    ctx.desktop_lock.emergency_stop()
    page.try_btn.click()
    assert page.profile_msg.tone == "warning"


def test_try_it_disabled_without_desktop(qapp, ctx, yes):
    assert not SpeedPage(ctx, yes).try_btn.isEnabled()


def test_sidebar_pause_and_resume(qapp, ctx, yes, tmp_path):
    engine = _engine(ctx, tmp_path)
    w = MainWindow(ctx, confirm=yes, startup_dir=tmp_path / "S", engine=engine)
    try:
        assert "Pause agent" in w.pause_btn.text()
        w.pause_btn.click()
        assert engine.paused and "Resume agent" in w.pause_btn.text()
        assert "paused by you" in w.pause_note.text()
        w.navigate("dashboard")
        assert w.pages["dashboard"].agent_status.tone == "warning"
        w.pause_btn.click()
        assert not engine.paused and not w.pause_note.isVisibleTo(w)
        engine.user_input_detected("mouse")  # what the takeover monitor calls
        qapp.processEvents()
        assert "you used the mouse" in w.pause_note.text()
    finally:
        w.timer.stop()


def test_recovery_dialog_continues_or_discards(qapp, ctx):
    from deskagent.app.recovery import ask_about_interrupted
    from deskagent.core.task_state import TaskStatus

    a = ctx.tasks.create_task("job A", "desktop")
    b = ctx.tasks.create_task("job B", "desktop")
    for t in (a, b):
        ctx.tasks.transition(t.id, TaskStatus.PLANNING)
    ctx.tasks.recover_interrupted_tasks()
    seen = []
    answers = iter(["continue", "discard"])
    result = ask_about_interrupted(ctx, None, ask=lambda text: (seen.append(text), next(answers))[1])
    assert result == [(a.id, "continue"), (b.id, "discard")] and "job A" in seen[0]
    assert ctx.tasks.get(a.id).status == TaskStatus.CANCELLED and ctx.tasks.get(b.id).status == TaskStatus.CANCELLED
    assert ctx.tasks.next_queued() is not None and ctx.tasks.interrupted() == []


def test_live_panel_shows_task_step_cursor_and_take_control(qapp, ctx, tmp_path):
    from deskagent.app.pages.live_desktop import LiveDesktopPage
    from deskagent.orchestration.engine import AgentEngine
    from tests.fakes import FakeDesktop

    fake = FakeDesktop()
    fake.add_window("Book1 - Excel", "excel.exe")
    engine = AgentEngine(ctx, lambda: None, home=tmp_path, desktop=fake)
    task = ctx.tasks.create_task("make a report", "desktop")
    engine.current_task, engine.current_step = task.id, "Type the data (desktop.type_table)"
    page = LiveDesktopPage(ctx, engine, fake)
    page.refresh()
    assert "make a report" in page.fields["task"].text() and "Type the data" in page.fields["step"].text()
    assert page.fields["cursor"].text().startswith("(") and "Excel" in page.fields["window"].text()
    page.take_btn.click()
    assert engine.paused and page.give_btn.isEnabled()
    page.give_btn.click()
    assert not engine.paused
