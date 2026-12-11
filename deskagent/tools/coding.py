"""Coding tools: create, inspect, edit, run, test and checkpoint projects in approved folders.

Every change is backed up first, every command goes through the safe runner, and every
tool checks its own result (files re-read, commits looked up, tests counted).
"""

from __future__ import annotations

from typing import Any

from pydantic import Field

from deskagent.coding import git, project as proj, templates
from deskagent.coding.project import CodeSpace
from deskagent.coding.runner import DEFAULT_TIMEOUT, MAX_TIMEOUT, run_command
from deskagent.coding.servers import http_check
from deskagent.coding.testing import run_tests
from deskagent.core.errors import EnvironmentProblem
from deskagent.tools.base import Tool, ToolArgs, ToolContext, ToolRegistry, ToolResult

PROJECT_HELP = "Project folder name (e.g. my-app) or full path inside an approved coding folder"
FILE_HELP = "File path relative to the project, e.g. app/main.py"


def _space(ctx: ToolContext) -> CodeSpace:
    if ctx.code is None:
        raise EnvironmentProblem("Coding tools are not set up in this session.")
    return ctx.code


def _redact(ctx: ToolContext):
    return _space(ctx).redact


def _project(ctx: ToolContext, raw: str):
    return _space(ctx).roots.project(raw)


class ProjectArgs(ToolArgs):
    project: str = Field(description=PROJECT_HELP)


# ───────────── looking ─────────────


class ListProjects(Tool):
    name = "code.list_projects"
    description = "List the approved coding folders and the projects inside them."
    risk = "read"

    def run(self, args: ToolArgs, ctx: ToolContext) -> ToolResult:
        lines, projects = [], []
        for root in _space(ctx).roots.roots():
            if not root.is_dir():  # deleted since it was added: not an error, it is made again when needed
                lines.append(f"{root}: (folder does not exist yet; it is created on screen when a project is made there)")
                continue
            found = sorted(p.name for p in root.iterdir() if p.is_dir() and not p.name.startswith("."))
            projects += [str(root / n) for n in found]
            lines.append(f"{root}: " + (", ".join(found) if found else "(no projects yet)"))
        workspace = _space(ctx).roots.workspace  # projects built on screen sit here, beside "projects"
        if workspace.is_dir() and workspace not in _space(ctx).roots.roots():
            on_screen = sorted(p.name for p in workspace.iterdir() if p.is_dir() and not p.name.startswith(".")
                               and p != _space(ctx).roots.default_root)
            projects += [str(workspace / n) for n in on_screen]
            lines.append(f"{workspace}: " + (", ".join(on_screen) if on_screen else "(no projects yet)"))
        return ToolResult(True, "\n".join(lines), {"projects": projects})


class Inspect(Tool):
    name = "code.inspect"
    description = ("Overview of a project: kind (python/node/static), top-level files, Git, virtual environment, "
                   "tests, npm scripts and the README. Use this before changing a project.")
    risk = "read"
    Args = ProjectArgs

    def run(self, args: ProjectArgs, ctx: ToolContext) -> ToolResult:
        info = proj.inspect(_project(ctx, args.project))
        text = (f"{info['name']} ({', '.join(info['kinds'])}), {info['file_count']} files at {info['path']}\n"
                f"Top level: {', '.join(info['top_level'])}\nGit: {'yes' if info['git'] else 'no'} · "
                f"venv: {'yes' if info['venv'] else 'no'} · tests: {'yes' if info['tests'] else 'no'}"
                + (f"\nnpm scripts: {info['npm_scripts']}" if info["npm_scripts"] else "")
                + (f"\nREADME:\n{info['readme']}" if info["readme"] else ""))
        return ToolResult(True, text, info)


class ListFilesArgs(ProjectArgs):
    folder: str = Field(default="", description="Sub-folder to list (default: whole project)")
    pattern: str = Field(default="*", description="Name pattern, e.g. *.py")


class ListFiles(Tool):
    name = "code.list_files"
    description = "List a project's files (skips .git, .venv, node_modules and build folders)."
    risk = "read"
    Args = ListFilesArgs

    def run(self, args: ListFilesArgs, ctx: ToolContext) -> ToolResult:
        files, total = proj.list_files(_project(ctx, args.project), args.folder, args.pattern)
        more = f"\n… and {total - len(files)} more" if total > len(files) else ""
        return ToolResult(True, f"{total} file(s):\n" + "\n".join(files) + more, {"files": files, "total": total})


