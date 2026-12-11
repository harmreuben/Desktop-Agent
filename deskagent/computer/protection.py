"""Apps and buttons the desktop tools refuse to touch.

Terminals, system settings and password managers are never driven by mouse and
keyboard: a single wrong keystroke there can do real damage, and the coding
engine (Phase 7) gets its own safe terminal runner. Buttons and keys that
delete, send, pay or submit need your approval, which arrives in a later phase,
so until then they are refused.
"""

from __future__ import annotations

import re

from deskagent.core.errors import ApprovalRequired, PermissionDenied

PROTECTED_PROCESSES = frozenset({
    # terminals and shells
    "cmd.exe", "powershell.exe", "powershell_ise.exe", "pwsh.exe", "windowsterminal.exe",
    "conhost.exe", "openconsole.exe", "wsl.exe", "bash.exe", "mintty.exe",
    # system and security tools
    "regedit.exe", "mmc.exe", "taskmgr.exe", "msconfig.exe", "systemsettings.exe", "control.exe",
    "sechealthui.exe", "consent.exe", "credentialuibroker.exe", "lockapp.exe", "logonui.exe",
    "useraccountcontrolsettings.exe", "gpedit.msc", "secpol.msc",
    # password managers
    "keepass.exe", "keepassxc.exe", "1password.exe", "bitwarden.exe", "dashlane.exe",
    # DeskAgent itself, and Telegram (where approvals are answered: the agent must never answer its own)
    "python.exe", "pythonw.exe", "deskagent.exe", "deskagent-cli.exe", "telegram.exe", "ayugram.exe", "kotatogram.exe",
})
PROTECTED_TITLES = ("run", "windows security", "user account control", "credential manager")

# Clicking these (or pressing these keys) can delete, send, pay or submit.
_DANGEROUS_WORDS = re.compile(
    r"\b(delete|del|remove|erase|discard|don['’]?t save|do not save|uninstall|format|empty recycle|"
    r"send|submit|pay|purchase|buy|checkout|place order|transfer|confirm payment|sign out|log out|"
    r"shut ?down|restart|reset|permanently)\b",
    re.IGNORECASE,
)
BLOCKED_KEYS = frozenset({
    "delete", "del", "shift+delete", "shift+del", "alt+f4", "ctrl+alt+delete", "ctrl+alt+del",
    "ctrl+shift+esc", "win+r", "win+x", "win+l", "win+i", "ctrl+shift+delete",
    # terminals inside apps (VS Code's built-in terminal) stay off-limits, as terminals do
    "ctrl+`", "ctrl+shift+`", "ctrl+shift+c", "ctrl+'",
})


def check_window(process: str, title: str) -> None:
    proc = (process or "").lower()
    if proc in PROTECTED_PROCESSES:
        raise PermissionDenied(f"DeskAgent does not control {process} (terminals, system settings, "
                               "password managers and DeskAgent itself are off-limits).")
    t = (title or "").strip().lower()
    if t in PROTECTED_TITLES:
        raise PermissionDenied(f"DeskAgent does not control the “{title}” window.")


def check_control_name(name: str, *, approved: bool = False) -> None:
    if name and _DANGEROUS_WORDS.search(name) and not approved:
        word = _DANGEROUS_WORDS.search(name).group(0).lower()
        kind = "financial" if word in ("pay", "purchase", "buy", "checkout", "place order", "transfer",
                                       "confirm payment") else "destructive" if word in (
            "delete", "del", "remove", "erase", "uninstall", "format", "empty recycle", "permanently",
            "discard", "don't save", "do not save", "reset") else "external"
        raise ApprovalRequired(f"Clicking “{name}” could delete, send, pay or submit something, so it needs "
                               "your approval.", action_type=kind, summary=f"Click “{name}”")


def normalise_keys(keys: str) -> list[str]:
    """'Ctrl + S' → ['ctrl', 's']; refuses dangerous combinations."""
    aliases = {"control": "ctrl", "windows": "win", "escape": "esc", "return": "enter", "cmd": "win",
               "option": "alt", "pgup": "pageup", "pgdn": "pagedown"}
    parts = [aliases.get(p.strip().lower(), p.strip().lower()) for p in keys.split("+") if p.strip()]
    if not parts or len(parts) > 4:
        raise ValueError("Give keys like ctrl+s, enter or alt+tab.")
    if "+".join(parts) in BLOCKED_KEYS:
        raise PermissionDenied(f"The key combination {'+'.join(parts)} can delete or close things and "
                               "needs your approval, which arrives in a later phase.")
    return parts
