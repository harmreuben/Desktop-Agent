"""Human-Speed settings: profiles, three sliders, per-application overrides, auto-pause.

Changes apply to the agent's next action; no restart needed.
"""

from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QScrollArea, QSlider, QSpinBox, QVBoxLayout, QWidget,
)

from deskagent.app.widgets import (
    ACTOR, Card, ConfirmFn, StatusLabel, ask_confirm, fill_table, hint, make_table, page_header,
    selected_key,
)
from deskagent.bootstrap import AppContext
from deskagent.database.speed_repository import TYPING_MODES, SpeedRepository
from deskagent.humanspeed.params import SpeedParams

PAUSE_ON_INPUT_KEY = "speed.pause_on_user_input"


class _PreviewBridge(QObject):
    finished = Signal(str, str)

SLIDERS = [
    ("mouse", "Mouse smoothness", "How gently the pointer accelerates and slows down."),
    ("typing", "Typing variation", "How much the gap between key presses varies."),
    ("pause", "Pause intensity", "How long the agent waits for apps to settle between actions."),
]


class SpeedPage(QWidget):
    def __init__(self, ctx: AppContext, confirm: ConfirmFn = ask_confirm, desktop=None,
                 background: bool = True) -> None:
        super().__init__()
        self.ctx = ctx
        self.confirm = confirm
        self.repo = SpeedRepository(ctx.db)
        self.desktop = desktop
        self.background = background
        self._bridge = _PreviewBridge(self)
        self._bridge.finished.connect(self._preview_done)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll)
        content = QWidget()
        scroll.setWidget(content)
        root = QVBoxLayout(content)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(14)
        root.addWidget(page_header(
            "Human-Speed",
            "How quickly and smoothly the agent moves the mouse and types. The percentages are settings, "
            "not delays; the line under the sliders shows what they mean in practice. Changes apply to the "
            "next action. They exist for reliable, natural-feeling automation, not to get around website "
            "bot checks."))

        # Profile + sliders
        card = Card("Speed profile")
        row = QHBoxLayout()
        row.addWidget(QLabel("Profile"))
        self.profile_combo = QComboBox()
        for profile in self.repo.profiles():
            self.profile_combo.addItem(profile.display_name, profile.name)
        self.profile_combo.currentIndexChanged.connect(self._profile_chosen)
        row.addWidget(self.profile_combo)
        row.addStretch()
        card.body.addLayout(row)
        self.profile_desc = hint("")
        card.body.addWidget(self.profile_desc)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        self.sliders: dict[str, QSlider] = {}
        self.value_labels: dict[str, QLabel] = {}
        for i, (key, label, help_text) in enumerate(SLIDERS):
            name = QLabel(label)
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(0, 100)
            slider.setPageStep(5)
            slider.setAccessibleName(label)
            slider.valueChanged.connect(self._slider_moved)
            value = QLabel()
            value.setMinimumWidth(44)
            grid.addWidget(name, i * 2, 0)
            grid.addWidget(slider, i * 2, 1)
            grid.addWidget(value, i * 2, 2)
            grid.addWidget(hint(help_text), i * 2 + 1, 1)
            self.sliders[key] = slider
            self.value_labels[key] = value
        grid.setColumnStretch(1, 1)
        card.body.addLayout(grid)
        self.effect = QLabel()
        self.effect.setObjectName("muted")
        self.effect.setWordWrap(True)
        self.effect.setAccessibleName("What these settings mean")
        card.body.addWidget(self.effect)

        buttons = QHBoxLayout()
        self.save_btn = QPushButton("Save as Custom profile")
        self.save_btn.setObjectName("primary")
        self.save_btn.setEnabled(False)
        self.save_btn.clicked.connect(self.save_custom)
        buttons.addWidget(self.save_btn)
        self.try_btn = QPushButton("Try it")
        self.try_btn.setToolTip("Moves the mouse in a small square using the settings shown")
        self.try_btn.clicked.connect(self.try_it)
        self.try_btn.setEnabled(desktop is not None)
        if desktop is None:
            self.try_btn.setToolTip("Needs Windows desktop control")
        buttons.addWidget(self.try_btn)
        buttons.addStretch()
        card.body.addLayout(buttons)
        self.profile_msg = StatusLabel()
        card.body.addWidget(self.profile_msg)
        root.addWidget(card)

        takeover = Card("When you use the mouse or keyboard")
        self.pause_on_input = QCheckBox("Pause the agent automatically when I move the mouse or type "
                                        "while it is working")
        self.pause_on_input.setChecked(bool(ctx.preferences.get(PAUSE_ON_INPUT_KEY, True)))
        self.pause_on_input.toggled.connect(self._pause_toggled)
        takeover.body.addWidget(self.pause_on_input)
        takeover.body.addWidget(hint("Recommended. The agent stops where it is (nothing is cancelled) and waits "
                                     "until you click Resume in the sidebar."))
        root.addWidget(takeover)

        # Per-application overrides
        apps = Card("Application overrides")
        apps.body.addWidget(hint("Give specific programs their own speed, e.g. a slower profile "
                                 "for a heavy Excel workbook. Use the program's process name "
                                 "as shown in Task Manager → Details."))
        self.overrides = make_table(["Application", "Process", "Profile", "Typing", "Extra delay"], stretch=0)
        self.overrides.setMinimumHeight(150)
        apps.body.addWidget(self.overrides)

        form = QFormLayout()
        self.app_name = QLineEdit()
        self.app_name.setPlaceholderText("Microsoft Excel")
        self.process_name = QLineEdit()
        self.process_name.setPlaceholderText("EXCEL.EXE")
        self.app_profile = QComboBox()
        self.app_profile.addItem("Use the active profile", None)
        for profile in self.repo.profiles():
            self.app_profile.addItem(profile.display_name, profile.name)
        self.typing_mode = QComboBox()
        labels = {"auto": "Automatic", "type": "Type each key", "clipboard": "Paste long text"}
        for mode in TYPING_MODES:
            self.typing_mode.addItem(labels[mode], mode)
        self.extra_delay = QSpinBox()
        self.extra_delay.setRange(0, 10_000)
        self.extra_delay.setSingleStep(50)
        self.extra_delay.setSuffix(" ms")
        form.addRow("Application name", self.app_name)
        form.addRow("Process name", self.process_name)
        form.addRow("Speed profile", self.app_profile)
        form.addRow("Typing", self.typing_mode)
        form.addRow("Extra delay", self.extra_delay)
        apps.body.addLayout(form)

        app_buttons = QHBoxLayout()
        add_btn = QPushButton("Add override")
        add_btn.setObjectName("primary")
        add_btn.clicked.connect(self.add_override)
        self.remove_btn = QPushButton("Remove selected")
        self.remove_btn.setObjectName("danger")
        self.remove_btn.clicked.connect(self.remove_override)
        app_buttons.addWidget(add_btn)
        app_buttons.addWidget(self.remove_btn)
        app_buttons.addStretch()
        apps.body.addLayout(app_buttons)
        self.app_msg = StatusLabel()
        apps.body.addWidget(self.app_msg)
        root.addWidget(apps)
        root.addStretch()
        self.refresh()

    # ───────────── profile ─────────────
    def refresh(self) -> None:
        active = self.repo.active()
        self._show_profile(active.name)
        self._load_overrides()

    def _show_profile(self, name: str) -> None:
        profile = self.repo.profile(name)
        self.profile_combo.blockSignals(True)
        self.profile_combo.setCurrentIndex(self.profile_combo.findData(name))
        self.profile_combo.blockSignals(False)
        for key, value in zip(("mouse", "typing", "pause"), profile.values):
            self.sliders[key].blockSignals(True)
            self.sliders[key].setValue(value)
            self.sliders[key].blockSignals(False)
            self.value_labels[key].setText(f"{value}%")
        self.profile_desc.setText(profile.description or "")
        self.save_btn.setEnabled(False)
        self._show_effect()

    def current_params(self) -> SpeedParams:
        return SpeedParams(*(self.sliders[k].value() for k in ("mouse", "typing", "pause")))

    def _show_effect(self) -> None:
        self.effect.setText(self.current_params().describe())

    def _profile_chosen(self) -> None:
        name = self.profile_combo.currentData()
        self.repo.set_active(name, ACTOR)
        self.ctx.audit.record("speed.profile", actor=ACTOR, source="desktop", target=name)
        self._show_profile(name)
        self.profile_msg.set_status(f"{self.profile_combo.currentText()} is now active.", "success")

    def _slider_moved(self) -> None:
        for key, slider in self.sliders.items():
            self.value_labels[key].setText(f"{slider.value()}%")
        self._show_effect()
        self.profile_combo.blockSignals(True)
        self.profile_combo.setCurrentIndex(self.profile_combo.findData("custom"))
        self.profile_combo.blockSignals(False)
        self.save_btn.setEnabled(True)
        self.profile_msg.set_status("Unsaved changes: save them as your Custom profile.", "warning")

    def save_custom(self) -> None:
        values = [self.sliders[k].value() for k in ("mouse", "typing", "pause")]
        self.repo.save_custom(*values, updated_by=ACTOR)
        self.ctx.audit.record("speed.custom_saved", actor=ACTOR, source="desktop",
                              details=dict(zip(("mouse", "typing", "pause"), values)))
        self._show_profile("custom")
        self.profile_msg.set_status("Custom profile saved and active.", "success")

    def _pause_toggled(self, checked: bool) -> None:
        self.ctx.preferences.set(PAUSE_ON_INPUT_KEY, checked, ACTOR)
        self.ctx.audit.record("speed.pause_on_input", actor=ACTOR, source="desktop", details={"enabled": checked})

    def try_it(self) -> None:
        """Move the mouse round a small square with the slider values shown (not saved)."""
        if self.desktop is None:
            return
        lock = self.ctx.desktop_lock
        if lock.emergency_stopped:
            self.profile_msg.set_status("Emergency stop is on. Resume control first.", "warning")
            return
        params = self.current_params()
        self.try_btn.setEnabled(False)
        self.profile_msg.set_status("Watch the mouse…", "neutral")

        def work() -> None:
            import random

            from deskagent.core.cancellation import CancellationToken
            from deskagent.humanspeed.motion import HumanInput

            try:
                with lock.hold("user:preview", timeout=2):
                    human = HumanInput(self.desktop, params, CancellationToken(), rng=random.Random())
                    x, y = self.desktop.cursor()
                    for dx, dy in ((220, 0), (220, 160), (0, 160), (0, 0)):
                        human.move(x + dx, y + dy)
                self._bridge.finished.emit(f"Done. {params.describe()}", "success")
            except Exception as exc:
                self._bridge.finished.emit(f"Could not run the preview: {exc}", "danger")

        if self.background:
            threading.Thread(target=work, name="deskagent-speed-preview", daemon=True).start()
        else:
            work()

    def _preview_done(self, message: str, tone: str) -> None:
        self.try_btn.setEnabled(self.desktop is not None)
        self.profile_msg.set_status(message, tone)

    # ───────────── overrides ─────────────
    def _load_overrides(self) -> None:
        names = {p.name: p.display_name for p in self.repo.profiles()}
        rows = self.repo.overrides()
        fill_table(self.overrides,
                   [[o.app_name, o.process_name, names.get(o.speed_profile or "", "Active profile"),
                     o.typing_mode, f"{o.extra_delay_ms} ms"] for o in rows],
                   [o.id for o in rows])

    def add_override(self) -> None:
        try:
            self.repo.add_override(self.app_name.text(), self.process_name.text(),
                                   self.app_profile.currentData(), self.typing_mode.currentData(),
                                   self.extra_delay.value())
        except ValueError as exc:
            self.app_msg.set_status(str(exc), "danger")
            return
        self.ctx.audit.record("speed.override_add", actor=ACTOR, source="desktop",
                              target=self.process_name.text().strip().upper())
        self.app_msg.set_status(f"Override for {self.process_name.text().strip().upper()} added.",
                                "success")
        self.app_name.clear()
        self.process_name.clear()
        self.extra_delay.setValue(0)
        self._load_overrides()

    def remove_override(self) -> None:
        key = selected_key(self.overrides)
        if key is None:
            self.app_msg.set_status("Select an override in the table first.", "warning")
            return
        if not self.confirm(self, "Remove override", "Remove the selected application override?"):
            return
        self.repo.remove_override(int(key))
        self.ctx.audit.record("speed.override_remove", actor=ACTOR, source="desktop", target=str(key))
        self.app_msg.set_status("Override removed.", "success")
        self._load_overrides()
