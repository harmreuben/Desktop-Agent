"""Looking at and changing project files. Every change backs the old file up first."""

from __future__ import annotations

import fnmatch
import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from deskagent.coding.roots import SKIP_DIRS, CodeRoots, is_secret_file
from deskagent.coding.runner import venv_python
from deskagent.core.errors import PermissionDenied

MAX_READ_BYTES = 1_000_000
MAX_WRITE_CHARS = 400_000
DEFAULT_READ_LINES = 400


@dataclass
class CodeSpace:
    """Everything the coding tools need, created once by the engine."""

    roots: CodeRoots
    backups: Path            # <workspace>\.backups\code
    servers_dir: Path        # <data>\servers (dev server logs)
    redact: object = None    # callable(text) -> text
    servers: object = None   # DevServers, created lazily
    seen: dict = field(default_factory=dict)  # task token id -> files read in that task

    def mark_read(self, token, path: Path) -> None:
        self.seen.setdefault(id(token), set()).add(path.resolve())

    def was_read(self, token, path: Path) -> bool:
        return path.resolve() in self.seen.get(id(token), set())

    def dev_servers(self):
        if self.servers is None:
            from deskagent.coding.servers import DevServers

            self.servers = DevServers(self.servers_dir)
        return self.servers


def walk(project: Path, subdir: Path | None = None):
    """Yields project files, skipping tool-managed folders."""
    start = subdir or project
    for current, dirs, files in os.walk(start):
        dirs[:] = sorted(d for d in dirs if d.lower() not in SKIP_DIRS and not d.startswith(".") or d == ".github")
        for name in sorted(files):
            yield Path(current) / name


def detect_kind(project: Path) -> list[str]:
    kinds = []
    if any((project / n).exists() for n in ("pyproject.toml", "requirements.txt", "setup.py", "setup.cfg")) or \
            any(project.glob("*.py")):
        kinds.append("python")
    if (project / "package.json").exists():
        kinds.append("node")
    if (project / "index.html").exists() and "node" not in kinds:
        kinds.append("static website")
    return kinds or ["unknown"]


def inspect(project: Path) -> dict:
    files = list(walk(project))
    top = sorted(p.name + ("/" if p.is_dir() else "") for p in project.iterdir()
                 if p.name.lower() not in SKIP_DIRS or p.name in (".git", ".venv"))
    scripts = {}
    if (project / "package.json").exists():
        try:
            scripts = json.loads((project / "package.json").read_text(encoding="utf-8")).get("scripts", {})
        except (ValueError, OSError):
            scripts = {}
    readme = next((project / n for n in ("README.md", "README.txt", "README") if (project / n).exists()), None)
    return {
        "name": project.name, "path": str(project), "kinds": detect_kind(project), "file_count": len(files),
        "top_level": top[:60], "git": (project / ".git").is_dir(), "venv": venv_python(project) is not None,
        "tests": (project / "tests").is_dir() or (project / "test").is_dir() or "test" in scripts,
        "npm_scripts": scripts,
        "readme": readme.read_text(encoding="utf-8", errors="replace")[:1500] if readme else "",
    }


def list_files(project: Path, subdir: str = "", pattern: str = "*", limit: int = 300) -> tuple[list[str], int]:
    base = project
    if subdir:
        base = (project / subdir).resolve()
        if project not in base.parents and base != project:
            raise PermissionDenied(f"{subdir} is outside the project.")
    found = []
    for path in walk(project, base):
        rel = path.relative_to(project).as_posix()
        if fnmatch.fnmatch(path.name, pattern) or fnmatch.fnmatch(rel, pattern):
            found.append(rel + ("  (hidden: may hold secrets)" if is_secret_file(path) else ""))
    return found[:limit], len(found)


def _text(path: Path) -> str:
    if not path.is_file():
        raise PermissionDenied(f"{path.name} does not exist.")
    if path.stat().st_size > MAX_READ_BYTES:
        raise PermissionDenied(f"{path.name} is larger than 1 MB; read a smaller file or search it instead.")
    raw = path.read_bytes()
    if b"\0" in raw[:8000]:
        raise PermissionDenied(f"{path.name} is a binary file.")
    return raw.decode("utf-8", errors="replace")


