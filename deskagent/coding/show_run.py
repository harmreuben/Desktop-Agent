"""Runs one already-checked command in its own console window so the user can watch it.

Started by DeskAgent as ``deskagent-cli show-run <log> <done> <seconds> -- <argv...>`` in a new console.
It prints what it runs, streams the output to the window and to <log>, then writes the exit code to <done>
and keeps the window open for <seconds> so the result can be read.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

TYPE_TIMEOUT = 300  # seconds to wait for the command to be typed


def _squash(text: str) -> str:
    return " ".join(text.split())


def _read_line(timeout: float) -> str | None:
    box: list[str] = []
    reader = threading.Thread(target=lambda: box.append(sys.stdin.readline()), daemon=True)
    reader.start()
    reader.join(timeout)
    return box[0] if box else None


def main(argv: list[str]) -> int:
    if "--" not in argv or len(argv) < 5:
        print("usage: show-run <log> <done> <seconds> -- <command...>")
        return 2
    split = argv.index("--")
    log_path, done_path, linger = Path(argv[0]), Path(argv[1]), float(argv[2])
    command = argv[split + 1:]
    expected = os.environ.pop("DESKAGENT_SHOWRUN_EXPECT", None)
    title = os.environ.pop("DESKAGENT_SHOWRUN_TITLE", None) or \
        f"DeskAgent: {' '.join(Path(command[0]).name.split()[:1] + command[1:])}"[:120]
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.kernel32.SetConsoleTitleW(title)
        except Exception:  # noqa: BLE001
            pass
    if expected is not None:
        # Like a terminal: show a prompt and wait for DeskAgent to type the command key by key. Only the exact
        # command DeskAgent checked may run; anything else typed here runs nothing.
        sys.stdout.write(f"DeskAgent terminal\n\nPS {Path.cwd()}> ")
        sys.stdout.flush()
        typed = _read_line(TYPE_TIMEOUT)
        if typed is None or _squash(typed) != _squash(expected):
            reason = "Nothing was typed." if typed is None else "That is not the command DeskAgent was asked to run."
            sys.stdout.write(f"\n{reason} Nothing was run.\n")
            sys.stdout.flush()
            log_path.write_text(reason, encoding="utf-8")
            done_path.write_text("126", encoding="utf-8")
            time.sleep(max(0.0, linger))
            return 126
    else:
        shown = " ".join([Path(command[0]).name, *command[1:]])
        sys.stdout.write(f"DeskAgent is running:  {shown}\nIn folder: {Path.cwd()}\n{'-' * 70}\n")
        sys.stdout.flush()
    code = 1
    env = dict(os.environ)
    if "DESKAGENT_SHOWRUN_PYTHONPATH" in env:  # undo the path DeskAgent needed to start this window
        original = env.pop("DESKAGENT_SHOWRUN_PYTHONPATH")
        if original:
            env["PYTHONPATH"] = original
        else:
            env.pop("PYTHONPATH", None)
    with open(log_path, "wb") as log:
        try:
            proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, env=env)
        except OSError as exc:
            message = f"Could not start {Path(command[0]).name}: {exc}\n"
            sys.stdout.write(message)
            log.write(message.encode())
        else:
            assert proc.stdout is not None
            for block in iter(lambda: proc.stdout.read1(4096), b""):
                log.write(block)
                log.flush()
                sys.stdout.write(block.decode("utf-8", errors="replace"))
                sys.stdout.flush()
            code = proc.wait()
    done_path.write_text(str(code), encoding="utf-8")
    sys.stdout.write(f"\n{'-' * 70}\nFinished (exit code {code}). This window closes in {int(linger)} seconds.\n")
    sys.stdout.flush()
    time.sleep(max(0.0, linger))
    return code
