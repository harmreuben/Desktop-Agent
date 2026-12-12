"""Runs developer commands safely.

* The command is a list of words, never a shell string, so `&&`, pipes and redirects do nothing.
* Only known programs run: python, pip, pytest, node, npm, npx (some packages), git (safe subcommands).
* It always runs inside the project folder, with a time limit; when time runs out or the task is
  stopped, the whole process tree is killed.
* Output is shortened and passed through the redactor before anyone sees it.
"""

from __future__ import annotations

import contextvars
import os
import shutil
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from deskagent.core.cancellation import CancellationToken
from deskagent.core.errors import ApprovalRequired, EnvironmentProblem, PermissionDenied

DEFAULT_TIMEOUT = 120
MAX_TIMEOUT = 900
OUTPUT_HEAD = 2_000
OUTPUT_TAIL = 8_000

PYTHON_MODULES = frozenset({"pytest", "pip", "venv", "unittest", "http.server", "uvicorn", "flask", "django",
                            "black", "ruff", "mypy", "pyflakes", "compileall"})
GIT_SAFE = frozenset({"status", "log", "diff", "add", "commit", "init", "show", "rev-parse", "branch",
                      "checkout", "switch", "stash"})
NPM_SAFE = frozenset({"install", "i", "ci", "test", "t", "run", "run-script", "start", "init", "ls", "list",
                      "outdated", "audit", "--version", "-v"})
NPX_PACKAGES = frozenset({"create-vite", "vite", "eslint", "prettier", "tsc", "typescript", "jest", "vitest",
                          "serve", "http-server", "create-react-app"})
# Allowed only after the user says yes (each time).
GIT_WITH_APPROVAL = {"push": "external", "pull": "external", "fetch": "external", "clone": "external",
                     "reset": "destructive", "clean": "destructive", "restore": "destructive", "rm": "destructive",
                     "rebase": "destructive", "merge": "write", "revert": "write", "tag": "write",
                     "remote": "external", "cherry-pick": "write"}
CMD_METACHARACTERS = set('&|<>^%!"\n\r')  # dangerous when Windows passes arguments through cmd.exe


@dataclass(frozen=True)
class CommandResult:
    argv: list[str]
    exit_code: int | None
    output: str
    timed_out: bool
    cancelled: bool
    seconds: float

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out and not self.cancelled

    def describe(self) -> str:
        if self.timed_out:
            state = f"stopped after the time limit ({self.seconds:.0f}s)"
        elif self.cancelled:
            state = "stopped because the task was cancelled"
        else:
            state = f"exit code {self.exit_code} after {self.seconds:.1f}s"
        return f"$ {' '.join(self.argv)}\n[{state}]\n{self.output}".rstrip()


def base_python() -> str:
    """The Python used for projects without their own .venv.

    From source this is DeskAgent's own Python (python.exe even under pythonw.exe). The installed app is
    DeskAgent.exe, not Python, so it uses the Python installed on the PC (the py launcher first).
    """
    if getattr(sys, "frozen", False):
        for name in ("py", "python", "python3"):
            found = shutil.which(name)
            if found and "windowsapps" not in found.lower():  # skip the Microsoft Store placeholder
                return found
        raise EnvironmentProblem("Python projects need Python on this PC. Install Python 3.12 from "
                                 "python.org (tick 'Add python.exe to PATH') and try again.")
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and (exe.parent / "python.exe").is_file():
        return str(exe.parent / "python.exe")
    return str(exe)


def venv_python(project: Path) -> Path | None:
    for candidate in (project / ".venv" / "Scripts" / "python.exe", project / ".venv" / "bin" / "python",
                      project / "venv" / "Scripts" / "python.exe", project / "venv" / "bin" / "python"):
        if candidate.is_file():
            return candidate
    return None


def _no_inline_code(args: list[str], flags: tuple[str, ...], program: str) -> None:
    for arg in args:
        if arg in flags or any(arg.startswith(f) and len(f) == 2 and len(arg) > 2 for f in flags):
            raise PermissionDenied(f"{program} {arg} (inline code) is not allowed. Write the code to a file in "
                                   "the project and run that file.")