def read_file(path: Path, start: int = 1, end: int | None = None) -> tuple[str, int]:
    lines = _text(path).splitlines()
    start = max(1, start)
    end = min(len(lines), end if end else start + DEFAULT_READ_LINES - 1)
    width = len(str(end))
    shown = "\n".join(f"{n:>{width}}| {lines[n - 1]}" for n in range(start, end + 1))
    return shown, len(lines)


def search(project: Path, text: str, *, regex: bool = False, pattern: str = "*", limit: int = 100) -> list[str]:
    if not text:
        raise PermissionDenied("Give the text to search for.")
    matcher = re.compile(text if regex else re.escape(text), re.IGNORECASE)
    hits = []
    for path in walk(project):
        if is_secret_file(path) or not fnmatch.fnmatch(path.name, pattern):
            continue
        try:
            content = _text(path)
        except PermissionDenied:
            continue
        for n, line in enumerate(content.splitlines(), start=1):
            if matcher.search(line):
                hits.append(f"{path.relative_to(project).as_posix()}:{n}: {line.strip()[:200]}")
                if len(hits) >= limit:
                    return hits
    return hits


def test_folders(project: Path) -> list[str]:
    """Where pytest looks for tests ([tool.pytest.ini_options] testpaths), or [] when anywhere."""
    import tomllib

    for name in ("pyproject.toml",):
        path = project / name
        if path.is_file():
            try:
                data = tomllib.loads(path.read_text(encoding="utf-8"))
            except (tomllib.TOMLDecodeError, OSError):
                return []
            paths = data.get("tool", {}).get("pytest", {}).get("ini_options", {}).get("testpaths", [])
            return [p.strip("/\\") for p in paths] if isinstance(paths, list) else []
    return []


def misplaced_test(project: Path, path: Path) -> str | None:
    """A warning when a Python test file is outside the folders pytest searches."""
    name = path.name
    if not (name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))):
        return None
    folders = test_folders(project)
    rel = path.relative_to(project).as_posix()
    if folders and not any(rel == f or rel.startswith(f + "/") for f in folders):
        return (f"WARNING: pytest only looks in {', '.join(folders)}/ (pyproject.toml testpaths), so {rel} will "
                f"NOT run. Write it under {folders[0]}/ instead.")
    return None


def backup(space: CodeSpace, project: Path, path: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    rel = path.relative_to(project).as_posix().replace("/", "__")
    target = space.backups / project.name / f"{stamp}-{rel}"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(path.read_bytes())
    return target


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".deskagent-tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as handle:
        handle.write(content)
    os.replace(tmp, path)


def write_file(space: CodeSpace, project: Path, path: Path, content: str, overwrite: bool) -> Path | None:
    """Creates (or, with overwrite, replaces) a file. Returns the backup of the old file, if any."""
    if len(content) > MAX_WRITE_CHARS:
        raise PermissionDenied("That file is too large to write in one step.")
    saved = None
    if path.exists():
        if not overwrite:
            raise PermissionDenied(f"{path.relative_to(project).as_posix()} already exists. Use code.edit_file "
                                   "to change part of it, or set overwrite to true to replace it.")
        _text(path)  # refuse replacing binaries
        saved = backup(space, project, path)
    _write(path, content)
    return saved


def edit_file(space: CodeSpace, project: Path, path: Path, old: str, new: str) -> tuple[Path, int]:
    """Replaces one exact, unique piece of text. Returns (backup, line number of the change)."""
    content = _text(path)
    if not old:
        raise PermissionDenied("old_text is empty; copy the exact text to replace from code.read_file.")
    count = content.count(old)
    if count == 0:
        # common cause: Windows line endings in the file
        if "\r\n" in content and content.count(old.replace("\n", "\r\n")) == 1:
            old, new, count = old.replace("\n", "\r\n"), new.replace("\n", "\r\n"), 1
        else:
            raise PermissionDenied(f"The text to replace was not found in {path.name}. Read the file again and "
                                   "copy it exactly (spaces and indentation included).")
    if count > 1:
        raise PermissionDenied(f"The text to replace appears {count} times in {path.name}; include more "
                               "surrounding lines so it is unique.")
    line = content[:content.index(old)].count("\n") + 1
    saved = backup(space, project, path)
    _write(path, content.replace(old, new, 1))
    return saved, line
