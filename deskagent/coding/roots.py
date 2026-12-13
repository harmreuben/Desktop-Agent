"""Which folders the coding tools may work in, and which files inside them stay off limits.

Projects live in "code roots". The default root is <workspace>\\projects; the user can add
more folders in Settings. Drive roots, the home folder itself, system folders and
DeskAgent's own data folder can never be roots.
"""

from __future__ import annotations

import fnmatch
import os
import re
import sys
from pathlib import Path

from deskagent.core.errors import PermissionDenied

ROOTS_KEY = "coding.roots"

# Never shown to the AI: these usually hold passwords, keys or tokens.
SECRET_PATTERNS = (".env", ".env.*", "*.pem", "*.key", "*.pfx", "*.p12", "id_rsa*", "id_ed25519*", "id_ecdsa*",
                   "credentials.json", "secrets.json", "*.keystore", ".npmrc", ".pypirc", ".netrc")
# Never written by the AI (tools and Git manage these themselves).
NO_WRITE_DIRS = frozenset({".git", ".venv", "venv", "env", "node_modules", "__pycache__"})
# Skipped when listing and searching.
SKIP_DIRS = NO_WRITE_DIRS | {".pytest_cache", ".mypy_cache", ".ruff_cache", "dist", "build", ".idea", ".vscode",
                             ".next", "coverage", "htmlcov", ".tox"}
ANYWHERE_PARTS = frozenset({"$recycle.bin", "system volume information"})
HOME_PRIVATE = frozenset({"appdata", ".ssh", ".gnupg"})  # first folder below the home folder
WINDOWS_SYSTEM_DIRS = (("SystemRoot", r"C:\Windows"), ("ProgramFiles", r"C:\Program Files"),
                       ("ProgramFiles(x86)", r"C:\Program Files (x86)"), ("ProgramData", r"C:\ProgramData"))
POSIX_SYSTEM = ("/bin", "/boot", "/dev", "/etc", "/lib", "/proc", "/sbin", "/sys", "/usr", "/var")
PROJECT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


def is_secret_file(path: Path) -> bool:
    name = path.name.lower()
    if name in (".env.example", ".env.sample", ".env.template"):
        return False
    return any(fnmatch.fnmatch(name, pattern) for pattern in SECRET_PATTERNS)


def _inside(path: Path, parent: Path) -> bool:
    return path == parent or parent in path.parents