def _inside_project(project: Path, arg: str) -> None:
    """Any argument that looks like a path must stay inside the project (also /etc/x on Windows = C:\\etc\\x)."""
    if arg.startswith("-") or "://" in arg or arg.startswith("git+"):
        return
    looks_like_path = "/" in arg or "\\" in arg or arg.startswith("..") or (len(arg) > 1 and arg[1] == ":")
    if len(arg) > 1 and arg[1] == ":" and arg[0].isalpha():  # a drive letter: C:\\...
        if sys.platform != "win32":
            raise PermissionDenied(f"'{arg}' points outside the project folder.")
        resolved = Path(arg.split("::")[0]).resolve()
        if resolved != project and project not in resolved.parents:
            raise PermissionDenied(f"'{arg}' points outside the project folder.")
        return
    if looks_like_path:
        resolved = (project / arg.split("::")[0]).resolve()
        if resolved != project and project not in resolved.parents:
            raise PermissionDenied(f"'{arg}' points outside the project folder.")


def project_module(project: Path, name: str) -> bool:
    """True for a module or package that is part of the project itself (python -m shamba runs shamba/__main__.py):
    it is the project's own code, like python app.py. Task #10 was refused "python -m shamba"."""
    import re

    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*", name or ""):
        return False
    base = project.joinpath(*name.split("."))
    try:
        inside = base.resolve().is_relative_to(project.resolve())
    except OSError:
        return False
    return inside and ((base / "__main__.py").is_file() or base.with_suffix(".py").is_file())


def check_command(argv: list[str], project: Path, approved: bool = False) -> list[str]:
    """Checks a command and returns the exact argv that will run (programs resolved)."""
    if not argv or not all(isinstance(a, str) and a for a in argv):
        raise PermissionDenied("Give the command as a list of words, e.g. [\"python\", \"app.py\"].")
    if len(argv) == 1 and " " in argv[0].strip():
        argv = argv[0].split()  # forgive "python app.py" given as one word; still no shell
    program = Path(argv[0]).name.lower().removesuffix(".exe").removesuffix(".cmd")
    args = argv[1:]
    for arg in args:
        _inside_project(project, arg)
    py = venv_python(project)

    if program in ("python", "python3", "py"):
        _no_inline_code(args, ("-c",), "python")
        if args[:1] == ["-m"]:
            if len(args) >= 2 and project_module(project, args[1]):
                return [str(py or base_python()), *args]  # the project's own package, e.g. python -m shamba
            if len(args) < 2 or args[1] not in PYTHON_MODULES:
                raise PermissionDenied(f"python -m {args[1] if len(args) > 1 else ''} is not on the allowed list "
                                       f"({', '.join(sorted(PYTHON_MODULES))}).")
            if args[1] == "pip":
                return _pip(project, args[2:], py)
        return [str(py or base_python()), *args]
    if program in ("pip", "pip3"):
        return _pip(project, args, py)
    if program == "pytest":
        return [str(py or base_python()), "-m", "pytest", *args]
    if program == "node":
        _no_inline_code(args, ("-e", "-p", "--eval", "--print"), "node")
        return [_which("node"), *args]
    if program == "npm":
        if not args or args[0] not in NPM_SAFE:
            raise PermissionDenied(f"npm {args[0] if args else ''} is not allowed here. Allowed: "
                                   f"{', '.join(sorted(NPM_SAFE))}.")
        if any(a in ("-g", "--global", "--location=global") for a in args):
            raise PermissionDenied("Installing npm packages globally is not allowed; install them in the project.")
        return _cmd_safe([_which("npm"), *args])
    if program == "npx":
        names = [a for a in args if not a.startswith("-")]
        package = names[0].split("@")[0] if names and not names[0].startswith("@") else (names[0] if names else "")
        if package not in NPX_PACKAGES:
            raise PermissionDenied(f"npx {package} is not on the allowed list ({', '.join(sorted(NPX_PACKAGES))}).")
        return _cmd_safe([_which("npx"), *args])
    if program == "git":
        return [_which("git"), *_git_args(args, approved)]
    raise PermissionDenied(f"'{argv[0]}' is not an allowed program. Allowed: python, pip, pytest, node, npm, "
                           "npx, git.")


