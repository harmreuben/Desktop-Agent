"""Which folders the agent may read and write.

Paths are fully resolved (symlinks, '..') before checking, so tricks like
``Documents\\..\\AppData`` cannot escape the allowed folders.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from deskagent.core.errors import PermissionDenied


def resolve_user_path(raw: str, home: Path | None = None) -> Path:
    """Expands ~ and %VARS%; relative paths are taken from the home folder."""
    text = os.path.expandvars(os.path.expanduser((raw or "").strip().strip('"')))
    if not text:
        raise ValueError("A path is required.")
    path = Path(text)
    if not path.is_absolute():
        path = (home or Path.home()) / path
    return path.resolve(strict=False)


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


# Never read or written, wherever they are: other people's app data, keys, the Recycle Bin.
BLOCKED_PARTS = frozenset({"appdata", ".ssh", ".gnupg", ".aws", ".azure", ".kube", "$recycle.bin",
                           "system volume information"})
REACH_KEY = "files.reach"   # "machine" (3.0 default): the whole PC except system and secret folders; "home": 2.x rules


@dataclass
class FileAccessPolicy:
    read_roots: list[Path]
    write_roots: list[Path]
    blocked: list[Path] = field(default_factory=list)
    write_blocked: list[Path] = field(default_factory=list)  # readable, never written (Program Files, Windows)
    blocked_parts: frozenset[str] = frozenset()
    exempt: list[Path] = field(default_factory=list)  # e.g. the temp folder, which Windows keeps inside AppData

    def __post_init__(self) -> None:
        self.read_roots = [p.resolve(strict=False) for p in self.read_roots]
        self.write_roots = [p.resolve(strict=False) for p in self.write_roots]
        self.blocked = [p.resolve(strict=False) for p in self.blocked]
        self.write_blocked = [p.resolve(strict=False) for p in self.write_blocked]
        self.exempt = [p.resolve(strict=False) for p in self.exempt]

    def _is_blocked(self, path: Path) -> bool:
        exempt = [e for e in self.exempt if _inside(path, e)]
        for blocked in self.blocked:
            if _inside(path, blocked) and not any(_inside(e, blocked) and e != blocked for e in exempt):
                return True
        return bool({part.lower() for part in path.parts} & self.blocked_parts) and not exempt

    def _check(self, path: Path, roots: list[Path], verb: str) -> Path:
        if self._is_blocked(path):
            raise PermissionDenied(f"DeskAgent is not allowed to {verb} {path} (protected folder).")
        if verb != "read" and any(_inside(path, b) for b in self.write_blocked):
            raise PermissionDenied(f"DeskAgent does not change anything in {path} (a system or program folder).")
        if not any(_inside(path, r) for r in roots):
            allowed = ", ".join(str(r) for r in roots)
            raise PermissionDenied(f"DeskAgent may only {verb} inside: {allowed}. Refused: {path}")
        return path

    def check_read(self, path: Path) -> Path:
        return self._check(path.resolve(strict=False), self.read_roots + self.write_roots, "read")

    def check_write(self, path: Path) -> Path:
        return self._check(path.resolve(strict=False), self.write_roots, "write to")


def drive_roots() -> list[Path]:
    """Every drive on this PC (C:\\, D:\\ …); "/" elsewhere."""
    if os.name != "nt":
        return [Path("/")]
    import string

    return [Path(f"{letter}:\\") for letter in string.ascii_uppercase if Path(f"{letter}:\\").exists()]


def system_folders() -> tuple[list[Path], list[Path]]:
    """(never read or written, never written) for this PC."""
    if os.name == "nt":
        windows = Path(os.environ.get("SystemRoot") or r"C:\Windows")
        programs = [Path(os.environ.get(name) or fallback) for name, fallback in (
            ("ProgramFiles", r"C:\Program Files"), ("ProgramFiles(x86)", r"C:\Program Files (x86)"))]
        data = Path(os.environ.get("ProgramData") or r"C:\ProgramData")
        return [windows / "System32" / "config", data], [windows, *programs]
    return [Path(p) for p in ("/proc", "/sys", "/dev", "/boot", "/etc/shadow")], \
        [Path(p) for p in ("/bin", "/sbin", "/usr", "/lib", "/etc", "/var")]


def default_policy(home: Path, workspace: Path, data_dir: Path, reach: str = "home") -> FileAccessPolicy:
    """"home": read anywhere in your user folder, write only in the DeskAgent workspace.
    "machine" (3.0, what DeskAgent itself uses): read and write anywhere on the PC, except system folders, other
    apps' data (AppData), key folders (.ssh …) and DeskAgent's own data. Replacing or deleting a file still asks."""
    private = [home / "AppData", home / ".ssh", home / ".gnupg", data_dir]
    if reach == "machine":
        never, read_only = system_folders()
        import tempfile

        return FileAccessPolicy(read_roots=drive_roots(), write_roots=drive_roots(), blocked=private + never,
                                write_blocked=read_only, blocked_parts=BLOCKED_PARTS,
                                exempt=[Path(tempfile.gettempdir())])
    return FileAccessPolicy(read_roots=[home], write_roots=[workspace], blocked=private)
