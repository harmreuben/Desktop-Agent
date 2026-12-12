"""Resume an interrupted job where it stopped (4.0).

While a task works, a small file in DeskAgent's data folder keeps its place: the time used, the one-line log of
every step and the open problems on the fix-later list. It is replaced after each step and removed when the task
ends normally. If DeskAgent stops in the middle (a crash, a shutdown, a power cut), that file is still there: when
you choose to continue, the new task gets the time that was LEFT (not the whole time again), knows what was done
and carries the same fix-later list.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

FOLDER = "resume"


def path_for(data_dir: Path, task_id: int) -> Path:
    return Path(data_dir) / FOLDER / f"task-{int(task_id)}.json"


def save(data_dir: Path, task_id: int, state: dict) -> None:
    target = path_for(data_dir, task_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, default=str), encoding="utf-8")
    os.replace(temporary, target)  # never half a file, even if the power goes now


def load(data_dir: Path, task_id: int) -> dict | None:
    try:
        return json.loads(path_for(data_dir, task_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def forget(data_dir: Path, task_id: int) -> None:
    try:
        path_for(data_dir, task_id).unlink(missing_ok=True)
    except OSError:
        pass


TIME_PHRASE = re.compile(r"\bfor\s+(\d+(?:\.\d+)?)\s*(minutes?|mins?|hours?|hrs?|h)\b"
                         r"(\s*(?:and\s+)?\d+\s*(?:minutes?|mins?|m)\b)?", re.IGNORECASE)


def continuation(instruction: str, state: dict | None, done: list[str]) -> str:
    """The instruction for the task that carries on: the time that is left, what was done, the original request."""
    original = TIME_PHRASE.sub(lambda m: f"({m.group(0)[4:].strip()} in all)", instruction)
    head = ""
    if state and state.get("asked"):
        left = max(5.0, float(state["asked"]) - float(state.get("minutes_used") or 0))
        head = f"Work for {left:.0f} minutes (the time left of the original job). "
    log = (state or {}).get("work_log") or [f"✓ {d}" for d in done]
    return (f"{head}Continue this task that was interrupted when DeskAgent closed. Look at the current state "
            "first (open windows, files), then finish what is left. Never repeat a step that sends, pays, deletes "
            f"or submits anything.\n\nThe original request:\n{original[:5000]}\n\nWork already done (✓ worked, "
            "✗ failed):\n" + "\n".join(log[-120:])[-6000:])