def _pip(project: Path, args: list[str], py: Path | None) -> list[str]:
    if not args or args[0] not in ("install", "list", "show", "freeze", "check", "--version"):
        raise PermissionDenied("Only pip install / list / show / freeze / check are allowed.")
    if py is None and args[0] == "install":
        raise PermissionDenied("This project has no virtual environment, so packages would be installed into "
                               "DeskAgent itself. Create one first with code.create_venv.")
    bad = {"--user", "--target", "-t", "--prefix", "--root", "--index-url", "-i", "--extra-index-url",
           "--trusted-host", "--break-system-packages"}
    if any(a.split("=")[0] in bad for a in args):
        raise PermissionDenied("That pip option is not allowed (packages go only into the project's .venv, "
                               "from the normal package index).")
    return [str(py or base_python()), "-m", "pip", *args]


def _git_args(args: list[str], approved: bool = False) -> list[str]:
    if not args or args[0].startswith("-"):
        raise PermissionDenied("Start with a git subcommand, e.g. git status. Options before it "
                               "(such as -c or --git-dir) are not allowed.")
    sub, rest = args[0], args[1:]
    if sub == "config" and any(a in ("--global", "--system") for a in rest):
        raise PermissionDenied("Changing Git's global settings is not allowed.")
    risky = GIT_WITH_APPROVAL.get(sub)
    if sub in ("branch", "checkout", "switch", "stash", "commit") and not _git_safe_form(sub, rest):
        risky = "destructive"
    if risky:
        if not approved:
            raise ApprovalRequired(f"git {' '.join(args)[:120]} can change history, discard work or talk to "
                                   "another computer, so it needs your approval.", action_type=risky,
                                   summary=f"Run git {' '.join(args)[:160]}")
        return args
    if sub not in GIT_SAFE:
        raise PermissionDenied(f"git {sub} is not available to DeskAgent. Allowed without asking: "
                               f"{', '.join(sorted(GIT_SAFE))}; with your approval: "
                               f"{', '.join(sorted(GIT_WITH_APPROVAL))}.")
    return args


def _git_safe_form(sub: str, rest: list[str]) -> bool:
    if sub == "branch":
        return not any(a in ("-d", "-D", "--delete", "-m", "-M", "--move", "-f", "--force") for a in rest)
    if sub == "checkout":
        return bool(rest) and rest[0] == "-b"
    if sub == "switch":
        return bool(rest) and rest[0] in ("-c", "--create")
    if sub == "stash":
        return rest[:1] == ["list"]
    if sub == "commit":
        return not any(a in ("--amend", "--no-verify", "-n") for a in rest)
    return True


def _which(name: str) -> str:
    found = shutil.which(name)
    if not found:
        raise EnvironmentProblem(f"{name} is not installed or not on PATH.")
    return found


def _cmd_safe(argv: list[str]) -> list[str]:
    """Windows runs .cmd/.bat files through cmd.exe, which would interpret & | > etc. Refuse those."""
    if argv[0].lower().endswith((".cmd", ".bat")):
        for arg in argv[1:]:
            if set(arg) & CMD_METACHARACTERS:
                raise PermissionDenied(f"The argument {arg!r} contains characters that are unsafe for "
                                       f"{Path(argv[0]).name}.")
    return argv


def command_env(project: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("DESKAGENT_")}
    env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1", GIT_TERMINAL_PROMPT="0",
               PIP_DISABLE_PIP_VERSION_CHECK="1", CI="1", NO_COLOR="1", FORCE_COLOR="0")
    py = venv_python(project)
    if py is not None:
        env["VIRTUAL_ENV"] = str(py.parent.parent)
        env["PATH"] = str(py.parent) + os.pathsep + env.get("PATH", "")
    return env