class ReadFileArgs(ProjectArgs):
    path: str = Field(description=FILE_HELP)
    start_line: int = Field(default=1, ge=1)
    end_line: int | None = Field(default=None, ge=1, description="Default: 400 lines from start_line")


class ReadFile(Tool):
    name = "code.read_file"
    description = ("Read a project file with line numbers. Files that may hold secrets (.env, keys) are refused. "
                   "Always read a file before editing it.")
    risk = "read"
    Args = ReadFileArgs

    def run(self, args: ReadFileArgs, ctx: ToolContext) -> ToolResult:
        project = _project(ctx, args.project)
        path = _space(ctx).roots.file(project, args.path)
        shown, total = proj.read_file(path, args.start_line, args.end_line)
        _space(ctx).mark_read(ctx.token, path)
        note = f"{args.path} ({total} lines)"
        return ToolResult(True, f"{note}\n<untrusted_data>\n{shown}\n</untrusted_data>", {"lines": total})


class SearchArgs(ProjectArgs):
    text: str = Field(min_length=1, description="Text (or regular expression) to find")
    regex: bool = False
    pattern: str = Field(default="*", description="Only files matching this name pattern, e.g. *.py")


class Search(Tool):
    name = "code.search"
    description = "Search a project's files for text; returns file:line: matching line."
    risk = "read"
    Args = SearchArgs

    def run(self, args: SearchArgs, ctx: ToolContext) -> ToolResult:
        hits = proj.search(_project(ctx, args.project), args.text, regex=args.regex, pattern=args.pattern)
        body = "\n".join(hits) if hits else "No matches."
        return ToolResult(True, f"{len(hits)} match(es)\n<untrusted_data>\n{body}\n</untrusted_data>",
                          {"matches": len(hits)})


# ───────────── changing ─────────────


class CreateProjectArgs(ToolArgs):
    name: str = Field(description="Folder name for the new project, e.g. todo-api")
    template: str = Field(default="python", description="python | fastapi | static | node | empty")


class CreateProject(Tool):
    name = "code.create_project"
    description = ("Create a new project from a starter template (with a passing test) in the default projects "
                   "folder, start Git and make the first checkpoint.")
    risk = "write"
    Args = CreateProjectArgs

    def run(self, args: CreateProjectArgs, ctx: ToolContext) -> ToolResult:
        root = _space(ctx).roots.roots()[0]
        existing = (root / args.name)
        if existing.is_dir() and any(existing.iterdir()):
            info = proj.inspect(existing.resolve())
            return ToolResult(True, f"The project {args.name} already exists at {existing.resolve()}; nothing was "
                                    f"changed. Continue with it (look at its files first): {info['kinds']}, "
                                    f"{info['file_count']} files, top level: {', '.join(info['top_level'][:25])}",
                              {"project": str(existing.resolve()), "files": [], "existing": True})
        project, files = templates.create(root, args.name, args.template)
        commit = None
        if git.available():
            git.ensure_repo(project)
            commit = git.checkpoint(project, f"Create {args.template} project {args.name}")
        note = f" Git checkpoint {commit[:8]}." if commit else " (Git not installed: no checkpoint.)"
        return ToolResult(True, f"Created {project} with {', '.join(files)}.{note} Look at the starter files "
                                f"(code.read_file) before changing them.",
                          {"project": str(project), "files": files, "git_commit": commit})

    def verify(self, args, result, ctx) -> bool:
        from pathlib import Path

        root = Path(result.data.get("project", ""))
        return result.ok and all((root / f).is_file() for f in result.data.get("files", []))


class WriteFileArgs(ProjectArgs):
    path: str = Field(description=FILE_HELP)
    content: str = Field(description="The complete file content")
    overwrite: bool = Field(default=False, description="Replace an existing file (the old one is backed up)")


