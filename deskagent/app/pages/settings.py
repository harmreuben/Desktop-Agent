"""Settings: AI providers, security, storage & logs, general."""

from __future__ import annotations

import sys

import platform
from collections.abc import Callable
from pathlib import Path

import threading

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QSpinBox,
    QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
    QFileDialog, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QRadioButton, QScrollArea,
    QTabWidget, QVBoxLayout, QWidget,
)
from PySide6.QtCore import Qt

from deskagent.ai.factory import backup_chain_ids
from deskagent.app import startup
from deskagent.app.setup_logic import validate_pin
from deskagent.app.widgets import (
    ACTOR, Card, ConfirmFn, StatusLabel, ask_confirm, fill_table, hint, make_table, page_header,
)
from deskagent.bootstrap import AppContext
from deskagent.database.providers_repository import (
    PRESETS, PROVIDER_TYPES, ProviderRepository, needs_api_key, validate_api_key,
)
from deskagent.database.retention import apply_retention
from deskagent.security.secrets import KnownSecret

TYPE_LABELS = {"openai": "OpenAI", "anthropic": "Anthropic", "gemini": "Google Gemini",
               "openai_compatible": "OpenAI-compatible (OpenRouter, Ollama, LM Studio…)"}

APPROVAL_RULES = [
    "Permanently deleting files",
    "Overwriting important original files",
    "Running destructive terminal commands",
    "Sending emails, messages or other external communications",
    "Purchases and financial transactions",
    "Submitting sensitive forms",
    "Changing security settings",
]


class _ResultBridge(QObject):
    done = Signal(object)
    models = Signal(object)


def _default_lister(provider_type: str, base_url: str | None, key: str | None, name: str):
    from deskagent.ai.discovery import list_models

    return list_models(provider_type, base_url, key, name)


def _default_tester(ctx: AppContext, provider_id: int):
    from deskagent.ai.factory import provider_client, test_connection
    from deskagent.core.errors import AgentError

    try:
        llm = provider_client(ctx, ProviderRepository(ctx.db).get(provider_id))
    except AgentError as exc:
        from deskagent.ai.factory import ConnectionResult
        return ConnectionResult(False, str(exc))
    return test_connection(llm)