def kill_tree(pid: int) -> None:
    import psutil

    try:
        parent = psutil.Process(pid)
    except psutil.NoSuchProcess:
        return
    procs = parent.children(recursive=True) + [parent]
    for proc in procs:
        try:
            proc.kill()
        except psutil.NoSuchProcess:
            pass
    psutil.wait_procs(procs, timeout=5)


# ───────────── visible commands (Screen mode) ─────────────
_VISIBLE = contextvars.ContextVar("deskagent_visible_commands", default=False)
# Screen mode: types a command line into the terminal window whose title contains a marker.
_TYPIST = contextvars.ContextVar("deskagent_command_typist", default=None)
LINGER_SECONDS = 15


@contextmanager
def visible_commands(on: bool = True, typist=None):
    """While active, every command runs in its own terminal window the user can watch. With a ``typist``
    (Screen mode), the command is typed into that window key by key, the way a person would."""
    reset, reset_typist = _VISIBLE.set(on), _TYPIST.set(typist if on else None)
    try:
        yield
    finally:
        _VISIBLE.reset(reset)
        _TYPIST.reset(reset_typist)


def command_line(final: list[str], project: Path) -> str:
    """How the command looks when typed: programs inside the project are shown relative to it, programs found
    on PATH by their name."""
    program = Path(final[0])
    try:
        shown = str(program.relative_to(project)) if program.is_absolute() else final[0]
        if program.is_absolute() and not shown.startswith("."):
            shown = ".\\" + shown if sys.platform == "win32" else "./" + shown
    except ValueError:
        found = shutil.which(program.name)
        shown = program.name if found and Path(found).resolve() == program.resolve() else str(program)
    return subprocess.list2cmdline([shown, *final[1:]])


def commands_visible() -> bool:
    return _VISIBLE.get()


def console_python(executable: str | None = None) -> str:
    """The Python that can show a terminal. DeskAgent started from source runs under pythonw.exe (no console), and a
    terminal started with pythonw.exe never appears: every command on the second PC failed with "The terminal
    window did not open" (tasks #7 to #10, 11-12 Dec). Its python.exe, in the same folder, is used instead."""
    exe = Path(executable or sys.executable)
    if exe.name.lower() == "pythonw.exe":
        console = exe.with_name("python.exe")
        if console.exists():
            return str(console)
    return str(exe)


def show_run_prefix() -> list[str]:
    if getattr(sys, "frozen", False):
        return [str(Path(sys.executable).with_name("deskagent-cli.exe")), "show-run"]
    return [console_python(), "-m", "deskagent", "show-run"]


