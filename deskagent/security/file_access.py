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


@dataclass
class FileAccessPolicy:
    read_roots: list[Path]
    write_roots: list[Path]
    blocked: list[Path] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.read_roots = [p.resolve(strict=False) for p in self.read_roots]
        self.write_roots = [p.resolve(strict=False) for p in self.write_roots]
        self.blocked = [p.resolve(strict=False) for p in self.blocked]

    def _check(self, path: Path, roots: list[Path], verb: str) -> Path:
        if any(_inside(path, b) for b in self.blocked):
            raise PermissionDenied(f"DeskAgent is not allowed to {verb} {path} (protected folder).")
        if not any(_inside(path, r) for r in roots):
            allowed = ", ".join(str(r) for r in roots)
            raise PermissionDenied(f"DeskAgent may only {verb} inside: {allowed}. Refused: {path}")
        return path

    def check_read(self, path: Path) -> Path:
        return self._check(path.resolve(strict=False), self.read_roots + self.write_roots, "read")

    def check_write(self, path: Path) -> Path:
        return self._check(path.resolve(strict=False), self.write_roots, "write to")


def default_policy(home: Path, workspace: Path, data_dir: Path) -> FileAccessPolicy:
    """Read anywhere in your user folder; write only in the DeskAgent workspace.
    AppData (browser profiles, saved passwords), .ssh and DeskAgent's own data are off-limits."""
    return FileAccessPolicy(
        read_roots=[home],
        write_roots=[workspace],
        blocked=[home / "AppData", home / ".ssh", home / ".gnupg", data_dir],
    )