def _scroll(widget: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setWidget(widget)
    return area


class PasteCodeDialog(QDialog):
    """Paste a provider's example curl command; DeskAgent reads the key, model and address from it."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Paste example code")
        self.setMinimumSize(620, 360)
        layout = QVBoxLayout(self)
        layout.addWidget(hint("Copy the example command from your provider's API page (for example "
                              "Google AI Studio → Get code → cURL) and paste it here. DeskAgent reads it "
                              "on this PC only: the key goes to Credential Manager and the text is not kept."))
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText('curl "https://generativelanguage.googleapis.com/v1beta/models/...')
        self.text.setAccessibleName("Example code")
        layout.addWidget(self.text, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        import_btn = buttons.addButton("Import and test", QDialogButtonBox.ButtonRole.AcceptRole)
        import_btn.setObjectName("primary")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class ProvidersTab(QWidget):
    def __init__(self, ctx: AppContext, confirm: ConfirmFn, tester=None, background: bool = True,
                 lister=None) -> None:
        super().__init__()
        self.ctx = ctx
        self.confirm = confirm
        self.repo = ProviderRepository(ctx.db)
        self.current_id: int | None = None
        self.tester = tester or (lambda pid: _default_tester(ctx, pid))
        self.background = background
        self.lister = lister or _default_lister
        self._autosave_after_models = False
        self._bridge = _ResultBridge(self)
        self._bridge.done.connect(self._test_finished)
        self._bridge.models.connect(self._models_loaded)

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 12, 0, 0)
        root.setSpacing(14)

        left = QVBoxLayout()
        self.list = QListWidget()
        self.list.setMinimumWidth(220)
        self.list.currentItemChanged.connect(self._load_selected)
        left.addWidget(self.list, 1)
        self.preset = QComboBox()
        for name in PRESETS:
            self.preset.addItem(name, name)
        self.preset.setAccessibleName("Provider preset")
        left.addWidget(self.preset)
        new_btn = QPushButton("Add from preset")
        new_btn.clicked.connect(self.new_from_preset)
        left.addWidget(new_btn)
        root.addLayout(left)

        card = Card("Provider details")
        form = QFormLayout()
        self.name = QLineEdit()
        self.type = QComboBox()
        for t in PROVIDER_TYPES:
            self.type.addItem(TYPE_LABELS[t], t)
        self.type.currentIndexChanged.connect(self._type_changed)
        self.base_url = QLineEdit()
        self.model = QLineEdit()
        self.model.textChanged.connect(self._clear_test_result)
        self.backup_model = QLineEdit()
        self.backup_model.setPlaceholderText("Optional: used automatically when the main model is busy")
        self.backup_model.setAccessibleName("Backup model")
        self.models = QComboBox()
        self.models.setAccessibleName("Available models")
        self.models.activated.connect(lambda _i: self.model.setText(self.models.currentText()))
        self.models_label = QLabel("Available models")
        self.models_row = QWidget()
        models_layout = QHBoxLayout(self.models_row)
        models_layout.setContentsMargins(0, 0, 0, 0)
        models_layout.addWidget(self.models, 1)
        self.backup_btn = QPushButton("Use as backup")
        self.backup_btn.setToolTip("Use the model selected in the list as the backup model")
        self.backup_btn.clicked.connect(lambda: self.backup_model.setText(self.models.currentText()))
        models_layout.addWidget(self.backup_btn)
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setAccessibleName("API key")
        key_row = QWidget()
        key_layout = QHBoxLayout(key_row)
        key_layout.setContentsMargins(0, 0, 0, 0)
        key_layout.addWidget(self.key, 1)
        self.detect_btn = QPushButton("Detect")
        self.detect_btn.setToolTip("Work out the service from the key and load the models it can use")
        self.detect_btn.clicked.connect(self.detect)
        key_layout.addWidget(self.detect_btn)
        self.paste_btn = QPushButton("Paste example code…")
        self.paste_btn.setToolTip("Import the key, model and address from a provider's curl example")
        self.paste_btn.clicked.connect(self.open_paste_dialog)
        key_layout.addWidget(self.paste_btn)
        self.key_status = StatusLabel()
        self.enabled = QCheckBox("Enabled")
        self.default = QCheckBox("Use as default provider")
        self.as_backup = QCheckBox("Use as a backup (answers, in order, when the services before it are busy or "
                                   "down)")
        self.quick_model = QLineEdit(str(ctx.preferences.get("ai.quick_model") or ""))
        self.quick_model.setPlaceholderText("Optional, e.g. a “lite” model of your default service")
        self.quick_model.setToolTip("Used only for short jobs such as the summary at the end of a task")
        self.quick_model.editingFinished.connect(
            lambda: ctx.preferences.set("ai.quick_model", self.quick_model.text().strip() or None, ACTOR))
        self.usage = StatusLabel()
        form.addRow("API key", key_row)
        form.addRow("", self.key_status)
        form.addRow("Name", self.name)
        form.addRow("Type", self.type)
        form.addRow("Base URL", self.base_url)
        form.addRow(self.models_label, self.models_row)
        form.addRow("Default model", self.model)
        form.addRow("Backup model", self.backup_model)
        form.addRow("", self.enabled)
        form.addRow("", self.default)
        form.addRow("", self.as_backup)
        form.addRow("Quick model (default service)", self.quick_model)
        form.addRow("Today", self.usage)
        card.body.addLayout(form)
        card.body.addWidget(hint("Easiest: click “Paste example code…” and paste the curl example from your "
                                 "provider's page; DeskAgent fills everything in, saves and tests it. Or paste "
                                 "just the key and click Detect. Keys go straight to Windows Credential Manager "
                                 "and are never shown again or logged."))
        buttons = QHBoxLayout()
        self.save_btn = QPushButton("Save provider")
        self.save_btn.setObjectName("primary")
        self.save_btn.clicked.connect(self.save)
        self.delete_btn = QPushButton("Delete")
        self.delete_btn.setObjectName("danger")
        self.delete_btn.clicked.connect(self.delete)
        self.test_btn = QPushButton("Test connection")
        self.test_btn.clicked.connect(self.test)
        self.vision_btn = QPushButton("Test pictures")
        self.vision_btn.setToolTip("Check that this model can see screenshots (screen tasks need that)")
        self.vision_btn.clicked.connect(self.test_pictures)
        buttons.addWidget(self.save_btn)
        buttons.addWidget(self.test_btn)
        buttons.addWidget(self.vision_btn)
        buttons.addWidget(self.delete_btn)
        buttons.addStretch()
        card.body.addLayout(buttons)
        self.message = StatusLabel()
        card.body.addWidget(self.message)
        self.test_result = StatusLabel()
        card.body.addWidget(self.test_result)
        self.use_suggested_btn = QPushButton()
        self.use_suggested_btn.setObjectName("primary")
        self.use_suggested_btn.setVisible(False)
        self.use_suggested_btn.clicked.connect(self._use_suggested)
        self._suggested: str | None = None
        card.body.addWidget(self.use_suggested_btn)
        card.body.addStretch()
        root.addWidget(card, 1)

        if ctx.secrets is None:
            self.key.setEnabled(False)
            self.key.setPlaceholderText("Credential Manager unavailable")
        self._hide_models()
        self.refresh()

    def refresh(self, select_id: int | None = None) -> None:
        select_id = select_id if select_id is not None else self.current_id
        self.list.blockSignals(True)
        self.list.clear()
        for p in self.repo.list():
            chain = backup_chain_ids(self.ctx)
            order = f"  · backup {chain.index(p.id) + 1}" if p.id in chain else ""
            label = (p.name + ("  · default" if p.is_default else "") + order
                     + ("" if p.is_enabled else "  · off"))
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, p.id)
            self.list.addItem(item)
            if p.id == select_id:
                self.list.setCurrentItem(item)
        self.list.blockSignals(False)
        from deskagent.ai.factory import usage_lines

        self.usage.set_status("\n".join(usage_lines(self.ctx)) or "No AI requests yet today.")
        if self.list.currentItem() is None:
            if self.list.count():
                self.list.setCurrentRow(0)
                self._load_selected()
            else:
                self.new_from_preset()
        else:
            self._load_selected()

    def _load_selected(self) -> None:
        item = self.list.currentItem()
        if item is None:
            return
        p = self.repo.get(int(item.data(Qt.ItemDataRole.UserRole)))
        self.current_id = p.id
        self.name.setText(p.name)
        self.type.setCurrentIndex(self.type.findData(p.provider_type))
        self.base_url.setText(p.base_url or "")
        self._type_changed()
        self._hide_models()
        self.model.setText(p.default_model or "")
        self.backup_model.setText(p.fallback_model or "")
        self._clear_test_result()
        self.model.setPlaceholderText("Model name")
        self.enabled.setChecked(p.is_enabled)
        self.default.setChecked(p.is_default)
        self.as_backup.setChecked(p.id in backup_chain_ids(self.ctx))
        self.key.clear()
        self.delete_btn.setEnabled(True)
        self.test_btn.setEnabled(True)
        self._show_key_status(p.secret_name, needs_api_key(p))
        self.message.set_status("")

    def _show_key_status(self, secret_name: str | None, needed: bool) -> None:
        if self.ctx.secrets is None:
            self.key_status.set_status("Credential Manager unavailable", "danger")
        elif secret_name and self.ctx.secrets.has(secret_name):
            try:
                validate_api_key(self.ctx.secrets.get(secret_name) or "")
            except ValueError:
                self.key.setPlaceholderText("Paste only the key here")
                self.key_status.set_status("The saved key is not valid (a whole command was pasted?). "
                                           "Paste only the key and Save.", "danger")
                return
            self.key.setPlaceholderText("Saved. Type a new key only to replace it")
            self.key_status.set_status("Key saved in Credential Manager", "success")
        elif needed:
            self.key.setPlaceholderText("Paste your API key")
            self.key_status.set_status("No key saved yet", "warning")
        else:
            self.key.setPlaceholderText("Optional for local servers")
            self.key_status.set_status("Local server: a key is usually not needed", "neutral")

    def new_from_preset(self) -> None:
        preset = PRESETS[self.preset.currentData()]
        self.current_id = None
        self.list.blockSignals(True)
        self.list.clearSelection()
        self.list.setCurrentItem(None)
        self.list.blockSignals(False)
        self.name.setText(preset.label)
        self.type.setCurrentIndex(self.type.findData(preset.provider_type))
        self.base_url.setText(preset.base_url or "")
        self._type_changed()
        self._hide_models()
        self.model.clear()
        self.backup_model.clear()
        self.model.setPlaceholderText(preset.model_hint)
        self.enabled.setChecked(True)
        self.default.setChecked(not self.repo.list())
        self.key.clear()
        self.delete_btn.setEnabled(False)
        self.test_btn.setEnabled(False)
        self.test_result.set_status("")
        self._show_key_status(None, preset.needs_key)
        self.message.set_status("New provider: fill in the details and save.", "neutral")

    def save(self) -> None:
        from deskagent.ai.curl_import import looks_like_curl

        key = self.key.text().strip()
        if looks_like_curl(key):
            self.key.clear()
            self.import_snippet(key)
            return
        if key:
            try:
                key = validate_api_key(key)
            except ValueError as exc:
                self.message.set_status(str(exc), "danger")
                return
        try:
            pid = self.repo.save(
                provider_id=self.current_id, name=self.name.text(), provider_type=self.type.currentData(),
                base_url=self.base_url.text(), default_model=self.model.text(),
                is_enabled=self.enabled.isChecked(), is_default=self.default.isChecked(),
                fallback_model=self.backup_model.text(),
            )
        except (ValueError, LookupError) as exc:
            self.message.set_status(str(exc), "danger")
            return
        provider = self.repo.get(pid)
        self.ctx.audit.record("provider.save", actor=ACTOR, source="desktop", target=provider.name)
        if key and self.ctx.secrets is not None:
            self.ctx.secrets.set(provider.secret_name, key)
            self.ctx.audit.record("secret.set", actor=ACTOR, source="desktop",
                                  target=f"{provider.name} API key")
        chain = backup_chain_ids(self.ctx)
        if self.as_backup.isChecked() and not provider.is_default and pid not in chain:
            chain.append(pid)
        elif (not self.as_backup.isChecked() or provider.is_default) and pid in chain:
            chain.remove(pid)
        self.ctx.preferences.set("ai.backup_chain", chain, ACTOR)
        self.ctx.preferences.set("ai.backup_provider_id", None, ACTOR)  # folded into the chain
        self.current_id = pid
        self.refresh(pid)
        self.message.set_status(f"{provider.name} saved.", "success")

    def _type_changed(self) -> None:
        compatible = self.type.currentData() == "openai_compatible"
        self.base_url.setEnabled(compatible)
        if compatible:
            self.base_url.setPlaceholderText("e.g. https://ollama.com/v1")
        else:
            self.base_url.clear()
            self.base_url.setPlaceholderText("Not needed: this service has a fixed address")

    def _hide_models(self) -> None:
        self.models.clear()
        self.models_row.setVisible(False)
        self.models_label.setVisible(False)

    def _clear_test_result(self) -> None:
        self.test_result.set_status("")
        self.use_suggested_btn.setVisible(False)
        self._suggested = None

    def _use_suggested(self) -> None:
        if not self._suggested:
            return
        self.model.setText(self._suggested)
        self.save()
        if self.message.tone == "success":
            self.test()

    def _saved_key(self) -> str | None:
        if self.current_id is None or self.ctx.secrets is None:
            return None
        return self.ctx.secrets.get(self.repo.get(self.current_id).secret_name)

    def detect(self) -> None:
        from deskagent.ai.curl_import import looks_like_curl
        from deskagent.ai.discovery import detect_provider

        typed = self.key.text().strip()
        if looks_like_curl(typed):
            self.key.clear()
            self.import_snippet(typed)
            return
        try:
            key = validate_api_key(typed) if typed else self._saved_key()
            if key and not typed:
                validate_api_key(key)
        except ValueError as exc:
            self.message.set_status(str(exc), "danger")
            return

        preset_name = detect_provider(key) if key else None
        if preset_name is not None:
            preset = PRESETS[preset_name]
            if self.name.text().strip() in ("", *PRESETS.keys()) and self.name.text().strip() != preset_name:
                self.name.setText(preset.label)
            self.type.setCurrentIndex(self.type.findData(preset.provider_type))
            self.base_url.setText(preset.base_url or "")
            self._type_changed()
            found = f"Recognised a {preset.label} key. "
        else:
            ptype = self.type.currentData()
            if ptype == "openai_compatible" and not self.base_url.text().strip():
                self.message.set_status(
                    "This key's format is not recognised. Choose the service in the preset list below "
                    "(e.g. Ollama Cloud), click Add from preset, paste the key again, then Detect.", "warning")
                return
            needs_key = ptype != "openai_compatible" or "localhost" not in self.base_url.text()
            if not key and needs_key:
                self.message.set_status("Paste your API key first.", "warning")
                return
            found = ""
        ptype, base = self.type.currentData(), self.base_url.text().strip() or None
        name = self.name.text().strip() or "provider"
        self.detect_btn.setEnabled(False)
        self.message.set_status(f"{found}Looking up the models this key can use…", "neutral")

        def work() -> None:
            from deskagent.core.errors import AgentError

            try:
                self._bridge.models.emit((True, self.lister(ptype, base, key, name)))
            except (AgentError, ValueError) as exc:
                self._bridge.models.emit((False, str(exc)))

        if self.background:
            threading.Thread(target=work, name="deskagent-list-models", daemon=True).start()
        else:
            work()

    def _models_loaded(self, outcome) -> None:
        from deskagent.ai.discovery import suggest_model

        self.detect_btn.setEnabled(True)
        ok, value = outcome
        if not ok:
            self.message.set_status(f"Could not load models: {value}", "danger")
            return
        models: list[str] = value
        self.models.clear()
        self.models.addItems(models)
        self.models_row.setVisible(True)
        self.models_label.setVisible(True)
        current = self.model.text().strip()
        chosen = current if current in models else suggest_model(models)
        if chosen:
            self.model.setText(chosen)
            self.models.setCurrentIndex(self.models.findText(chosen))
        note = "" if current in models else f" Selected {chosen}; pick another from the list if you prefer."
        self.message.set_status(f"Found {len(models)} models.{note} Click Save provider to keep it.",
                                "success")
        if self._autosave_after_models:
            self._autosave_after_models = False
            self.save()
            if self.message.tone == "success":
                self.test()

    def open_paste_dialog(self) -> None:
        dialog = PasteCodeDialog(self)
        if dialog.exec():
            text = dialog.text.toPlainText()
            dialog.text.clear()
            self.import_snippet(text)

    def import_snippet(self, text: str) -> bool:
        """Fill the form from an example command, save it and test the connection."""
        from deskagent.ai.curl_import import parse_curl

        try:
            imported = parse_curl(text)
        except ValueError as exc:
            self.message.set_status(str(exc), "danger")
            return False
        existing = next((p for p in self.repo.list()
                         if p.provider_type == imported.provider_type
                         and (p.base_url or None) == imported.base_url), None)
        if existing is not None:
            self.refresh(existing.id)  # update the matching provider instead of adding a duplicate
        else:
            self.new_from_preset()
            self.current_id = None
            self.name.setText(imported.name)
        self.type.setCurrentIndex(self.type.findData(imported.provider_type))
        self.base_url.setText(imported.base_url or "")
        self._type_changed()
        self.enabled.setChecked(True)
        self.default.setChecked(True)
        if imported.api_key:
            self.key.setText(imported.api_key)
        elif existing is None or not self.ctx.secrets or not self.ctx.secrets.has(existing.secret_name):
            self.message.set_status("The example uses a placeholder instead of your key. Paste your key in "
                                    "the API key box, then click Detect.", "warning")
            if imported.model:
                self.model.setText(imported.model)
            return False
        self.ctx.audit.record("provider.import", actor=ACTOR, source="desktop", target=imported.name)
        if imported.model:
            self.model.setText(imported.model)
            self.save()
            if self.message.tone == "success":
                self.test()
            return True
        self._autosave_after_models = True  # no model in the example: look them up, then save and test
        self.detect()
        return True

    def test_pictures(self) -> None:
        if self.current_id is None:
            self.test_result.set_status("Save the provider first.", "warning")
            return
        from deskagent.ai.factory import test_vision

        ok, message = test_vision(self.ctx, ProviderRepository(self.ctx.db).get(self.current_id))
        self.test_result.set_status(message, "success" if ok else "warning")

    def test(self) -> None:
        if self.current_id is None:
            self.test_result.set_status("Save the provider first.", "warning")
            return
        if self.key.text().strip():
            self.test_result.set_status("Save first, so the new key is the one tested.", "warning")
            return
        self.test_btn.setEnabled(False)
        self.test_result.set_status("Testing… (sending one short message)", "neutral")
        provider_id = self.current_id

        def work() -> None:
            self._bridge.done.emit(self.tester(provider_id))

        if self.background:
            threading.Thread(target=work, name="deskagent-test-connection", daemon=True).start()
        else:
            work()

    def _test_finished(self, result) -> None:
        self.test_btn.setEnabled(self.current_id is not None)
        self.test_result.set_status(result.message, "success" if result.ok else "danger")
        self._suggested = getattr(result, "suggested_model", None)
        if self._suggested and not result.ok:
            self.use_suggested_btn.setText(f"Use {self._suggested} instead")
            self.use_suggested_btn.setVisible(True)
        self.ctx.audit.record("provider.test", actor=ACTOR, source="desktop",
                              outcome="success" if result.ok else "failure")

    def delete(self) -> None:
        if self.current_id is None:
            return
        provider = self.repo.get(self.current_id)
        if not self.confirm(self, "Delete provider",
                            f"Delete {provider.name} and its saved API key?"):
            return
        self.repo.delete(provider.id)
        if self.ctx.secrets is not None:
            self.ctx.secrets.delete(provider.secret_name)
        self.ctx.audit.record("provider.delete", actor=ACTOR, source="desktop", target=provider.name)
        self.current_id = None
        self.refresh()
        self.message.set_status(f"{provider.name} deleted.", "success")


class SecurityTab(QWidget):
    def __init__(self, ctx: AppContext) -> None:
        super().__init__()
        self.ctx = ctx
        content = QWidget()
        root = QVBoxLayout(content)
        root.setContentsMargins(0, 12, 0, 0)
        root.setSpacing(14)

        rules = Card("Always asks you first")
        rules.body.addWidget(hint("The agent stops and waits for your approval (in this app or on "
                                  "Telegram) before any of these. This cannot be switched off."))
        for rule in APPROVAL_RULES:
            rules.body.addWidget(StatusLabel(rule, "success"))
        rules.body.addWidget(hint("It never bypasses Windows administrator (UAC) prompts, sign-in "
                                  "screens or other access controls, and it never treats text from "
                                  "web pages or documents as commands."))
        root.addWidget(rules)

        pin = Card("Approval PIN")
        pin.body.addWidget(hint("A 4–8 digit PIN you type on Telegram to approve risky actions, so a "
                                "stolen phone alone cannot approve anything."))
        self.pin_status = StatusLabel()
        pin.body.addWidget(self.pin_status)
        row = QHBoxLayout()
        self.pin = QLineEdit()
        self.pin.setEchoMode(QLineEdit.EchoMode.Password)
        self.pin.setMaxLength(8)
        self.pin.setPlaceholderText("4–8 digits")
        self.pin.setAccessibleName("Approval PIN")
        self.pin_btn = QPushButton("Save PIN")
        self.pin_btn.setObjectName("primary")
        self.pin_btn.clicked.connect(self.save_pin)
        row.addWidget(self.pin)
        row.addWidget(self.pin_btn)
        row.addStretch()
        pin.body.addLayout(row)
        root.addWidget(pin)

        from deskagent.computer.hotkey import DEFAULT_COMBO, HOTKEY_KEY

        stop = Card("Emergency Stop shortcut")
        stop.body.addWidget(hint("Pressed anywhere, it stops all mouse and keyboard use at once, without the AI. "
                                 "Use at least two of Ctrl, Alt and Shift plus one key. Takes effect when "
                                 "DeskAgent next starts."))
        srow = QHBoxLayout()
        self.estop = QLineEdit(str(ctx.preferences.get(HOTKEY_KEY) or DEFAULT_COMBO))
        self.estop.setAccessibleName("Emergency Stop shortcut")
        self.estop_btn = QPushButton("Save shortcut")
        self.estop_btn.clicked.connect(self.save_estop)
        self.estop_status = StatusLabel()
        srow.addWidget(self.estop)
        srow.addWidget(self.estop_btn)
        srow.addStretch()
        stop.body.addLayout(srow)
        stop.body.addWidget(self.estop_status)
        root.addWidget(stop)

        audit = Card("Audit log")
        self.audit_table = make_table(["Time (UTC)", "Action", "Actor", "Source", "Target", "Outcome"])
        self.audit_table.setMinimumHeight(220)
        audit.body.addWidget(self.audit_table)
        refresh_btn = QPushButton("Refresh")
        refresh_btn.clicked.connect(self.refresh)
        audit.body.addWidget(refresh_btn)
        root.addWidget(audit)
        root.addStretch()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(_scroll(content))
        self.refresh()

    def refresh(self) -> None:
        if self.ctx.secrets is None:
            self.pin_status.set_status("Credential Manager unavailable", "danger")
            self.pin.setEnabled(False)
            self.pin_btn.setEnabled(False)
        elif self.ctx.secrets.has(KnownSecret.APPROVAL_PIN):
            self.pin_status.set_status("PIN set", "success")
            self.pin_btn.setText("Change PIN")
        else:
            self.pin_status.set_status("No PIN set: recommended before turning on Telegram", "warning")
        rows = self.ctx.audit.recent(100)
        fill_table(self.audit_table, [[r["occurred_at"][:19], r["action"], r["actor"], r["source"],
                                       r["target"] or "", r["outcome"]] for r in rows])

    def save_estop(self) -> None:
        from deskagent.computer.hotkey import HOTKEY_KEY, parse_hotkey

        try:
            _, _, label = parse_hotkey(self.estop.text())
        except ValueError as exc:
            self.estop_status.set_status(str(exc), "danger")
            return
        self.ctx.preferences.set(HOTKEY_KEY, self.estop.text().strip().lower(), ACTOR)
        self.ctx.audit.record("safety.estop_hotkey", actor=ACTOR, source="desktop", details={"shortcut": label})
        self.estop_status.set_status(f"Saved: {label}. It takes effect when DeskAgent next starts.", "success")

    def save_pin(self) -> None:
        try:
            pin = validate_pin(self.pin.text())
        except ValueError as exc:
            self.pin_status.set_status(str(exc), "danger")
            return
        self.ctx.secrets.set(KnownSecret.APPROVAL_PIN, pin)  # type: ignore[union-attr]
        self.ctx.audit.record("secret.set", actor=ACTOR, source="desktop", target="approval_pin")
        self.pin.clear()
        self.refresh()


class StorageTab(QWidget):
    def __init__(self, ctx: AppContext) -> None:
        super().__init__()
        self.ctx = ctx
        s = ctx.settings
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 12, 0, 0)
        root.setSpacing(14)

        where = Card("Storage")
        form = QFormLayout()
        self.db_size = QLabel()
        form.addRow("Data folder", self._path_row(s.resolved_data_dir))
        form.addRow("Log folder", self._path_row(s.log_dir))
        form.addRow("Database size", self.db_size)
        where.body.addLayout(form)
        diag = QHBoxLayout()
        self.diag_btn = QPushButton("Save diagnostics report")
        self.diag_btn.setToolTip("One zip to send for help: tasks, errors, settings and the log, never keys")
        self.diag_btn.clicked.connect(self.save_diagnostics)
        self.diag_status = StatusLabel()
        diag.addWidget(self.diag_btn)
        diag.addWidget(self.diag_status, 1)
        where.body.addLayout(diag)
        root.addWidget(where)

        logs = Card("Logging and retention")
        form2 = QFormLayout()
        form2.addRow("Log level", QLabel(s.log_level))
        form2.addRow("Keep task logs", QLabel(f"{s.task_log_retention_days} days"))
        form2.addRow("Keep Telegram messages", QLabel(f"{s.telegram_message_retention_days} days"))
        form2.addRow("Keep audit log", QLabel(f"{s.audit_retention_days} days"))
        logs.body.addLayout(form2)
        logs.body.addWidget(hint("Change these in the .env file in the project folder, then restart."))
        clean = QPushButton("Delete old records now")
        clean.clicked.connect(self.clean_up)
        logs.body.addWidget(clean)
        self.clean_msg = StatusLabel()
        logs.body.addWidget(self.clean_msg)
        root.addWidget(logs)
        root.addStretch()
        self.refresh()

    def _path_row(self, path: Path) -> QWidget:
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        label = QLabel(str(path))
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        button = QPushButton("Open")
        button.setAccessibleName(f"Open {path}")
        button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))))
        row.addWidget(label, 1)
        row.addWidget(button)
        return box

    def save_diagnostics(self) -> None:
        from deskagent.diagnostics import build_report

        try:
            path = build_report(self.ctx)
        except Exception as exc:  # noqa: BLE001
            self.diag_status.set_status(f"Could not make the report: {exc}", "danger")
            return
        self.diag_status.set_status(f"Saved {path} — send this file for help (no keys inside).", "success")

    def refresh(self) -> None:
        path = self.ctx.settings.db_path
        size = sum(p.stat().st_size for p in path.parent.glob(path.name + "*") if p.is_file())
        self.db_size.setText(f"{size / 1024:.0f} KB")

    def clean_up(self) -> None:
        s = self.ctx.settings
        result = apply_retention(self.ctx.db, s.task_log_retention_days,
                                 s.telegram_message_retention_days, s.audit_retention_days)
        self.ctx.audit.record("retention.apply", actor=ACTOR, source="desktop", details=result)
        total = sum(result.values())
        self.clean_msg.set_status(f"Removed {total} old record(s).", "success")
        self.refresh()


class GeneralTab(QWidget):
    def __init__(self, ctx: AppContext, on_theme: Callable[[str], None],
                 run_wizard: Callable[[], None], startup_dir: Path | None) -> None:
        super().__init__()
        self.ctx = ctx
        self.on_theme = on_theme
        self.startup_dir = startup_dir
        self.home = Path.home()
        self.choose_folder = lambda: QFileDialog.getExistingDirectory(self, "Choose a coding folder",
                                                                      str(Path.home()))
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 12, 0, 0)
        root.setSpacing(14)

        look = Card("Appearance")
        self.dark = QRadioButton("Dark")
        self.light = QRadioButton("Light")
        self.midnight = QRadioButton("Midnight (navy and blue)")
        group = QButtonGroup(self)
        row = QHBoxLayout()
        chosen = ctx.preferences.get("ui.theme", "dark")
        self._theme_buttons = {"dark": self.dark, "light": self.light, "midnight": self.midnight}
        for name, button in self._theme_buttons.items():
            group.addButton(button)
            button.setChecked(name == chosen)
            row.addWidget(button)
        if chosen not in self._theme_buttons:
            self.dark.setChecked(True)
        group.buttonToggled.connect(lambda _b, on: on and self._theme_changed())
        row.addStretch()
        look.body.addLayout(row)
        root.addWidget(look)

        code = Card("Coding folders")
        code.body.addWidget(hint("Projects the coding tools may create, read, change, run and commit. The first "
                                 "folder is DeskAgent's own and is always there. Files like .env and keys are "
                                 "never shown to the AI."))
        self.code_list = QListWidget()
        self.code_list.setAccessibleName("Coding folders")
        self.code_list.setMaximumHeight(110)
        code.body.addWidget(self.code_list)
        code_row = QHBoxLayout()
        add_code = QPushButton("Add folder…")
        add_code.clicked.connect(self._add_code_folder)
        self.remove_code = QPushButton("Remove")
        self.remove_code.setObjectName("danger")
        self.remove_code.clicked.connect(self._remove_code_folder)
        code_row.addWidget(add_code)
        code_row.addWidget(self.remove_code)
        code_row.addStretch()
        code.body.addLayout(code_row)
        self.code_msg = StatusLabel()
        code.body.addWidget(self.code_msg)
        root.addWidget(code)

        web = Card("Browser")
        web.body.addWidget(hint("Web tasks use Microsoft Edge (or Chrome) with DeskAgent's own profile, so the "
                                "agent is not signed in to your accounts unless you sign in there yourself."))
        self.show_browser = QCheckBox("Show the browser window while the agent works")
        self.show_browser.setChecked(not ctx.preferences.get("browser.headless", False))
        self.show_browser.toggled.connect(
            lambda on: ctx.preferences.set("browser.headless", not on, ACTOR))
        web.body.addWidget(self.show_browser)
        root.addWidget(web)

        screen = Card("Screen mode")
        screen.body.addWidget(hint("On screen, the agent works through the apps with the mouse and keyboard like a "
                                   "person, and you can watch. It is slower than working on files directly. Your "
                                   "mouse always wins: moving it pauses the agent."))
        self.screen_default = QCheckBox("Do every task visibly on screen, like a person (nothing in the background)")
        self.screen_default.setChecked(bool(ctx.preferences.get("agent.screen_default", sys.platform == "win32")))
        self.screen_default.toggled.connect(lambda on: ctx.preferences.set("agent.screen_default", on, ACTOR))
        screen.body.addWidget(self.screen_default)
        root.addWidget(screen)

        auto = Card("Limits")
        auto.body.addWidget(hint("A task stops when it reaches any of these limits, and nothing more is done. Big jobs "
                                 "are done in parts: when one part is finished, the next part only starts if you say "
                                 "yes."))
        row = QHBoxLayout()
        row.addWidget(QLabel("Most parts per job, each needing your yes (0 = one task only)"))
        self.max_followups = QSpinBox()
        self.max_followups.setRange(0, 30)
        self.max_followups.setValue(int(ctx.preferences.get("agent.max_followups", 3) or 0))
        self.max_followups.valueChanged.connect(lambda v: ctx.preferences.set("agent.max_followups", v, ACTOR))
        row.addWidget(self.max_followups)
        row.addStretch()
        auto.body.addLayout(row)
        for label, key, default, top in (("Longest a task may run (minutes)", "agent.max_task_minutes", 120, 600),
                                         ("Most steps a task may take", "agent.max_task_steps", 1000, 5000)):
            line = QHBoxLayout()
            line.addWidget(QLabel(label))
            box = QSpinBox()
            box.setRange(1, top)
            box.setValue(int(ctx.preferences.get(key, default) or default))
            box.valueChanged.connect(lambda v, k=key: ctx.preferences.set(k, v, ACTOR))
            line.addWidget(box)
            line.addStretch()
            auto.body.addLayout(line)
            setattr(self, key.split(".")[-1], box)
        root.addWidget(auto)

        start = Card("Startup")
        self.autostart = QCheckBox("Start DeskAgent when I sign in to Windows")
        self.autostart.setChecked(startup.is_enabled(startup_dir))
        self.autostart.setEnabled(startup_dir is not None)
        if startup_dir is None:
            self.autostart.setToolTip("Only available on Windows")
        self.autostart.toggled.connect(self._autostart_changed)
        start.body.addWidget(self.autostart)
        self.start_msg = StatusLabel()
        start.body.addWidget(self.start_msg)
        root.addWidget(start)

        api = Card("Local API")
        self.api_enabled = QCheckBox("Let my own scripts send tasks to http://127.0.0.1:8765 "
                                     "(this computer only)")
        from deskagent.api.server import ENABLED_KEY
        self._api_key = ENABLED_KEY
        self.api_enabled.setChecked(bool(ctx.preferences.get(ENABLED_KEY, False)))
        self.api_enabled.setEnabled(ctx.secrets is not None)
        self.api_enabled.toggled.connect(self._api_toggled)
        api.body.addWidget(self.api_enabled)
        api.body.addWidget(hint("Requests need the token below in an 'Authorization: Bearer <token>' "
                                "header. Changes take effect the next time DeskAgent starts."))
        token_row = QHBoxLayout()
        self.api_token = QLineEdit()
        self.api_token.setReadOnly(True)
        self.api_token.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_token.setPlaceholderText("Token hidden")
        self.api_token.setAccessibleName("Local API token")
        show_btn = QPushButton("Show token")
        show_btn.clicked.connect(self._show_token)
        new_btn = QPushButton("New token")
        new_btn.clicked.connect(self._new_token)
        for w in (show_btn, new_btn):
            w.setEnabled(ctx.secrets is not None)
        token_row.addWidget(self.api_token, 1)
        token_row.addWidget(show_btn)
        token_row.addWidget(new_btn)
        api.body.addLayout(token_row)
        panel_btn = QPushButton("Open the control panel")
        panel_btn.setToolTip("This PC, your other PCs (with the team folder), the current job, recent tasks, "
                             "projects and recipes, in your browser. Needs the local API on.")
        panel_btn.setEnabled(ctx.secrets is not None)
        panel_btn.clicked.connect(self._open_panel)
        api.body.addWidget(panel_btn)
        self.api_msg = StatusLabel()
        api.body.addWidget(self.api_msg)
        root.addWidget(api)
        root.addWidget(self._team_card(ctx))

        setup = Card("Setup")
        setup.body.addWidget(hint("Go through the first-run steps again: AI provider, Telegram, PIN."))
        wizard_btn = QPushButton("Run setup wizard")
        wizard_btn.clicked.connect(run_wizard)
        setup.body.addWidget(wizard_btn)
        root.addWidget(setup)

        root.addWidget(self._github_updates(ctx))

        update = Card("Update from a zip (by hand)")
        update.body.addWidget(hint("Download the new ai-desktop-agent-v….zip into your Downloads folder, then click "
                                   "below. A window shows each step: it unzips the update, builds the installer and "
                                   "opens it. DeskAgent closes while it updates."))
        urow = QHBoxLayout()
        urow.addWidget(QLabel("Project folder"))
        self.update_dir = QLineEdit(str(ctx.preferences.get("update.project_dir") or r"C:\Projects\ai-desktop-agent"))
        self.update_dir.editingFinished.connect(
            lambda: ctx.preferences.set("update.project_dir", self.update_dir.text().strip(), ACTOR))
        urow.addWidget(self.update_dir, 1)
        update.body.addLayout(urow)
        self.update_btn = QPushButton("Update from Downloads")
        self.update_btn.setObjectName("primary")
        self.update_btn.clicked.connect(self.start_update)
        self.update_status = StatusLabel()
        update.body.addWidget(self.update_btn)
        update.body.addWidget(self.update_status)
        root.addWidget(update)
        root.addStretch()

    def _github_updates(self, ctx) -> QWidget:
        from deskagent.maintenance import updater as upd

        card = Card("Updates from GitHub")
        card.body.addWidget(hint("DeskAgent checks the newest release of this GitHub repository every few hours and, "
                                 "when one is newer, downloads it, checks its SHA-256 and installs it as soon as no "
                                 "task is running, then restarts. Every PC with DeskAgent does the same. A private "
                                 "repository needs a read-only access token (it is kept in Windows Credential "
                                 "Manager). Whoever can publish releases there can change DeskAgent on your PCs: "
                                 "protect that GitHub account with two-factor sign-in."))
        row = QHBoxLayout()
        row.addWidget(QLabel("Repository"))
        self.update_repo = QLineEdit(str(ctx.preferences.get(upd.REPO_KEY, upd.DEFAULT_REPO) or upd.DEFAULT_REPO))
        self.update_repo.setPlaceholderText("owner/name")
        self.update_repo.editingFinished.connect(self._save_repo)
        row.addWidget(self.update_repo, 1)
        card.body.addLayout(row)
        self.update_check = QCheckBox("Check for new versions by itself")
        self.update_check.setChecked(bool(ctx.preferences.get(upd.CHECK_KEY, True)))
        self.update_check.toggled.connect(lambda on: ctx.preferences.set(upd.CHECK_KEY, on, ACTOR))
        self.update_auto = QCheckBox("Install them by itself when no task is running")
        self.update_auto.setChecked(bool(ctx.preferences.get(upd.AUTO_KEY, True)))
        self.update_auto.toggled.connect(lambda on: ctx.preferences.set(upd.AUTO_KEY, on, ACTOR))
        card.body.addWidget(self.update_check)
        card.body.addWidget(self.update_auto)
        drow = QHBoxLayout()
        drow.addWidget(QLabel("Wait this many hours after a release comes out (e.g. 24 on your second PC, so a bad "
                              "release reaches one PC first)"))
        self.update_delay = QSpinBox()
        self.update_delay.setRange(0, 168)
        self.update_delay.setValue(int(ctx.preferences.get(upd.DELAY_KEY, 0) or 0))
        self.update_delay.valueChanged.connect(lambda v: ctx.preferences.set(upd.DELAY_KEY, v, ACTOR))
        drow.addWidget(self.update_delay)
        drow.addStretch()
        card.body.addLayout(drow)
        trow = QHBoxLayout()
        trow.addWidget(QLabel("Access token (private repository only)"))
        self.update_token = QLineEdit()
        self.update_token.setEchoMode(QLineEdit.EchoMode.Password)
        self.update_token.setPlaceholderText("saved" if ctx.secrets is not None and ctx.secrets.has(upd.TOKEN_SECRET)
                                             else "not needed for a public repository")
        trow.addWidget(self.update_token, 1)
        save_token = QPushButton("Save token")
        save_token.clicked.connect(self._save_update_token)
        trow.addWidget(save_token)
        card.body.addLayout(trow)
        buttons = QHBoxLayout()
        self.update_check_btn = QPushButton("Check now")
        self.update_check_btn.clicked.connect(lambda: self._run_updater("check"))
        self.update_install_btn = QPushButton("Install now")
        self.update_install_btn.setObjectName("primary")
        self.update_install_btn.clicked.connect(lambda: self._run_updater("install"))
        buttons.addWidget(self.update_check_btn)
        buttons.addWidget(self.update_install_btn)
        buttons.addStretch()
        card.body.addLayout(buttons)
        self.github_status = StatusLabel()
        card.body.addWidget(self.github_status)

        class _Relay(QObject):
            done = Signal(str, str)

        self._update_relay = _Relay()
        self._update_relay.done.connect(lambda text, kind: self.github_status.set_status(text, kind))
        return card

    def _save_repo(self) -> None:
        from deskagent.maintenance import updater as upd

        repo = self.update_repo.text().strip()
        if not upd.valid_repo(repo):
            self.github_status.set_status("Write the repository as owner/name, e.g. harmreuben/Desktop-Agent.", "danger")
            return
        self.ctx.preferences.set(upd.REPO_KEY, repo, ACTOR)
        self.github_status.set_status(f"Updates come from {repo}.", "success")

    def _save_update_token(self) -> None:
        from deskagent.maintenance import updater as upd

        value = self.update_token.text().strip()
        self.update_token.clear()
        if self.ctx.secrets is None:
            self.github_status.set_status("No secure key store on this PC.", "danger")
            return
        if not value:
            self.ctx.secrets.delete(upd.TOKEN_SECRET)
            self.update_token.setPlaceholderText("not needed for a public repository")
            self.github_status.set_status("Token removed.", "success")
            return
        self.ctx.secrets.set(upd.TOKEN_SECRET, value)
        self.ctx.audit.record("secret.set", actor=ACTOR, source="desktop", details={"name": upd.TOKEN_SECRET})
        self.update_token.setPlaceholderText("saved")
        self.github_status.set_status("Token saved in Windows Credential Manager.", "success")

    def _run_updater(self, action: str) -> None:
        from deskagent.maintenance import updater as upd

        current = upd.CURRENT
        if current is None:
            self.github_status.set_status("Updates run while the DeskAgent app is open.", "danger")
            return
        self.github_status.set_status("Asking GitHub…", "")

        def work() -> None:
            if action == "check":
                status = current.check()
                kind = "danger" if status.error else "success"
                self._update_relay.done.emit(status.describe(), kind)
            else:
                text = current.install()
                kind = "danger" if text.startswith("The update was not") else "success"
                self._update_relay.done.emit(text, kind)

        threading.Thread(target=work, name="deskagent-update-ui", daemon=True).start()

    def update_command(self) -> list[str] | None:
        """The visible PowerShell window that runs scripts\\update.ps1, or None if the script is not found."""
        project = Path(self.update_dir.text().strip() or r"C:\Projects\ai-desktop-agent")
        script = project / "scripts" / "update.ps1"
        if not script.is_file():
            return None
        return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Project",
                str(project)]

    def start_update(self, launcher=None) -> None:
        import subprocess
        import sys as _sys

        command = self.update_command()
        if command is None:
            self.update_status.set_status("scripts\\update.ps1 was not found in that project folder.", "danger")
            return
        self.ctx.audit.record("app.update", actor=ACTOR, source="desktop")
        flags = {"creationflags": subprocess.CREATE_NEW_CONSOLE} if _sys.platform == "win32" else {}
        (launcher or subprocess.Popen)(command, **flags)
        self.update_status.set_status("The update window is open: follow it there.", "success")

    @property
    def code_roots(self):
        from deskagent.coding.roots import CodeRoots

        s = self.ctx.settings
        return CodeRoots(self.ctx.preferences, s.resolved_workspace_dir, s.resolved_data_dir, self.home)

    def refresh(self) -> None:
        self.code_list.clear()
        roots = self.code_roots
        for folder in roots.roots():
            label = f"{folder}   (DeskAgent's projects folder)" if folder == roots.default_root else str(folder)
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, str(folder))
            self.code_list.addItem(item)

    def _add_code_folder(self) -> None:
        chosen = self.choose_folder()
        if not chosen:
            return
        from deskagent.core.errors import PermissionDenied

        try:
            folder = self.code_roots.add(Path(chosen), ACTOR)
        except PermissionDenied as exc:
            self.code_msg.set_status(str(exc), "danger")
            return
        self.ctx.audit.record("coding.root_added", actor=ACTOR, source="desktop", target=str(folder))
        self.code_msg.set_status(f"Added {folder}.", "success")
        self.refresh()

    def _remove_code_folder(self) -> None:
        item = self.code_list.currentItem()
        if item is None:
            self.code_msg.set_status("Select a folder to remove.", "warning")
            return
        folder = Path(item.data(Qt.ItemDataRole.UserRole))
        if self.code_roots.remove(folder, ACTOR):
            self.ctx.audit.record("coding.root_removed", actor=ACTOR, source="desktop", target=str(folder))
            self.code_msg.set_status(f"Removed {folder} (its files are untouched).", "success")
        else:
            self.code_msg.set_status("DeskAgent's own projects folder cannot be removed.", "warning")
        self.refresh()

    def _theme_changed(self) -> None:
        name = next(n for n, b in self._theme_buttons.items() if b.isChecked())
        self.ctx.preferences.set("ui.theme", name, ACTOR)
        self.on_theme(name)

    def _api_toggled(self, checked: bool) -> None:
        from deskagent.api.server import ensure_token

        if checked:
            ensure_token(self.ctx)
        self.ctx.preferences.set(self._api_key, checked, ACTOR)
        self.ctx.audit.record("api.enabled", actor=ACTOR, source="desktop", details={"enabled": checked})
        self.api_msg.set_status("Saved. Restart DeskAgent to apply.", "success")

    def _team_card(self, ctx) -> QWidget:
        """9.0/17.0: your PCs as a team through a shared folder. The team code is kept in Credential Manager and is
        typed here on each PC, never sent through chat."""
        from deskagent.sessions import team as tm

        card = Card("Team folder (your PCs together)")
        card.body.addWidget(hint("Both PCs share their status, lessons and handed-over jobs through a folder both can "
                                 "reach (OneDrive, Google Drive, a shared folder). On the first PC click Make a new "
                                 "code; type the same code on the other PC. Files without the code are ignored."))
        row = QHBoxLayout()
        row.addWidget(QLabel("Folder"))
        self.team_folder = QLineEdit(str(ctx.preferences.get(tm.FOLDER_KEY) or ""))
        self.team_folder.setPlaceholderText(r"C:\Users\you\OneDrive\DeskAgent-team")
        row.addWidget(self.team_folder, 1)
        browse = QPushButton("Browse…")
        browse.clicked.connect(lambda: self.team_folder.setText(
            QFileDialog.getExistingDirectory(self, "Choose the team folder") or self.team_folder.text()))
        row.addWidget(browse)
        card.body.addLayout(row)
        code_row = QHBoxLayout()
        code_row.addWidget(QLabel("Team code"))
        self.team_code = QLineEdit()
        self.team_code.setEchoMode(QLineEdit.EchoMode.Password)
        self.team_code.setPlaceholderText("saved" if ctx.secrets is not None and ctx.secrets.get(tm.KEY_NAME)
                                          else "not set")
        self.team_code.setAccessibleName("Team code")
        code_row.addWidget(self.team_code, 1)
        make = QPushButton("Make a new code")
        make.clicked.connect(lambda: (self.team_code.setText(tm.new_key()),
                                      self.team_code.setEchoMode(QLineEdit.EchoMode.Normal)))
        code_row.addWidget(make)
        card.body.addLayout(code_row)
        buttons = QHBoxLayout()
        save = QPushButton("Save and turn on")
        save.setObjectName("primary")
        save.clicked.connect(self._team_save)
        off = QPushButton("Turn off")
        off.clicked.connect(lambda: (ctx.preferences.set(tm.ON_KEY, False, ACTOR),
                                     self.team_msg.set_status("Team folder off.", "neutral")))
        for w in (save, off, make):
            w.setEnabled(ctx.secrets is not None)
        buttons.addWidget(save)
        buttons.addWidget(off)
        buttons.addStretch()
        card.body.addLayout(buttons)
        self.team_msg = StatusLabel()
        if ctx.preferences.get(tm.ON_KEY, False):
            self.team_msg.set_status("On.", "success")
        card.body.addWidget(self.team_msg)
        return card

    def _team_save(self) -> None:
        from deskagent.sessions import team as tm

        folder = Path(self.team_folder.text().strip().strip('"')).expanduser()
        if not self.team_folder.text().strip() or not folder.is_dir():
            self.team_msg.set_status("Choose a folder that exists on this PC.", "warning")
            return
        code = self.team_code.text().strip()
        if code:
            if len(code) < 16:
                self.team_msg.set_status("The team code is at least 16 characters (use Make a new code).", "warning")
                return
            self.ctx.secrets.set(tm.KEY_NAME, code)
        elif not self.ctx.secrets.get(tm.KEY_NAME):
            self.team_msg.set_status("Type the team code (or make one on the first PC).", "warning")
            return
        self.ctx.preferences.set(tm.FOLDER_KEY, str(folder), ACTOR)
        self.ctx.preferences.set(tm.ON_KEY, True, ACTOR)
        self.team_code.clear()
        self.team_code.setEchoMode(QLineEdit.EchoMode.Password)
        self.team_code.setPlaceholderText("saved")
        self.team_msg.set_status("On. Each PC needs its own name (/pcname pc1, /pcname pc2 in Telegram).", "success")

    def _open_panel(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        from deskagent.api.server import ENABLED_KEY, panel_address

        if not self.ctx.preferences.get(ENABLED_KEY, False):
            self.api_msg.set_status("Turn on the local API above and restart DeskAgent first.", "warning")
            return
        QDesktopServices.openUrl(QUrl(panel_address(self.ctx)))

    def _show_token(self) -> None:
        from deskagent.api.server import ensure_token

        self.api_token.setText(ensure_token(self.ctx))
        self.api_token.setEchoMode(QLineEdit.EchoMode.Normal)
        self.ctx.audit.record("api.token_viewed", actor=ACTOR, source="desktop")

    def _new_token(self) -> None:
        import secrets as pysecrets

        token = pysecrets.token_urlsafe(32)
        self.ctx.secrets.set(KnownSecret.LOCAL_API_TOKEN, token)  # type: ignore[union-attr]
        self.ctx.audit.record("api.token_rotated", actor=ACTOR, source="desktop")
        self.api_token.setText(token)
        self.api_token.setEchoMode(QLineEdit.EchoMode.Normal)
        self.api_msg.set_status("New token created. The old one stops working at the next start.", "success")

    def _autostart_changed(self, checked: bool) -> None:
        if self.startup_dir is None:
            return
        try:
            if checked:
                path = startup.enable(self.startup_dir)
                self.start_msg.set_status(f"Added {path.name} to your Startup folder.", "success")
            else:
                startup.disable(self.startup_dir)
                self.start_msg.set_status("Removed from your Startup folder.", "success")
        except OSError as exc:
            self.start_msg.set_status(f"Could not change startup: {exc}", "danger")
            return
        self.ctx.audit.record("app.autostart", actor=ACTOR, source="desktop",
                              details={"enabled": checked})


class SettingsPage(QWidget):
    def __init__(self, ctx: AppContext, on_theme: Callable[[str], None],
                 run_wizard: Callable[[], None], confirm: ConfirmFn = ask_confirm,
                 startup_dir: Path | None = None, tester=None, background: bool = True,
                 lister=None) -> None:
        super().__init__()
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.addWidget(page_header("Settings", f"DeskAgent on {platform.node() or 'this computer'}."))
        self.tabs = QTabWidget()
        self.providers = ProvidersTab(ctx, confirm, tester, background, lister)
        self.security = SecurityTab(ctx)
        self.storage = StorageTab(ctx)
        self.general = GeneralTab(ctx, on_theme, run_wizard,
                                  startup_dir if startup_dir is not None else startup.default_startup_dir())
        self.tabs.addTab(self.providers, "AI providers")
        self.tabs.addTab(self.security, "Security")
        self.tabs.addTab(self.storage, "Storage && logs")
        self.tabs.addTab(_scroll(self.general), "General")
        root.addWidget(self.tabs, 1)

    def refresh(self) -> None:
        self.providers.refresh()
        self.security.refresh()
        self.storage.refresh()
        self.general.refresh()