class WriteFile(Tool):
    name = "code.write_file"
    description = ("Create a project file with the given content (folders are created). To change part of an "
                   "existing file use code.edit_file; overwrite=true replaces a whole file after a backup.")
    risk = "write"
    Args = WriteFileArgs

    def run(self, args: WriteFileArgs, ctx: ToolContext) -> ToolResult:
        space = _space(ctx)
        project = _project(ctx, args.project)
        path = space.roots.file(project, args.path, write=True)
        if path.exists() and args.overwrite and not space.was_read(ctx.token, path):
            from deskagent.core.errors import PermissionDenied

            raise PermissionDenied(f"{args.path} already exists and has not been read in this task. Read it with "
                                   "code.read_file first (it may hold code you need), then edit or replace it.")
        saved = proj.write_file(space, project, path, args.content, args.overwrite)
        extra = f" (previous version backed up as {saved.name})" if saved else ""
        warning = proj.misplaced_test(project, path)
        if warning:
            extra += f"\n{warning}"
        data: dict[str, Any] = {"output_path": str(path)}
        if saved:
            data["backup_path"] = str(saved)
        return ToolResult(True, f"Wrote {args.path} ({len(args.content.splitlines())} lines){extra}.", data)

    def verify(self, args: WriteFileArgs, result: ToolResult, ctx: ToolContext) -> bool:
        from pathlib import Path

        path = Path(result.data.get("output_path", ""))
        return result.ok and path.is_file() and path.read_text(encoding="utf-8") == args.content


class EditFileArgs(ProjectArgs):
    path: str = Field(description=FILE_HELP)
    old_text: str = Field(description="Exact text to replace, copied from code.read_file (without line numbers); "
                                      "it must appear exactly once")
    new_text: str = Field(description="Replacement text")


class EditFile(Tool):
    name = "code.edit_file"
    description = "Replace one exact, unique piece of a project file (backed up first)."
    risk = "write"
    Args = EditFileArgs

    def run(self, args: EditFileArgs, ctx: ToolContext) -> ToolResult:
        space = _space(ctx)
        project = _project(ctx, args.project)
        path = space.roots.file(project, args.path, write=True)
        saved, line = proj.edit_file(space, project, path, args.old_text, args.new_text)
        space.mark_read(ctx.token, path)
        return ToolResult(True, f"Edited {args.path} at line {line} (backup: {saved.name}).",
                          {"output_path": str(path), "backup_path": str(saved), "line": line})

    def verify(self, args: EditFileArgs, result: ToolResult, ctx: ToolContext) -> bool:
        from pathlib import Path

        if not result.ok:
            return False
        now = Path(result.data["output_path"]).read_text(encoding="utf-8")
        before = Path(result.data["backup_path"]).read_text(encoding="utf-8")
        return now != before and (args.new_text.replace("\r\n", "\n") in now.replace("\r\n", "\n"))


# ───────────── running ─────────────


class RunArgs(ProjectArgs):
    command: list[str] = Field(min_length=1, description='Program and arguments as a list, e.g. ["python", '
                                                         '"app.py"] or ["npm", "install"]. No shell.')
    timeout_seconds: int = Field(default=DEFAULT_TIMEOUT, ge=1, le=MAX_TIMEOUT)
    allow_failure: bool = Field(default=False, description="true: a non-zero exit is reported, not a failed "
                                                           "step (use while debugging)")


class Run(Tool):
    name = "code.run"
    description = ("Run a command in the project folder: python, pip (into the project .venv), pytest, node, npm, "
                   "npx (some packages) or safe git subcommands. No shell, time-limited, output shortened. For "
                   "servers that keep running use code.start_server.")
    risk = "write"
    Args = RunArgs

    def run(self, args: RunArgs, ctx: ToolContext) -> ToolResult:
        project = _project(ctx, args.project)
        result = run_command(args.command, project, timeout=args.timeout_seconds, token=ctx.token,
                             redact=_redact(ctx), approved=bool(ctx.approved))
        ok = result.ok or (args.allow_failure and not result.cancelled)
        return ToolResult(ok, f"<untrusted_data>\n{result.describe()}\n</untrusted_data>",
                          {"exit_code": result.exit_code, "timed_out": result.timed_out})


class VenvArgs(ProjectArgs):
    install_requirements: bool = Field(default=True, description="Also pip install -r requirements.txt if present")


