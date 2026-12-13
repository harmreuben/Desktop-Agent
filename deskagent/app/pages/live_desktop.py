"""Live Desktop: what the agent sees, who controls the mouse and keyboard, and the stop button."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from deskagent.app.widgets import Card, StatusLabel, hint, page_header
from deskagent.bootstrap import AppContext
from deskagent.computer.hotkey import DEFAULT_COMBO, HOTKEY_KEY, parse_hotkey


def to_pixmap(image) -> QPixmap:
    rgb = image.convert("RGB")
    data = rgb.tobytes("raw", "RGB")
    qimage = QImage(data, rgb.width, rgb.height, rgb.width * 3, QImage.Format.Format_RGB888)
    return QPixmap.fromImage(qimage.copy())


class LiveDesktopPage(QWidget):
    auto_refresh = True

    def __init__(self, ctx: AppContext, engine, desktop) -> None:
        super().__init__()
        self.ctx = ctx
        self.engine = engine
        self.desktop = desktop

        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(12)
        try:
            label = parse_hotkey(str(ctx.preferences.get(HOTKEY_KEY) or DEFAULT_COMBO))[2]
        except ValueError:
            label = parse_hotkey(DEFAULT_COMBO)[2]
        root.addWidget(page_header("Live desktop", "What DeskAgent is doing right now, who has the mouse and "
                                   f"keyboard, and what it sees. Press {label} anywhere to stop it instantly."))

        status = Card("Control")
        self.control_status = StatusLabel()
        status.body.addWidget(self.control_status)
        self.fields: dict[str, QLabel] = {}
        for key, title in (("task", "Task"), ("step", "Doing now"), ("window", "Active window"),
                           ("cursor", "Cursor"), ("target", "Last target"), ("screen", "Screen"),
                           ("ai", "AI")):
            row = QHBoxLayout()
            name = QLabel(title)
            name.setObjectName("muted")
            name.setMinimumWidth(110)
            value = QLabel("—")
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            row.addWidget(name)
            row.addWidget(value, 1)
            status.body.addLayout(row)
            self.fields[key] = value
        buttons = QHBoxLayout()
        self.take_btn = QPushButton("Take control")
        self.take_btn.setToolTip("Stop typing and clicking now; the task keeps its place until you give it back")
        self.take_btn.clicked.connect(self.take_control)
        self.give_btn = QPushButton("Give back control")
        self.give_btn.setObjectName("primary")
        self.give_btn.clicked.connect(self.give_back)
        buttons.addWidget(self.take_btn)
        buttons.addWidget(self.give_btn)
        self.demo_btn = QPushButton("Run the demo (no AI)")
        self.demo_btn.setToolTip("About 2 minutes: File Explorer opens and closes, a note is typed in Notepad and "
                                 "saved. Tests only the mouse and keyboard.")
        self.demo_btn.clicked.connect(self.run_demo)
        buttons.addWidget(self.demo_btn)
        self.selftest_btn = QPushButton("Run the self-test")
        self.selftest_btn.setToolTip("About 5 minutes, no AI: Notepad (type, then replace), VS Code, the terminal and "
                                     "Excel are each checked on this PC and reported one by one.")
        self.selftest_btn.clicked.connect(self.run_selftest)
        buttons.addWidget(self.selftest_btn)
        buttons.addStretch()
        status.body.addLayout(buttons)
        self.active_window = self.fields["window"]
        root.addWidget(status)

        preview = Card("Screen")
        bar = QHBoxLayout()
        self.capture_btn = QPushButton("Capture now")
        self.capture_btn.clicked.connect(self.capture)
        self.auto = QCheckBox("Update every few seconds while this page is open")
        bar.addWidget(self.capture_btn)
        bar.addWidget(self.auto)
        bar.addStretch()
        preview.body.addLayout(bar)
        self.image = QLabel("No capture yet.")
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image.setMinimumHeight(260)
        self.image.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.image.setAccessibleName("Screen preview")
        preview.body.addWidget(self.image, 1)
        preview.body.addWidget(hint("Captures stay in memory on this page; they are not saved unless a task "
                                    "takes a screenshot."))
        root.addWidget(preview, 1)

        if desktop is None:
            self.capture_btn.setEnabled(False)
            self.auto.setEnabled(False)
            self.image.setText("Desktop control needs Windows.")
        self.refresh()

    def refresh(self) -> None:
        lock = self.ctx.desktop_lock
        if lock.emergency_stopped:
            self.control_status.set_status("Emergency stop is ON: the agent cannot use the mouse or keyboard. "
                                           "Use “Resume control” in the sidebar when ready.", "danger")
        elif self.engine is not None and getattr(self.engine, "paused", False):
            self.control_status.set_status(f"Paused ({self.engine.pause_reason}): the agent waits for you. "
                                           "Click “Resume agent” in the sidebar.", "warning")
        elif lock.owner:
            self.control_status.set_status(f"Mouse and keyboard in use by {lock.owner.replace(':', ' ')}", "warning")
        else:
            self.control_status.set_status("Mouse and keyboard free: you are in control", "success")
        self._fill_fields()
        if self.desktop is not None:
            if self.auto.isChecked() and self.isVisible():
                self.capture()

    def _fill_fields(self) -> None:
        engine = self.engine
        taken = engine is not None and getattr(engine, "pause_reason", None) == getattr(engine, "TAKEN_REASON", "")
        self.take_btn.setEnabled(engine is not None and not taken)
        self.give_btn.setEnabled(engine is not None and bool(getattr(engine, "paused", False)))
        task_id = getattr(engine, "current_task", None) if engine is not None else None
        if task_id is not None:
            try:
                task = self.ctx.tasks.get(task_id)
                self.fields["task"].setText(f"#{task.id} {task.title} · {task.status.value}"
                                            f"{' · on screen' if task.on_screen else ''}")
            except Exception:  # noqa: BLE001
                self.fields["task"].setText(f"#{task_id}")
            self.fields["step"].setText(getattr(engine, "current_step", None) or "planning…")
        else:
            self.fields["task"].setText("No task running")
            self.fields["step"].setText("—")
        if self.desktop is None:
            for key in ("window", "cursor", "target", "screen"):
                self.fields[key].setText("Desktop control needs Windows.")
        else:
            try:
                window = self.desktop.active_window()
                self.fields["window"].setText(window.describe() if window else "No active window")
                x, y = self.desktop.cursor()
                self.fields["cursor"].setText(f"({x}, {y})")
                monitors = self.desktop.monitors()
                self.fields["screen"].setText("; ".join(
                    f"{'main ' if m.primary else ''}{m.rect[2] - m.rect[0]}×{m.rect[3] - m.rect[1]} at "
                    f"({m.rect[0]}, {m.rect[1]})" for m in monitors) or "—")
            except Exception as exc:  # e.g. screen locked
                self.fields["window"].setText(f"unavailable ({exc.__class__.__name__})")
            activity = getattr(engine, "activity", None) if engine is not None else None
            last = getattr(activity, "last_cursor", None)
            acting = bool(getattr(activity, "acting", False)) if activity is not None else False
            self.fields["target"].setText(f"({last[0]}, {last[1]}){' · moving now' if acting else ''}"
                                          if last else "—")
        try:
            from deskagent.ai.factory import backup_providers, usage_lines
            from deskagent.database.providers_repository import ProviderRepository

            provider = ProviderRepository(self.ctx.db).default()
            chain = " → ".join(p.name for p in backup_providers(self.ctx))
            usage = "; ".join(usage_lines(self.ctx))
            self.fields["ai"].setText((f"{provider.name} · {provider.default_model}" if provider else "not set up")
                                      + (f" (backups: {chain})" if chain else "") + (f" — {usage}" if usage else ""))
        except Exception:  # noqa: BLE001
            self.fields["ai"].setText("—")

    def run_demo(self) -> None:
        from deskagent.ai.demo import demo_instruction

        task = self.ctx.tasks.create_task(demo_instruction(), "desktop", title="DeskAgent demo (no AI)",
                                          on_screen=True)
        if self.engine is not None and hasattr(self.engine, "wake"):
            self.engine.wake()
        self.control_status.set_status(f"Demo queued as task #{task.id}: hands off the mouse for 2 minutes.",
                                       "success")

    def run_selftest(self) -> None:
        from deskagent.ai.selftest import selftest_instruction

        task = self.ctx.tasks.create_task(selftest_instruction(), "desktop", title="DeskAgent self-test (no AI)",
                                          on_screen=True)
        if self.engine is not None and hasattr(self.engine, "wake"):
            self.engine.wake()
        self.control_status.set_status(f"Self-test queued as task #{task.id}: hands off for about 5 minutes.",
                                       "success")

    def take_control(self) -> None:
        if self.engine is not None:
            self.engine.take_control(actor="desktop")
        self.refresh()

    def give_back(self) -> None:
        if self.engine is not None:
            if getattr(self.engine, "emergency_stopped", False):
                self.control_status.set_status("Emergency stop is on: use “Resume control” in the sidebar first.",
                                               "danger")
                return
            self.engine.give_back_control(actor="desktop")
        self.refresh()

    def capture(self) -> None:
        if self.desktop is None:
            return
        try:
            shot = self.desktop.screenshot()
        except Exception as exc:
            self.image.setText(f"Could not capture the screen: {exc}")
            return
        pixmap = to_pixmap(shot)
        target = self.image.size()
        self.image.setPixmap(pixmap.scaled(max(target.width(), 320), max(target.height(), 200),
                                           Qt.AspectRatioMode.KeepAspectRatio,
                                           Qt.TransformationMode.SmoothTransformation))