class CodeRoots:
    """Reads and changes the list of approved project folders (stored as a preference)."""

    def __init__(self, preferences, workspace: Path, data_dir: Path, home: Path | None = None,
                 anywhere: bool | None = None) -> None:
        self._prefs = preferences
        if anywhere is None:  # 3.0: a project may be any normal folder on the PC (files.reach = machine)
            reach = preferences.get("files.reach", "machine") if preferences is not None else "home"
            anywhere = reach == "machine"
        self.anywhere = anywhere
        self.workspace = workspace.resolve()
        self.default_root = (workspace / "projects").resolve()
        self.data_dir = data_dir.resolve()
        self.home = (home or Path.home()).resolve()

    # ── the list ──
    def roots(self) -> list[Path]:
        saved = self._prefs.get(ROOTS_KEY, None) if self._prefs is not None else None
        roots = [Path(p).resolve() for p in (saved or [])]
        if self.default_root not in roots:
            roots.insert(0, self.default_root)
        self.default_root.mkdir(parents=True, exist_ok=True)
        return roots

    def problem_with(self, folder: Path) -> str | None:
        """Why this folder cannot be a code root, or None when it can."""
        folder = folder.resolve()
        if not folder.is_dir():
            return f"{folder} is not an existing folder."
        if folder == Path(folder.anchor):
            return "A whole drive cannot be a project folder. Pick a folder inside it."
        if _inside(self.home, folder):
            return "Your home folder (or a folder above it) is too broad. Pick a folder such as Documents\\Code."
        if self._is_system(folder):
            return "System and app-data folders cannot be project folders."
        if _inside(folder, self.data_dir) or _inside(self.data_dir, folder):
            return "DeskAgent's own data folder cannot be a project folder."
        return None

    def _is_system(self, folder: Path) -> bool:
        if {part.lower() for part in folder.parts} & ANYWHERE_PARTS:
            return True
        if _inside(folder, self.home) and folder != self.home:
            if folder.relative_to(self.home).parts[0].lower() in HOME_PRIVATE:
                return True
        if sys.platform == "win32":
            for env, fallback in WINDOWS_SYSTEM_DIRS:
                system = Path(os.environ.get(env) or fallback)
                if _inside(folder, system) or folder.as_posix().lower().startswith(system.as_posix().lower() + "/") \
                        or folder.as_posix().lower() == system.as_posix().lower():
                    return True
            return False
        return any(folder.as_posix() == p or folder.as_posix().startswith(p + "/") for p in POSIX_SYSTEM)

    def add(self, folder: Path, updated_by: str = "user") -> Path:
        folder = folder.resolve()
        problem = self.problem_with(folder)
        if problem:
            raise PermissionDenied(problem)
        roots = [str(p) for p in self.roots() if p != self.default_root]
        if str(folder) not in roots and folder != self.default_root:
            roots.append(str(folder))
            self._prefs.set(ROOTS_KEY, roots, updated_by)
        return folder

    def remove(self, folder: Path, updated_by: str = "user") -> bool:
        folder = folder.resolve()
        roots = [str(p) for p in self.roots() if p != self.default_root]
        if str(folder) not in roots:
            return False
        roots.remove(str(folder))
        self._prefs.set(ROOTS_KEY, roots, updated_by)
        return True

    # ── resolving paths ──
    def project(self, raw: str) -> Path:
        """A project folder inside a code root. Plain names are looked up in each root."""
        text = (raw or "").strip().strip('"')
        if not text:
            raise PermissionDenied("Name the project folder.")
        candidate = Path(text).expanduser()
        if not candidate.is_absolute() and candidate.parts and self.workspace is not None and \
                candidate.parts[0].lower() == Path(self.workspace).name.lower() and len(candidate.parts) > 1:
            # "DeskAgent\nyumba-rentals" as written in a request means the folder inside the DeskAgent workspace
            # (task #82 looked for …\DeskAgent\projects\DeskAgent\nyumba-rentals)
            candidate = Path(*candidate.parts[1:])
        roots = self.roots()
        # Projects made on screen (File Explorer + VS Code) live directly in the workspace, next to "projects".
        places = roots + [w for w in (self.workspace,) if w not in roots and w != self.data_dir]
        if not candidate.is_absolute():
            matches = [(root / candidate).resolve() for root in places if (root / candidate).is_dir()]
            candidate = matches[0] if matches else (roots[0] / candidate).resolve()
        else:
            candidate = candidate.resolve()
        for root in ([] if candidate in roots else places):  # a code root itself (e.g. "projects") is not a project
            if candidate != root and _inside(candidate, root):
                if not candidate.is_dir():
                    looked = "; ".join(str(p) for p in places)
                    raise PermissionDenied(f"There is no project folder at {candidate} (looked in: {looked}). "
                                           "Use code.list_projects or code.create_project.")
                return candidate
        if self.anywhere and candidate.is_dir() and self.problem_with(candidate) is None:
            return candidate  # any normal folder on the PC (not a drive, your home folder, system or app data)
        listed = "; ".join(str(r) for r in places)
        raise PermissionDenied(f"{candidate} is not inside a project folder DeskAgent may use ({listed}). "
                               "Add the folder under Settings → Coding folders.")

    def file(self, project: Path, rel: str, *, write: bool = False) -> Path:
        """A file inside the project, with secret files and tool-managed folders refused."""
        text = (rel or "").strip().strip('"').replace("\\", "/")
        if not text:
            raise PermissionDenied("Name the file, relative to the project folder.")
        target = (project / text).resolve() if not Path(text).is_absolute() else Path(text).resolve()
        if not _inside(target, project) or target == project:
            raise PermissionDenied(f"{rel} is outside the project folder.")
        if is_secret_file(target):
            raise PermissionDenied(f"{target.name} may hold passwords or keys, so DeskAgent does not read or "
                                   "write it. Edit it yourself.")
        inner = target.relative_to(project).parts
        if write and set(p.lower() for p in inner[:-1]) & NO_WRITE_DIRS:
            raise PermissionDenied(f"{rel} is inside a folder managed by tools (.git, .venv, node_modules…); "
                                   "DeskAgent does not edit files there.")
        return target
