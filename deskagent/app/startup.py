"""'Start DeskAgent when I sign in' — a launcher in the Windows Startup folder.

No registry changes and no admin rights: just a small .cmd file in the
user's own Startup folder, which the user can see and delete.
"""

from __future__ import annotations

import os
import platform
import sys
from pathlib import Path

LAUNCHER_NAME = "DeskAgent.cmd"
INSTALLER_LINK = "DeskAgent.lnk"   # created by the installer's "Start with Windows" option


def default_startup_dir() -> Path | None:
    if platform.system() != "Windows" or not os.environ.get("APPDATA"):
        return None
    return Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def windowless_python() -> Path:
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    return pythonw if pythonw.exists() else exe


def is_enabled(startup_dir: Path | None) -> bool:
    return startup_dir is not None and any((startup_dir / n).exists() for n in (LAUNCHER_NAME, INSTALLER_LINK))


def enable(startup_dir: Path, root: Path | None = None, python: Path | None = None) -> Path:
    root = root or project_root()
    python = python or windowless_python()
    startup_dir.mkdir(parents=True, exist_ok=True)
    launcher = startup_dir / LAUNCHER_NAME
    if getattr(sys, "frozen", False):  # the installed app: start DeskAgent.exe itself
        exe = Path(sys.executable)
        body = f'@echo off\r\ncd /d "{exe.parent}"\r\nstart "" "{exe}"\r\n'
    else:
        body = f'@echo off\r\ncd /d "{root}"\r\nstart "" "{python}" -m deskagent app\r\n'
    launcher.write_text(body, encoding="utf-8")
    return launcher


def disable(startup_dir: Path) -> None:
    for name in (LAUNCHER_NAME, INSTALLER_LINK):
        launcher = startup_dir / name
        if launcher.exists():
            launcher.unlink()
