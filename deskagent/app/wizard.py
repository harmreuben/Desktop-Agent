"""First-run setup wizard."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QLabel, QLineEdit, QVBoxLayout, QWidget, QWizard, QWizardPage,
)

from deskagent.app.setup_logic import SetupChoices, apply_setup, validate_bot_token, validate_pin
from deskagent.app.widgets import ACTOR, StatusLabel, hint
from deskagent.bootstrap import AppContext
from deskagent.database.providers_repository import PRESETS
from deskagent.database.telegram_repository import parse_telegram_id

SKIP = "__skip__"


def _password(placeholder: str, name: str) -> QLineEdit:
    field = QLineEdit()
    field.setEchoMode(QLineEdit.EchoMode.Password)
    field.setPlaceholderText(placeholder)
    field.setAccessibleName(name)
    return field


class WelcomePage(QWizardPage):
    def __init__(self) -> None:
        super().__init__()
        self.setTitle("Welcome to DeskAgent")
        self.setSubTitle("A few quick steps. Everything can be changed later in Settings.")
        layout = QVBoxLayout(self)
        for text in (
            "1.  Choose the AI service the agent thinks with.",
            "2.  Optionally connect Telegram so you can send it work from your phone.",
            "3.  Set an approval PIN for risky actions.",
            "",
            "Keys and tokens are stored in Windows Credential Manager, never in files or logs. "
            "The agent always asks before deleting, overwriting, sending, paying or changing "
            "security settings.",
        ):
            label = QLabel(text)
            label.setWordWrap(True)
            layout.addWidget(label)
        layout.addStretch()


class ProviderPage(QWizardPage):
    def __init__(self) -> None:
        super().__init__()
        self.setTitle("AI provider")
        self.setSubTitle("OpenRouter gives you many models (OpenAI, Claude, Gemini, Llama…) "
                         "with one key from openrouter.ai/keys.")
        form = QFormLayout(self)
        self.preset = QComboBox()
        for name in PRESETS:
            self.preset.addItem(name, name)
        self.preset.addItem("Skip for now", SKIP)
        self.preset.currentIndexChanged.connect(self._changed)
        self.model = QLineEdit()
        self.key = _password("Paste your API key", "API key")
        self.note = hint("")
        form.addRow("Provider", self.preset)
        form.addRow("Model", self.model)
        form.addRow("API key", self.key)
        form.addRow("", self.note)
        self._changed()

    def _changed(self) -> None:
        name = self.preset.currentData()
        skip = name == SKIP
        self.model.setEnabled(not skip)
        self.key.setEnabled(not skip)
        if skip:
            self.note.setText("You can add a provider later in Settings → AI providers.")
            return
        preset = PRESETS[name]
        self.model.setPlaceholderText(preset.model_hint)
        self.note.setText("" if preset.needs_key else
                          "Local servers usually need no key. Make sure the server is running.")


class TelegramSetupPage(QWizardPage):
    def __init__(self) -> None:
        super().__init__()
        self.setTitle("Telegram (optional)")
        self.setSubTitle("Leave these empty to set up Telegram later.")
        layout = QVBoxLayout(self)
        layout.addWidget(hint("Bot token: message @BotFather on Telegram, send /newbot and copy the token. "
                              "Your ID: message @userinfobot and copy the number it replies with."))
        form = QFormLayout()
        self.token = _password("123456789:AA…", "Telegram bot token")
        self.user_id = QLineEdit()
        self.user_id.setPlaceholderText("Your numeric Telegram ID")
        self.name = QLineEdit()
        self.name.setPlaceholderText("Optional, e.g. My phone")
        form.addRow("Bot token", self.token)
        form.addRow("Your Telegram ID", self.user_id)
        form.addRow("Name", self.name)
        layout.addLayout(form)
        self.error = StatusLabel()
        layout.addWidget(self.error)
        layout.addStretch()

    def validatePage(self) -> bool:  # noqa: N802 (Qt name)
        try:
            if self.token.text().strip():
                validate_bot_token(self.token.text())
            if self.user_id.text().strip():
                parse_telegram_id(self.user_id.text())
        except ValueError as exc:
            self.error.set_status(str(exc), "danger")
            return False
        self.error.set_status("")
        return True


class SecuritySetupPage(QWizardPage):
    def __init__(self) -> None:
        super().__init__()
        self.setTitle("Approval PIN")
        self.setSubTitle("Recommended if you use Telegram: risky actions approved from your phone "
                         "will also need this PIN.")
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.pin = _password("4–8 digits (optional)", "Approval PIN")
        self.pin.setMaxLength(8)
        form.addRow("PIN", self.pin)
        layout.addLayout(form)
        self.error = StatusLabel()
        layout.addWidget(self.error)
        layout.addStretch()

    def validatePage(self) -> bool:  # noqa: N802
        if self.pin.text().strip():
            try:
                validate_pin(self.pin.text())
            except ValueError as exc:
                self.error.set_status(str(exc), "danger")
                return False
        self.error.set_status("")
        return True


class SetupWizard(QWizard):
    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.saved: list[str] = []
        self.setWindowTitle("DeskAgent setup")
        self.setWizardStyle(QWizard.WizardStyle.ModernStyle)
        self.setMinimumSize(620, 460)
        self.welcome = WelcomePage()
        self.provider = ProviderPage()
        self.telegram = TelegramSetupPage()
        self.security = SecuritySetupPage()
        for page in (self.welcome, self.provider, self.telegram, self.security):
            self.addPage(page)
        self.setButtonText(QWizard.WizardButton.FinishButton, "Finish setup")
        if ctx.secrets is None:
            for field in (self.provider.key, self.telegram.token, self.security.pin):
                field.setEnabled(False)
                field.setPlaceholderText("Credential Manager unavailable")

    def choices(self) -> SetupChoices:
        preset = self.provider.preset.currentData()
        return SetupChoices(
            provider_preset=None if preset == SKIP else preset,
            provider_model=self.provider.model.text(),
            api_key=self.provider.key.text(),
            telegram_token=self.telegram.token.text(),
            telegram_user_id=self.telegram.user_id.text(),
            telegram_name=self.telegram.name.text(),
            approval_pin=self.security.pin.text(),
        )

    def accept(self) -> None:
        try:
            self.saved = apply_setup(self.ctx, self.choices(), ACTOR)
        except ValueError as exc:
            self.security.error.set_status(str(exc), "danger")
            return
        super().accept()