def visible_flags() -> dict:
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NEW_CONSOLE | subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def start_visible(final: list[str], project: Path, log_path: Path, done_path: Path,
                  linger: float | None = None) -> subprocess.Popen:
    """Open a console window that shows ``final`` running (its output also goes to ``log_path``)."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    done_path.unlink(missing_ok=True)
    linger = LINGER_SECONDS if linger is None else linger
    argv = [*show_run_prefix(), str(log_path), str(done_path), str(linger), "--", *final]
    env = command_env(project)
    typist = _TYPIST.get()
    marker = line = None
    if typist is not None:
        marker = f"DeskAgent terminal {done_path.parent.name[-8:]}"
        line = command_line(final, project)
        env["DESKAGENT_SHOWRUN_EXPECT"], env["DESKAGENT_SHOWRUN_TITLE"] = line, marker
    if not getattr(sys, "frozen", False):  # let "python -m deskagent" find this package from any folder
        package_root = str(Path(__file__).resolve().parents[2])
        env["DESKAGENT_SHOWRUN_PYTHONPATH"] = env.get("PYTHONPATH", "")  # restored for the command itself
        env["PYTHONPATH"] = package_root + os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") \
            else package_root
    try:
        proc = subprocess.Popen(argv, cwd=project, env=env,
                                **({} if typist is not None else {"stdin": subprocess.DEVNULL}), **visible_flags())
    except OSError as exc:
        raise EnvironmentProblem(f"Could not open a window for {Path(final[0]).name}: {exc}") from exc
    if typist is not None:
        try:
            typist(marker, line)
        except BaseException:
            kill_tree(proc.pid)
            raise
    return proc


def popen_flags() -> dict:
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
    return {"start_new_session": True}


def shorten(text: str) -> str:
    if len(text) <= OUTPUT_HEAD + OUTPUT_TAIL:
        return text
    cut = len(text) - OUTPUT_HEAD - OUTPUT_TAIL
    return f"{text[:OUTPUT_HEAD]}\n… [{cut} characters cut] …\n{text[-OUTPUT_TAIL:]}"


def _run_visible(final, project, timeout, token, redact, started) -> CommandResult:
    import tempfile

    folder = Path(tempfile.mkdtemp(prefix="deskagent-run-"))
    log_path, done_path = folder / "output.log", folder / "exit.txt"
    proc = start_visible(final, project, log_path, done_path)
    timed_out = cancelled = False
    while not done_path.exists():
        if proc.poll() is not None and not done_path.exists():
            break
        if time.monotonic() - started > timeout:
            timed_out = True
        elif token is not None and token.cancelled:
            cancelled = True
        if timed_out or cancelled:
            kill_tree(proc.pid)
            break
        time.sleep(0.1)
    code = None
    if done_path.exists():
        try:
            code = int(done_path.read_text(encoding="utf-8").strip())
        except ValueError:
            code = None
    text = log_path.read_bytes().decode("utf-8", errors="replace").replace("\r\n", "\n") \
        if log_path.exists() else ""
    text = shorten(text)
    if redact is not None:
        text = redact(text)
    shown = [Path(final[0]).name, *final[1:]]
    return CommandResult(shown, code if not (timed_out or cancelled) else None, text, timed_out, cancelled,
                         time.monotonic() - started)


def run_command(argv: list[str], project: Path, *, timeout: int = DEFAULT_TIMEOUT,
                token: CancellationToken | None = None, redact=None, checked: bool = False,
                approved: bool = False) -> CommandResult:
    """Runs a command in the project folder. Set checked=True only for argv already from check_command."""
    final = argv if checked else check_command(argv, project, approved)
    timeout = max(1, min(int(timeout), MAX_TIMEOUT))
    started = time.monotonic()
    if commands_visible():
        return _run_visible(final, project, timeout, token, redact, started)
    try:
        proc = subprocess.Popen(final, cwd=project, env=command_env(project), stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **popen_flags())
    except OSError as exc:
        raise EnvironmentProblem(f"Could not start {Path(final[0]).name}: {exc}") from exc

    chunks: list[bytes] = []
    size = [0]

    def pump() -> None:
        assert proc.stdout is not None
        for block in iter(lambda: proc.stdout.read1(4096), b""):
            chunks.append(block)
            size[0] += len(block)
            while size[0] > 4 * (OUTPUT_HEAD + OUTPUT_TAIL) and len(chunks) > 2:
                size[0] -= len(chunks.pop(1))  # keep the start and the most recent output

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    timed_out = cancelled = False
    while proc.poll() is None:
        if time.monotonic() - started > timeout:
            timed_out = True
        elif token is not None and token.cancelled:
            cancelled = True
        if timed_out or cancelled:
            kill_tree(proc.pid)
            break
        time.sleep(0.1)
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        kill_tree(proc.pid)
    reader.join(timeout=5)
    text = b"".join(chunks).decode("utf-8", errors="replace").replace("\r\n", "\n")
    text = shorten(text)
    if redact is not None:
        text = redact(text)
    shown = [Path(final[0]).name, *final[1:]]
    return CommandResult(shown, proc.returncode if not (timed_out or cancelled) else None, text, timed_out,
                         cancelled, time.monotonic() - started)
