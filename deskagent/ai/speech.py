"""Spoken reports (11.0): Windows reads a task's result aloud, on the PC's speakers or as a sound file for your phone.

Uses Windows' own voice (System.Speech, part of Windows), so no AI service and nothing online is involved. The
text is passed through a temporary file, never on the command line, so nothing in it can act as a command.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

from deskagent.core.errors import EnvironmentProblem

MAX_CHARS = 1200  # about a minute of speech
SPEAK_KEY = "telegram.speak"  # off | pc | phone | both

_SCRIPT = r"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$s.Rate = 0
$text = [IO.File]::ReadAllText($args[0], [Text.Encoding]::UTF8)
if ($args.Length -gt 1) { $s.SetOutputToWaveFile($args[1]) } else { $s.SetOutputToDefaultAudioDevice() }
$s.Speak($text)
$s.Dispose()
"""


def speakable(text: str) -> str:
    """Plain words: no emoji, links, file paths or long lists of numbers read out character by character."""
    text = re.sub(r"https?://\S+", "a link", text)
    text = re.sub(r"[A-Za-z]:\\[^\s]+", "a file", text)
    text = re.sub(r"[^\w\s.,;:!?'()%/-]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS].rsplit(" ", 1)[0] + ". The rest is in the written report."
    return text


def _run(text: str, wav: Path | None, runner=None) -> None:
    if sys.platform != "win32" and runner is None:
        raise EnvironmentProblem("Spoken reports use the Windows voice; this is not Windows.")
    words = speakable(text)
    if not words:
        return
    with tempfile.TemporaryDirectory(prefix="deskagent-speech-") as folder:
        source = Path(folder) / "text.txt"
        source.write_text(words, encoding="utf-8")
        script = Path(folder) / "speak.ps1"
        script.write_text(_SCRIPT, encoding="utf-8")
        command = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), str(source)]
        if wav is not None:
            command.append(str(wav))
        run = runner or (lambda cmd: subprocess.run(cmd, capture_output=True, timeout=180,
                                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)))
        result = run(command)
        if getattr(result, "returncode", 0) != 0:
            raise EnvironmentProblem("Windows could not speak the report (System.Speech is missing or blocked).")


def speak_on_pc(text: str, runner=None) -> None:
    """Read the text aloud on this PC's speakers."""
    _run(text, None, runner)


def speech_file(text: str, path: Path, runner=None) -> Path:
    """Save the text, spoken, as a .wav file (for Telegram)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    _run(text, path, runner)
    if not path.is_file() or path.stat().st_size == 0:
        raise EnvironmentProblem("Windows did not make the sound file.")
    return path
