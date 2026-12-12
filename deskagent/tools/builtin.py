"""Phase 3 tools: safe, verifiable building blocks.

Desktop control, Excel and coding tools are added in their own phases.
"""

from __future__ import annotations

import hashlib
import os
import platform
import shutil
from datetime import datetime
from pathlib import Path

from pydantic import Field

from deskagent.core.errors import ApprovalRequired
from deskagent.security.file_access import resolve_user_path
from deskagent.tools.base import Tool, ToolArgs, ToolContext, ToolRegistry, ToolResult

TEXT_EXTENSIONS = frozenset({
    ".txt", ".md", ".csv", ".json", ".log", ".py", ".js", ".ts", ".html", ".css", ".xml",
    ".yaml", ".yml", ".ini", ".cfg", ".toml", ".sql",
})
MAX_READ_BYTES = 2 * 1024 * 1024
MAX_WRITE_CHARS = 200_000


def _size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} B"


class ReplyArgs(ToolArgs):
    text: str = Field(min_length=1, max_length=8000, description="The message to show the user.")


class Reply(Tool):
    name = "agent.reply"
    description = ("Answer the user directly with text. Use when no computer action is needed, "
                   "or to explain that something cannot be done yet.")
    Args = ReplyArgs

    def run(self, args: ReplyArgs, ctx: ToolContext) -> ToolResult:
        return ToolResult(True, args.text, {"reply": args.text})

    def verify(self, args: ReplyArgs, result: ToolResult, ctx: ToolContext) -> bool:
        return bool(result.data.get("reply", "").strip())


class ConfirmArgs(ToolArgs):
    summary: str = Field(min_length=3, max_length=300,
                         description="What you are about to do, e.g. Submit the contact form on example.com")


class Confirm(Tool):
    name = "agent.confirm"
    risk = "write"
    description = ("Ask the user for a yes before an important or irreversible step that no other check covers "
                   "(e.g. submitting a web form, sending something, buying). Continue only after it succeeds.")
    Args = ConfirmArgs

    def run(self, args: ConfirmArgs, ctx: ToolContext) -> ToolResult:
        if not ctx.approved:
            raise ApprovalRequired(f"Needs your yes: {args.summary}", action_type="external",
                                   summary=args.summary, details={})
        return ToolResult(True, f"The user said yes: {args.summary}")


