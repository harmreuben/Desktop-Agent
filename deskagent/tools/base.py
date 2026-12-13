"""Tool interface. Every action the agent can take is a Tool with a fixed risk level.

The risk level belongs to the tool, never to the AI's plan, so the AI cannot
talk its way into a lower risk rating.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, ValidationError

from deskagent.core.cancellation import CancellationToken
from deskagent.core.desktop_lock import DesktopControlLock
from deskagent.security.file_access import FileAccessPolicy

RISK_LEVELS = ("read", "write", "destructive", "external", "financial", "security")
# Risk levels that always need the user's approval before running.
APPROVAL_REQUIRED = frozenset({"destructive", "external", "financial", "security"})


class ToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")  # unknown arguments are an error


@dataclass
class ToolContext:
    policy: FileAccessPolicy
    workspace: Path
    home: Path
    token: CancellationToken = field(default_factory=CancellationToken)
    desktop: Any = None                          # DesktopBackend, or None where unavailable
    desktop_lock: DesktopControlLock | None = None
    owner: str = "agent"                         # who holds the desktop lock, e.g. "task:12"
    artifacts: Path | None = None                # where screenshots are saved
    speed: Any = None                            # callable(process name) -> SpeedParams
    pause_gate: Any = None                       # PauseGate: closed while the agent is paused
    activity: Any = None                         # AgentActivity: the agent's own input
    on_user_input: Any = None                    # callable(kind): you used the mouse/keyboard
    code: Any = None                             # CodeSpace: approved project folders, backups, dev servers
    memory: Any = None                           # MemoryStore
    browser: Any = None                          # BrowserManager (one browser per task)
    approved: bool = False                       # the user approved this exact step (Phase 10)
    images: list | None = None                   # screenshots (JPEG) for the AI's next planning round
    visible_pointer: bool = False                # Screen mode: clicks move the real cursor, like a person
    deadline: float | None = None                # time.monotonic() by which the job should be done (asked time)
    made_files: set | None = None                # files this task created (it may retype them without asking)
    launched: dict | None = None                 # windows this task opened itself: handle -> process (to close at the end)
    vision: Any = None                           # callable(jpeg, question) -> answer text, when the AI sees pictures (7.0)


@dataclass(frozen=True)
class ToolResult:
    ok: bool
    observation: str
    data: dict[str, Any] = field(default_factory=dict)


class Tool:
    name: ClassVar[str]
    description: ClassVar[str]
    risk: ClassVar[str] = "read"
    Args: ClassVar[type[ToolArgs]] = ToolArgs

    def parse_args(self, raw: dict[str, Any] | None) -> ToolArgs:
        return self.Args.model_validate(raw or {})

    def run(self, args: Any, ctx: ToolContext) -> ToolResult:
        raise NotImplementedError

    def verify(self, args: Any, result: ToolResult, ctx: ToolContext) -> bool:
        """Independent check that the step really did what it claims. Default: the tool said ok."""
        return result.ok

    def catalog_entry(self) -> dict[str, Any]:
        schema = inline_refs(self.Args.model_json_schema())
        return {"name": self.name, "description": self.description, "risk": self.risk,
                "arguments": {"properties": schema.get("properties", {}),
                              "required": schema.get("required", [])}}


def inline_refs(schema: dict[str, Any]) -> dict[str, Any]:
    """Replace every {"$ref": "#/$defs/X"} with X's own schema, so the AI sees the full shape of nested
    arguments (e.g. the fields of a Word section), not just a reference it cannot follow."""
    defs = schema.get("$defs", {})

    def resolve(node: Any, seen: tuple[str, ...]) -> Any:
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/$defs/"):
                name = ref.rsplit("/", 1)[-1]
                if name in seen or name not in defs:
                    return {"type": "object"}
                extra = {k: v for k, v in node.items() if k != "$ref"}
                return {**resolve(defs[name], seen + (name,)), **extra}
            return {k: resolve(v, seen) for k, v in node.items() if k not in ("$defs", "title")}
        if isinstance(node, list):
            return [resolve(v, seen) for v in node]
        return node

    return resolve(schema, ())


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> Tool:
        if tool.risk not in RISK_LEVELS:
            raise ValueError(f"Tool {tool.name} has unknown risk '{tool.risk}'.")
        if tool.name in self._tools:
            raise ValueError(f"Tool {tool.name} is already registered.")
        self._tools[tool.name] = tool
        return tool

    def get(self, name: str) -> Tool:
        if name not in self._tools:
            raise KeyError(name)
        return self._tools[name]

    def read_only(self) -> ToolRegistry:
        """A view with only tools that cannot change anything (for plan and review modes)."""
        view = ToolRegistry()
        for tool in self._tools.values():
            if tool.risk == "read":
                view.register(tool)
        return view

    def screen_only(self) -> ToolRegistry:
        """Screen mode is strictly visible: everything that changes something happens on screen. Files are
        typed in apps (desktop.write_file, desktop.type_table, desktop.save_as), folders are made in File
        Explorer, and commands (tests, installs, servers) run in their own console window. Tools that write
        files directly, the hidden web browser and Git checkpoints are left out; read-only tools stay, to
        check results."""
        keep_prefixes = ("desktop.",)
        keep_names = {"agent.reply", "agent.confirm", "memory.remember", "code.run_tests", "code.run",
                      "code.create_venv", "code.start_server", "code.stop_server", "code.open_browser",
                      "code.checkpoint"}
        view = ToolRegistry()
        for tool in self._tools.values():
            if tool.name.startswith("browser."):
                continue  # its clicks are invisible; the real browser is used with the cursor instead
            if tool.name.startswith(keep_prefixes) or tool.risk == "read" or tool.name in keep_names:
                view.register(tool)
        return view

    def names(self) -> list[str]:
        return sorted(self._tools)

    def catalog(self) -> list[dict[str, Any]]:
        return [self._tools[n].catalog_entry() for n in self.names()]

    def validate_call(self, name: str, arguments: dict[str, Any] | None) -> list[str]:
        """Returns problems with a planned call (empty list = fine)."""
        if name not in self._tools:
            return [f"unknown tool '{name}'. Available: {', '.join(self.names())}"]
        try:
            self._tools[name].parse_args(arguments)
        except ValidationError as exc:
            return [f"{name}: {e['loc'][0] if e['loc'] else 'arguments'}: {e['msg']}"
                    for e in exc.errors()]
        return []
