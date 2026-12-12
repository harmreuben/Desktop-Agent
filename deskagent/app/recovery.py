"""After DeskAgent restarts: show each task it was in the middle of, what was done and what was left, and let
you continue it or drop it. Nothing more happens to such a task until you choose."""

from __future__ import annotations

from PySide6.QtWidgets import QMessageBox, QWidget

from deskagent.bootstrap import AppContext


def ask_about_interrupted(ctx: AppContext, parent: QWidget | None, engine=None, ask=None) -> list[tuple[int, str]]:
    """Returns (task id, choice) pairs; choice is "continue", "discard" or "later". ``ask`` replaces the dialog
    in tests: it gets the summary text and returns one of those choices."""
    choices: list[tuple[int, str]] = []
    for task in ctx.tasks.interrupted():
        summary = ctx.tasks.recovery_summary(task.id)
        if ask is not None:
            choice = ask(summary)
        else:
            box = QMessageBox(parent)
            box.setWindowTitle("A task was interrupted")
            box.setIcon(QMessageBox.Icon.Question)
            box.setText(summary + "\n\nContinue it? It will first check what was already done, and it never "
                                  "repeats anything that sends, pays, deletes or submits.")
            go = box.addButton("Continue", QMessageBox.ButtonRole.AcceptRole)
            drop = box.addButton("Don't continue", QMessageBox.ButtonRole.DestructiveRole)
            box.addButton("Decide later", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            clicked = box.clickedButton()
            choice = "continue" if clicked is go else "discard" if clicked is drop else "later"
        if choice == "continue":
            from deskagent.orchestration import resume

            ctx.tasks.continue_interrupted(task.id, actor="desktop",
                                           resume=resume.load(ctx.settings.resolved_data_dir, task.id))
            if engine is not None and hasattr(engine, "wake"):
                engine.wake()
        elif choice == "discard":
            ctx.tasks.discard_interrupted(task.id, actor="desktop")
        choices.append((task.id, choice))
    return choices