class SystemInfo(Tool):
    name = "system.info"
    description = "Report the operating system, Python version, CPU count, free disk space and local time."

    def run(self, args: ToolArgs, ctx: ToolContext) -> ToolResult:
        disk = shutil.disk_usage(ctx.home)
        info = {
            "os": f"{platform.system()} {platform.release()} ({platform.version()})",
            "machine": platform.machine(),
            "python": platform.python_version(),
            "cpus": os.cpu_count(),
            "home_disk_free": _size(disk.free),
            "home_disk_total": _size(disk.total),
            "local_time": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        return ToolResult(True, "\n".join(f"{k}: {v}" for k, v in info.items()), info)


class ListDirArgs(ToolArgs):
    path: str = Field(description="Folder to list, e.g. C:\\Users\\me\\Documents or ~/Documents.")
    pattern: str = Field(default="*", max_length=100, description="Filter like *.xlsx")
    limit: int = Field(default=100, ge=1, le=500)


class ListDir(Tool):
    name = "files.list_dir"
    description = "List files and folders in a folder inside the user's home folder."
    Args = ListDirArgs

    def run(self, args: ListDirArgs, ctx: ToolContext) -> ToolResult:
        folder = ctx.policy.check_read(resolve_user_path(args.path, ctx.home))
        if not folder.is_dir():
            return ToolResult(False, f"Folder not found: {folder}")
        entries = sorted(folder.glob(args.pattern), key=lambda p: (not p.is_dir(), p.name.lower()))
        lines, names = [], []
        for entry in entries[: args.limit]:
            ctx.token.raise_if_cancelled()
            try:
                if entry.is_dir():
                    lines.append(f"[folder] {entry.name}")
                else:
                    st = entry.stat()
                    modified = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")
                    lines.append(f"{entry.name} · {_size(st.st_size)} · modified {modified}")
            except OSError:
                lines.append(f"{entry.name} · (unreadable)")
            names.append(entry.name)
        more = len(entries) - len(names)
        header = f"{folder} contains {len(entries)} matching item(s)" + (f"; showing {len(names)}" if more else "")
        return ToolResult(True, header + (":\n" + "\n".join(lines) if lines else "."),
                          {"folder": str(folder), "names": names, "total": len(entries)})

    def verify(self, args: ListDirArgs, result: ToolResult, ctx: ToolContext) -> bool:
        return result.ok and Path(result.data["folder"]).is_dir()


class ReadTextArgs(ToolArgs):
    path: str = Field(description="Text file to read (.txt, .csv, .md, .json, .py, ...).")
    max_chars: int = Field(default=20_000, ge=100, le=100_000)


class ReadText(Tool):
    name = "files.read_text"
    description = "Read a text file (txt, csv, md, json, log, code) inside the user's home folder."
    Args = ReadTextArgs

    def run(self, args: ReadTextArgs, ctx: ToolContext) -> ToolResult:
        path = ctx.policy.check_read(resolve_user_path(args.path, ctx.home))
        if not path.is_file():
            return ToolResult(False, f"File not found: {path}")
        if path.suffix.lower() not in TEXT_EXTENSIONS:
            return ToolResult(False, f"{path.name} is not a plain-text file. Read Office and PDF files with "
                                     "the excel.*, document.read or pdf.* tools.")
        if path.stat().st_size > MAX_READ_BYTES:
            return ToolResult(False, f"{path.name} is larger than 2 MB; refusing to read it whole.")
        text = path.read_text(encoding="utf-8", errors="replace")
        shown = text[: args.max_chars]
        note = f"\n[truncated: showing {len(shown)} of {len(text)} characters]" if len(text) > len(shown) else ""
        return ToolResult(True, f"Contents of {path}:\n{shown}{note}",
                          {"path": str(path), "chars": len(text)})


class WriteTextArgs(ToolArgs):
    path: str = Field(description="New file inside the DeskAgent workspace folder, e.g. notes/summary.md.")
    content: str = Field(max_length=MAX_WRITE_CHARS)


class WriteText(Tool):
    name = "files.write_text"
    risk = "write"
    description = ("Create a NEW text file inside the DeskAgent workspace folder. Relative paths are placed "
                   "in the workspace. Never overwrites an existing file.")
    Args = WriteTextArgs

    def _target(self, args: WriteTextArgs, ctx: ToolContext) -> Path:
        raw = Path(os.path.expandvars(os.path.expanduser(args.path.strip().strip('"'))))
        path = raw if raw.is_absolute() else ctx.workspace / raw
        return ctx.policy.check_write(path.resolve(strict=False))

    def run(self, args: WriteTextArgs, ctx: ToolContext) -> ToolResult:
        path = self._target(args, ctx)
        if path.suffix.lower() not in TEXT_EXTENSIONS:
            return ToolResult(False, f"Only text files can be created ({', '.join(sorted(TEXT_EXTENSIONS))}). "
                                     "Scripts and programs are never written by this tool.")
        if path.exists():
            return ToolResult(False, f"{path} already exists. Choose a new file name (to replace an original "
                                     "file, use files.replace_original, which asks the user first).")
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "x", encoding="utf-8", newline="") as handle:  # 'x' = fail if it appeared meanwhile
            handle.write(args.content)
        digest = hashlib.sha256(args.content.encode("utf-8")).hexdigest()
        return ToolResult(True, f"Created {path} ({_size(path.stat().st_size)}).",
                          {"path": str(path), "sha256": digest})

    def verify(self, args: WriteTextArgs, result: ToolResult, ctx: ToolContext) -> bool:
        if not result.ok:
            return False
        path = Path(result.data["path"])
        if not path.is_file():
            return False
        return hashlib.sha256(path.read_bytes()).hexdigest() == result.data["sha256"]


def default_registry() -> ToolRegistry:
    registry = ToolRegistry()
    for tool in (Reply(), Confirm(), SystemInfo(), ListDir(), ReadText(), WriteText()):
        registry.register(tool)
    return registry