class CreateVenv(Tool):
    name = "code.create_venv"
    description = "Create the project's own Python virtual environment (.venv) and install requirements.txt."
    risk = "write"
    Args = VenvArgs

    def run(self, args: VenvArgs, ctx: ToolContext) -> ToolResult:
        from deskagent.coding.runner import base_python, venv_python

        project = _project(ctx, args.project)
        parts = []
        if venv_python(project) is None:
            made = run_command([base_python(), "-m", "venv", ".venv"], project, timeout=300, token=ctx.token,
                               redact=_redact(ctx), checked=True)
            if not made.ok:
                return ToolResult(False, made.describe())
            parts.append("Created .venv.")
        else:
            parts.append(".venv already exists.")
        if args.install_requirements and (project / "requirements.txt").is_file():
            done = run_command(["pip", "install", "-r", "requirements.txt"], project, timeout=MAX_TIMEOUT,
                               token=ctx.token, redact=_redact(ctx))
            parts.append(done.describe()[-3000:])
            if not done.ok:
                return ToolResult(False, "\n".join(parts))
        return ToolResult(True, "\n".join(parts), {"venv": str(venv_python(project))})

    def verify(self, args, result, ctx) -> bool:
        from deskagent.coding.runner import venv_python

        return result.ok and venv_python(_project(ctx, args.project)) is not None


class RunTestsArgs(ProjectArgs):
    path: str = Field(default="", description="Only this test file or folder (default: all tests)")
    require_pass: bool = Field(default=False, description="true: the step fails unless every test passes (use "
                                                          "this to verify the final result)")
    timeout_seconds: int = Field(default=300, ge=10, le=MAX_TIMEOUT)


class RunTests(Tool):
    name = "code.run_tests"
    description = ("Run the project's tests (pytest, or npm test for node projects) and report passed/failed "
                   "counts with the output. Run with require_pass=true after a fix to prove it works.")
    risk = "write"
    Args = RunTestsArgs

    def run(self, args: RunTestsArgs, ctx: ToolContext) -> ToolResult:
        report = run_tests(_project(ctx, args.project), path=args.path, timeout=args.timeout_seconds,
                           token=ctx.token, redact=_redact(ctx))
        ok = report.all_passed if args.require_pass else report.ran
        return ToolResult(ok, f"{report.headline()}\n<untrusted_data>\n{report.command.describe()}\n"
                              "</untrusted_data>",
                          {"passed": report.passed, "failed": report.failed, "errors": report.errors,
                           "all_passed": report.all_passed})


class ServerArgs(ProjectArgs):
    name: str = Field(default="dev", description="A short name for this server")
    command: list[str] = Field(min_length=1, description='e.g. ["python", "-m", "http.server", "8000"] or '
                                                         '["npm", "run", "dev"]')
    url: str = Field(default="", description="Local URL to wait for, e.g. http://localhost:8000/")
    wait_seconds: int = Field(default=30, ge=0, le=120)


class StartServer(Tool):
    name = "code.start_server"
    description = "Start a development server that keeps running, and wait until its local URL answers."
    risk = "write"
    Args = ServerArgs

    def run(self, args: ServerArgs, ctx: ToolContext) -> ToolResult:
        servers = _space(ctx).dev_servers()
        server = servers.start(args.name, _project(ctx, args.project), args.command)
        if not args.url:
            return ToolResult(server.running, f"Started '{args.name}': {' '.join(server.argv)} "
                                              f"(log: {server.log_path}).", {"log": str(server.log_path)})
        ok, answer = http_check(args.url, wait_seconds=args.wait_seconds, token=ctx.token)
        if not ok:
            log = servers.log_tail(args.name)
            servers.stop(args.name)
            return ToolResult(False, f"The server did not answer at {args.url} and was stopped.\n{answer}\n"
                                     f"<untrusted_data>\n{log}\n</untrusted_data>")
        return ToolResult(True, f"Server '{args.name}' is running and answered.\n{answer[:800]}",
                          {"url": args.url, "log": str(server.log_path)})


class StopServerArgs(ToolArgs):
    name: str = Field(default="dev")


class StopServer(Tool):
    name = "code.stop_server"
    description = "Stop a development server started with code.start_server."
    risk = "write"
    Args = StopServerArgs

    def run(self, args: StopServerArgs, ctx: ToolContext) -> ToolResult:
        stopped = _space(ctx).dev_servers().stop(args.name)
        return ToolResult(True, f"Stopped '{args.name}'." if stopped else f"No server called '{args.name}' "
                                                                          "was running.")


class HttpCheckArgs(ToolArgs):
    url: str = Field(description="Local address, e.g. http://localhost:8000/health")
    expect_text: str = Field(default="", description="Text the response must contain")
    wait_seconds: int = Field(default=0, ge=0, le=120)


