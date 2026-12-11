"""Git checkpoints: a commit after each verified change, so any step can be undone later.

Secret files and tool folders are never added, even when the project has no .gitignore.
Commit messages carry no AI attribution.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from deskagent.coding.roots import NO_WRITE_DIRS, SECRET_PATTERNS
from deskagent.coding.runner import command_env, popen_flags
from deskagent.core.errors import EnvironmentProblem

EXCLUDES = [f":(exclude,glob)**/{d}/**" for d in sorted(NO_WRITE_DIRS)] + \
           [f":(exclude,glob)**/{p}" for p in SECRET_PATTERNS]
IDENTITY = ["-c", "user.name=DeskAgent", "-c", "user.email=deskagent@localhost"]


def available() -> bool:
    return shutil.which("git") is not None


CHANGING = {"init", "symbolic-ref", "add", "commit"}  # git commands that change the project


def _subcommand(args: tuple[str, ...]) -> str:
    skip = False
    for arg in args:
        if skip:
            skip = False
        elif arg == "-c":
            skip = True
        elif not arg.startswith("-"):
            return arg
    return ""


def git(project: Path, *args: str, check: bool = True, timeout: int = 60) -> str:
    exe = shutil.which("git")
    if exe is None:
        raise EnvironmentProblem("Git is not installed. Install it from https://git-scm.com and restart DeskAgent.")
    from deskagent.coding.runner import commands_visible, run_command

    if commands_visible() and _subcommand(args) in CHANGING:
        # Screen mode: a change to the project's history is typed into a terminal you can watch.
        result = run_command([exe, "-c", "core.quotepath=false", *args], project, timeout=timeout, checked=True)
        if check and result.exit_code != 0:
            raise EnvironmentProblem(f"git {' '.join(args[:2])} failed: {result.output[:500]}")
        return result.output.strip()
    flags = popen_flags()
    flags.pop("start_new_session", None)
    proc = subprocess.run([exe, "-c", "core.quotepath=false", *args], cwd=project, env=command_env(project),
                          stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, **flags)
    out = (proc.stdout + proc.stderr).decode("utf-8", errors="replace").strip()
    if check and proc.returncode != 0:
        raise EnvironmentProblem(f"git {' '.join(args[:2])} failed: {out[:500]}")
    return out


def is_repo(project: Path) -> bool:
    return (project / ".git").exists()


def ensure_repo(project: Path) -> bool:
    """Starts a repository if there is none. Returns True when one was created."""
    if is_repo(project):
        return False
    git(project, "init")
    git(project, "symbolic-ref", "HEAD", "refs/heads/main")
    return True


def _identity(project: Path) -> list[str]:
    has_email = git(project, "config", "user.email", check=False).strip()
    return [] if has_email and "@" in has_email else IDENTITY


def checkpoint(project: Path, message: str) -> str | None:
    """Commits all changes. Returns the commit hash, or None when nothing changed."""
    ensure_repo(project)
    git(project, "add", "-A", "--", ".", *EXCLUDES)
    staged = git(project, "diff", "--cached", "--name-only")
    if not staged:
        return None
    text = "DeskAgent: " + " ".join(message.split())[:200]
    git(project, *_identity(project), "-c", "commit.gpgsign=false", "commit", "-q", "--no-verify", "-m", text)
    return git(project, "rev-parse", "HEAD")


def commit_exists(project: Path, commit: str) -> bool:
    return git(project, "cat-file", "-t", commit, check=False).strip() == "commit"


def status(project: Path) -> str:
    if not is_repo(project):
        return "This project is not a Git repository yet (the first checkpoint will create one)."
    return git(project, "status", "--short", "--branch") or "Clean: no changes since the last commit."


def diff(project: Path, staged: bool = False, path: str = "") -> str:
    if not is_repo(project):
        return "This project is not a Git repository yet."
    args = ["diff", "--no-color", "--stat", "--patch"] + (["--cached"] if staged else [])
    args += ["--", path] if path else ["--", ".", *EXCLUDES]
    return git(project, *args) or "No changes."


def log(project: Path, count: int = 10) -> str:
    if not is_repo(project):
        return "No history yet."
    return git(project, "log", f"-{max(1, min(count, 50))}", "--date=short",
               "--pretty=format:%h %ad %s", check=False) or "No commits yet."