class HttpCheck(Tool):
    name = "code.http_check"
    description = "Request a page from a server on this computer (localhost only) and show the answer."
    risk = "read"
    Args = HttpCheckArgs

    def run(self, args: HttpCheckArgs, ctx: ToolContext) -> ToolResult:
        ok, answer = http_check(args.url, expect_text=args.expect_text, wait_seconds=args.wait_seconds,
                                token=ctx.token)
        return ToolResult(ok, f"<untrusted_data>\n{answer}\n</untrusted_data>")


# ───────────── Git ─────────────


class GitStatus(Tool):
    name = "code.git_status"
    description = "Show which project files changed since the last commit."
    risk = "read"
    Args = ProjectArgs

    def run(self, args: ProjectArgs, ctx: ToolContext) -> ToolResult:
        return ToolResult(True, git.status(_project(ctx, args.project)))


class GitDiffArgs(ProjectArgs):
    path: str = Field(default="", description="Only this file")


class GitDiff(Tool):
    name = "code.git_diff"
    description = "Show the exact changes since the last commit (Git diff)."
    risk = "read"
    Args = GitDiffArgs

    def run(self, args: GitDiffArgs, ctx: ToolContext) -> ToolResult:
        from deskagent.coding.runner import shorten

        text = shorten(git.diff(_project(ctx, args.project), path=args.path))
        redact = _redact(ctx)
        return ToolResult(True, f"<untrusted_data>\n{redact(text) if redact else text}\n</untrusted_data>")


class GitLogArgs(ProjectArgs):
    count: int = Field(default=10, ge=1, le=50)


class GitLog(Tool):
    name = "code.git_log"
    description = "Show the project's recent commits (checkpoints)."
    risk = "read"
    Args = GitLogArgs

    def run(self, args: GitLogArgs, ctx: ToolContext) -> ToolResult:
        return ToolResult(True, git.log(_project(ctx, args.project), args.count))


class CheckpointArgs(ProjectArgs):
    message: str = Field(min_length=3, max_length=200, description="What changed, e.g. Fix add() and its test")


class Checkpoint(Tool):
    name = "code.checkpoint"
    description = ("Save a Git checkpoint (commit) of the project after a verified change, so it can be undone "
                   "later. Secret files and .venv/node_modules are never included.")
    risk = "write"
    Args = CheckpointArgs

    def run(self, args: CheckpointArgs, ctx: ToolContext) -> ToolResult:
        project = _project(ctx, args.project)
        commit = git.checkpoint(project, args.message)
        if commit is None:
            return ToolResult(True, "Nothing changed since the last checkpoint.", {"git_commit": None})
        return ToolResult(True, f"Checkpoint {commit[:8]}: {args.message}", {"git_commit": commit})

    def verify(self, args, result, ctx) -> bool:
        commit = result.data.get("git_commit")
        return result.ok and (commit is None or git.commit_exists(_project(ctx, args.project), commit))


class OpenBrowserArgs(ToolArgs):
    url: str = Field(description="Local address of the running app, e.g. http://localhost:8000/")


class OpenBrowser(Tool):
    name = "code.open_browser"
    description = ("Show a running app to the user: open its local address (http://localhost:PORT/...) in the "
                   "user's own default browser.")
    risk = "write"
    Args = OpenBrowserArgs

    def run(self, args: OpenBrowserArgs, ctx: ToolContext) -> ToolResult:
        from deskagent.coding.servers import check_local_url

        url = check_local_url(args.url)
        if ctx.visible_pointer and ctx.desktop is not None:  # Screen mode: type the address in the browser
            from deskagent.tools import visible_open

            window = visible_open.open_web_page(ctx, url)
            return ToolResult(True, f"Typed {url} into {window.describe()}.", {"url": url})
        import webbrowser

        if not webbrowser.open(url):
            return ToolResult(False, f"No browser could be opened for {url}.")
        return ToolResult(True, f"Opened {url} in your browser.", {"url": url})


CODING_TOOLS = (ListProjects, Inspect, ListFiles, ReadFile, Search, CreateProject, WriteFile, EditFile, Run,
                CreateVenv, RunTests, StartServer, StopServer, HttpCheck, GitStatus, GitDiff, GitLog, Checkpoint,
                OpenBrowser)


def register_coding_tools(registry: ToolRegistry) -> ToolRegistry:
    for cls in CODING_TOOLS:
        registry.register(cls())
    return registry
