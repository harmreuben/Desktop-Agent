"""Screen mode, coding in VS Code like a person: every file typed, every edit made in the editor.

- desktop.open_project_in_vscode: makes the project folder in File Explorer, types a small .vscode/settings.json in
  Notepad that stops VS Code from adding brackets, quotes and indentation by itself (so typed code stays exactly as
  meant), then opens the folder in VS Code through its Open Folder box.
- desktop.edit_lines: opens the file, goes to the line (Ctrl+G), selects the lines and types their new text, saves.
- desktop.excel_action: common Excel jobs with Excel's own keys (Go To, bold, autofit, number format, chart, formula).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from deskagent.core.errors import EnvironmentProblem
from deskagent.tools.base import Tool, ToolArgs, ToolContext, ToolRegistry, ToolResult
from deskagent.tools.desktop import _checkpoint, _control, _desktop, _human, find_window
from deskagent.tools.visible_open import activate, press_into, type_into

# Turn off everything that would change code while it is typed key by key.
# Kept short on purpose: every character is typed by hand at human speed (about 1-3 a second), so this file costs
# minutes. Only what changes typed code is here; VS Code's other helpers do not alter what is typed.
VSCODE_SETTINGS = {
    "editor.autoClosingBrackets": "never",
    "editor.autoClosingQuotes": "never",
    "editor.autoClosingComments": "never",
    "editor.autoSurround": "never",          # typing a quote over a selected indent must replace it, not wrap it
    "editor.autoIndent": "none",
    "editor.formatOnType": False,
    "editor.formatOnSave": False,            # a formatter on Ctrl+S would change what was typed
    "editor.acceptSuggestionOnEnter": "off",
    "editor.acceptSuggestionOnCommitCharacter": False,
    "editor.quickSuggestions": False,
    "editor.suggestOnTriggerCharacters": False,
    "editor.tabCompletion": "off",
    "editor.wordBasedSuggestions": "off",
    "editor.inlineSuggest.enabled": False,
    "editor.linkedEditing": False,
    "html.autoClosingTags": False,
    "javascript.autoClosingTags": False,
    "typescript.autoClosingTags": False,
    "files.eol": "\n",
    "python.analysis.autoIndent": False,          # Pylance indents after a colon on Enter, whatever autoIndent says
    "workbench.editor.languageDetection": False,  # a new file stays plain text while it is typed
    # 20.1: the title shows the whole path of the file in front, so DeskAgent can tell this project's db.py from
    # another project's (task #89 typed into the wrong db.py six times), and a save conflict never blocks a save.
    "window.title": "${dirty}${activeEditorLong}${separator}${rootName}${separator}${appName}",
    "files.saveConflictResolution": "overwriteFileOnDisk",
    "editor.formatOnPaste": False,
    "emmet.showExpandedAbbreviation": "never",
    # Settings for one language beat the general ones above, even from your own user settings or an extension
    # (the Python extension turns formatOnType on for Python; Prettier formats Markdown on save). On the second PC
    # that changed typed files: README.md got blank lines added, store.py lost indentation (task #7). One block
    # covers every language DeskAgent types.
    "[python][markdown][json][jsonc][javascript][typescript][javascriptreact][typescriptreact][html][css]": {
        "editor.formatOnSave": False, "editor.formatOnType": False, "editor.autoIndent": "none"},
    # No AI help inside VS Code: DeskAgent writes every character itself.
    "chat.disableAIFeatures": True,
    "github.copilot.enable": {"*": False},
}
VSCODE_PROCESSES = frozenset({"code.exe"})


def vscode_window(ctx: ToolContext):
    """The open VS Code window, or a new one from Start."""
    from deskagent.tools.visible_open import start_app

    found = next((w for w in _desktop(ctx).list_windows() if w.process.lower() in VSCODE_PROCESSES), None)
    if found is None:
        return start_app(ctx, "vs code")
    with _control(ctx):
        return activate(ctx, found)


class OpenProjectArgs(ToolArgs):
    path: str = Field(description="The project folder, e.g. C:/Projects/myshop (an approved coding folder or the "
                                  "DeskAgent workspace). It is created if it does not exist.")


class OpenProjectInVSCode(Tool):
    name = "desktop.open_project_in_vscode"
    risk = "write"
    description = ("Start coding on screen: make the project folder (File Explorer), type its .vscode/settings.json "
                   "(stops VS Code adding brackets/indentation by itself, so typed code stays exact), then open the "
                   "folder in VS Code. Do this before writing code files with desktop.write_file app \"vs code\".")
    Args = OpenProjectArgs

    def run(self, args: OpenProjectArgs, ctx: ToolContext) -> ToolResult:
        from deskagent.tools.visible_files import writable_path

        project = writable_path(ctx, args.path)
        window, made, note = open_project(ctx, project)
        status = ("typing-safe settings in place." if note is None else
                  "go on with the project's own files. (The typing-safe VS Code settings could not be confirmed, "
                  f"which does not stop the work: every file is checked after it is saved. Detail: {note}) "
                  "Do not open, edit or delete settings.json yourself.")
        return ToolResult(True, f"{project.name} is open in VS Code ({window.title})"
                                f"{' (folder created)' if made else ''}; {status}",
                          {"handle": window.handle, "project": str(project), "settings_ok": note is None})


def _settings_ok(project: Path) -> bool:
    settings = project / ".vscode" / "settings.json"
    try:
        current = json.loads(settings.read_text(encoding="utf-8") or "{}")
    except (OSError, ValueError):
        return False
    return isinstance(current, dict) and all(current.get(k) == v for k, v in VSCODE_SETTINGS.items())


def allowed_roots(ctx: ToolContext) -> list[Path]:
    """Where projects may be: the DeskAgent workspace and the approved coding folders."""
    roots = [Path(ctx.workspace).resolve()] if ctx.workspace is not None else []
    if ctx.code is not None:
        try:
            roots += [Path(r).resolve() for r in ctx.code.roots.roots()]
        except Exception:  # noqa: BLE001
            pass
    return roots


def open_project(ctx: ToolContext, project: Path):
    """Folders made in File Explorer, the folder opened in VS Code (Open Folder box), then — still in VS Code —
    a new file with the typing-safe settings typed on one line and saved as .vscode/settings.json. Notepad is
    never used. Returns (VS Code window, folders made, note) where ``note`` is None when the settings are in place,
    or why they could not be confirmed: that never fails the job (one attempt only, and a task must not spend an
    hour on a settings file)."""
    from deskagent.tools.visible_files import make_folder_on_screen, type_file_in_vscode, writable_path
    from deskagent.tools.visible_open import open_in_app

    project = writable_path(ctx, str(project))  # only inside the workspace or an approved coding folder
    roots = allowed_roots(ctx)
    if roots and project in roots and ctx.workspace is not None and project == Path(ctx.workspace).resolve():
        raise EnvironmentProblem("Choose a project folder inside the workspace (e.g. Documents/DeskAgent/myapp), "
                                 "not the workspace itself.")
    made = make_folder_on_screen(ctx, project / ".vscode")
    window = open_in_app(ctx, "vs code", project)
    if not _settings_ok(project):
        settings = project / ".vscode" / "settings.json"
        wanted = dict(VSCODE_SETTINGS)
        try:
            current = json.loads(settings.read_text(encoding="utf-8")) if settings.is_file() else {}
        except ValueError:
            current = {}
        if isinstance(current, dict):
            wanted = {**current, **wanted}
        # One line: a new VS Code file is plain text, and with no line breaks nothing can be auto-indented.
        text = json.dumps(wanted, separators=(", ", ": "))

        def same_settings(saved: str) -> str | None:
            try:
                got = json.loads(saved)
            except ValueError as exc:
                return f"the settings file is not valid JSON ({exc})"
            if not isinstance(got, dict):
                return "the settings file is not a JSON object"
            wrong = [k for k, v in VSCODE_SETTINGS.items() if got.get(k) != v]  # other settings may be there too
            return f"these settings are missing or different: {', '.join(wrong[:6])}" if wrong else None

        try:
            from deskagent.tools.visible_files import check_time_to_type

            check_time_to_type(ctx, text, "code.exe", "the VS Code settings")  # too little time: skip them
            type_file_in_vscode(ctx, settings, text, replacing_ok=True, check=same_settings, plain_text=True)
        except EnvironmentProblem as exc:  # one attempt; cancelling and stopping are not caught
            return window, made, str(exc)[:300]
    return window, made, None


def ensure_project_open(ctx: ToolContext, target: Path) -> None:
    """Before code is typed into VS Code: make sure the file's project (the nearest folder with
    .vscode/settings.json, else the file's own folder) is open with the typing-safe settings."""
    roots = allowed_roots(ctx)
    folder = target.parent
    for candidate in (target.parent, *target.parent.parents):
        if not any(candidate == root or root in candidate.parents for root in roots):
            break  # never above the workspace or a coding folder (e.g. never your user folder's own .vscode)
        if (candidate / ".vscode").is_dir():
            folder = candidate
            break
    if _settings_ok(folder) and any(w.process.lower() in VSCODE_PROCESSES
                                    and folder.name.lower() in w.title.lower()
                                    for w in _desktop(ctx).list_windows()):
        return
    open_project(ctx, folder)  # settings are best effort: a note, never a failure


class EditLinesArgs(ToolArgs):
    path: str = Field(description="The file to change (read it first to see its line numbers)")
    start_line: int = Field(ge=1, description="First line to replace (1 = first line of the file)")
    end_line: int = Field(ge=1, description="Last line to replace (inclusive); same as start_line for one line")
    new_text: str = Field(max_length=20_000, description="The lines that take their place (may be several lines; "
                                                         "empty deletes them)")
    app: Literal["vs code", "notepad"] = Field("vs code", description="Where to make the edit")

    @model_validator(mode="after")
    def _order(self):
        if self.end_line < self.start_line:
            raise ValueError("end_line must not be before start_line")
        return self


class EditLines(Tool):
    name = "desktop.edit_lines"
    risk = "write"
    description = ("Change part of an existing file ON SCREEN: open it, go to the line (Ctrl+G), select lines "
                   "start_line..end_line, type their new text, save, then check the file. Much quicker than "
                   "retyping a whole file. Read the file first (code.read_file) for exact line numbers.")
    Args = EditLinesArgs

    def run(self, args: EditLinesArgs, ctx: ToolContext) -> ToolResult:
        from deskagent.tools.visible_files import writable_path
        from deskagent.tools.visible_open import open_in_app, start_app

        target = writable_path(ctx, args.path)
        if target.name.lower() == "settings.json" and target.parent.name.lower() == ".vscode":
            raise EnvironmentProblem("DeskAgent looks after .vscode/settings.json itself; don't edit it.")
        if not target.is_file():
            raise EnvironmentProblem(f"{target} does not exist; create it with desktop.write_file.")
        original = target.read_bytes().decode("utf-8-sig", errors="replace").replace("\r\n", "\n")
        lines = original.split("\n")
        trailing_newline = original.endswith("\n")
        if trailing_newline:
            lines = lines[:-1]
        total = len(lines)
        if args.end_line > total:
            raise EnvironmentProblem(f"{target.name} has only {total} lines; read it again for the right numbers.")
        new_lines = args.new_text.replace("\r\n", "\n").split("\n") if args.new_text else []
        if args.new_text.endswith("\n") and new_lines and new_lines[-1] == "":
            new_lines = new_lines[:-1]
        expected_lines = lines[:args.start_line - 1] + new_lines + lines[args.end_line:]
        expected = "\n".join(expected_lines) + ("\n" if trailing_newline else "")

        desktop = _desktop(ctx)
        if args.app == "vs code":
            open_one = next((w for w in desktop.list_windows() if w.process.lower() in VSCODE_PROCESSES
                             and target.name.lower() in w.title.lower()), None)
            window = open_one if open_one is not None else open_in_app(ctx, "vs code", target)
        else:
            window = open_in_app(ctx, "notepad", target) if target.exists() else start_app(ctx, "notepad")
        is_last = args.end_line == total
        with _control(ctx):
            human = _human(ctx, window.process)
            window = activate(ctx, window)
            human.settle(window.rect)
            _checkpoint(ctx)

            def keys(*k):
                press_into(ctx, window, list(k))

            if args.app == "vs code":
                keys("ctrl", "1")  # the keyboard into the editor, never the chat or a side panel
                from deskagent.tools.visible_files import _wait_for_title

                if _wait_for_title(ctx, window, target.name) is None:
                    raise EnvironmentProblem(f"{target.name} is not the file open in VS Code, so nothing was "
                                             "changed.")
                keys("ctrl", "g")
                type_into(ctx, window, str(args.start_line))
                keys("enter")
            else:  # Notepad: from the top, line by line (Go To is off while word wrap is on)
                keys("ctrl", "home")
                for _ in range(args.start_line - 1):
                    keys("down")
            keys("home")
            if args.app == "vs code":
                keys("home")  # VS Code: the first Home stops at the indentation, the second at column 1
            if is_last:
                keys("ctrl", "shift", "end")
            else:
                for _ in range(args.end_line - args.start_line + 1):
                    keys("shift", "down")
            _checkpoint(ctx)
            text = "\n".join(new_lines)
            if new_lines and (not is_last or trailing_newline):
                text += "\n"  # Ctrl+Shift+End also took the file's last line break
            if text:
                type_into(ctx, window, text)
            else:
                keys("delete")  # no new text: the selected lines are removed
            keys("ctrl", "s")
            human.settle(window.rect)
        saved = target.read_bytes().decode("utf-8-sig", errors="replace").replace("\r\n", "\n")
        if saved != expected and saved.rstrip("\n") != expected.rstrip("\n"):
            return ToolResult(False, f"Edited {target.name} on screen, but the saved file is not what was meant. "
                                     "Read it again and fix the lines that differ.", {"output_path": str(target)})
        return ToolResult(True, f"Replaced lines {args.start_line}-{args.end_line} of {target.name} on screen "
                                f"({len(new_lines)} new line(s)) and saved it.", {"output_path": str(target)})


EXCEL_ACTIONS = ("select", "bold", "autofit_columns", "thousands_format", "chart", "formula", "fill_down",
                 # 3.2: more of Excel, still with its own keys and ribbon key tips (English Excel)
                 "freeze_top_row", "filter", "sort_ascending", "sort_descending", "currency_format",
                 "percent_format", "date_format", "format_as_table", "borders", "wrap_text", "center", "autosum",
                 "new_sheet", "rename_sheet")
# action -> ("keys", [...]) pressed together, or ("tips", "letters") typed after Alt (the ribbon's key tips)
EXCEL_KEYS = {
    "bold": ("keys", ["ctrl", "b"]), "thousands_format": ("keys", ["ctrl", "shift", "1"]),
    "chart": ("keys", ["alt", "f1"]), "fill_down": ("keys", ["ctrl", "d"]), "autofit_columns": ("tips", "hoi"),
    "freeze_top_row": ("tips", "wfr"), "filter": ("keys", ["ctrl", "shift", "l"]), "sort_ascending": ("tips", "asa"),
    "sort_descending": ("tips", "asd"), "currency_format": ("keys", ["ctrl", "shift", "4"]),
    "percent_format": ("keys", ["ctrl", "shift", "5"]), "date_format": ("keys", ["ctrl", "shift", "3"]),
    "borders": ("keys", ["ctrl", "shift", "7"]), "wrap_text": ("tips", "hw"), "center": ("tips", "hac"),
    "autosum": ("keys", ["alt", "="]), "new_sheet": ("keys", ["shift", "f11"]),
}


class ExcelActionArgs(ToolArgs):
    window_title: str = Field("Excel", description="The Excel window (title contains)")
    cells: str = Field(pattern=r"^[A-Za-z]{1,3}[0-9]{1,7}(:[A-Za-z]{1,3}[0-9]{1,7})?$",
                       description="A cell or range, e.g. A1 or A1:B6")
    action: Literal[EXCEL_ACTIONS] = Field(description="select | bold | autofit_columns | thousands_format | "
                                                       "chart (from the selected data) | formula | fill_down | "
                                                       "freeze_top_row | filter | sort_ascending | sort_descending | "
                                                       "currency_format | percent_format | date_format | "
                                                       "format_as_table | borders | wrap_text | center | autosum | "
                                                       "new_sheet | rename_sheet (give the name in text)")
    formula: str = Field("", max_length=500, description="For action formula: what to type, e.g. =SUM(B2:B6)")
    text: str = Field("", max_length=31, description="For rename_sheet: the sheet's new name")


def office_language() -> str | None:
    """Office's menu language (e.g. "en-us", "fr-fr", "sw-ke") from the registry, or None if it cannot be read."""
    import sys

    if sys.platform != "win32":
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Office\16.0\Common\LanguageResources") as key:
            return str(winreg.QueryValueEx(key, "UILanguageTag")[0]).lower()
    except OSError:
        return None


def ribbon_letters_ok(language: str | None = None) -> None:
    """The ribbon's letters (Alt, H, O, R…) are those of English Excel. In another language they differ, so those
    actions are refused with the way round (7.0: Excel in any language)."""
    language = office_language() if language is None else language
    if language and not language.startswith("en"):
        raise EnvironmentProblem(f"Excel's menus are in {language}, and this action uses the English ribbon letters. "
                                 "Use desktop.click_described to click the ribbon button by what it shows, or an "
                                 "action that uses Ctrl keys (bold, filter, table, chart, formula, fill down).")


class ExcelAction(Tool):
    name = "desktop.excel_action"
    risk = "write"
    description = ("Do a common Excel job ON SCREEN with Excel's own keys: go to the cells (Ctrl+G), then make them "
                   "bold (Ctrl+B), autofit their columns, give them a thousands format, insert a chart (Alt+F1), "
                   "type a formula, or fill down (Ctrl+D).")
    Args = ExcelActionArgs

    def run(self, args: ExcelActionArgs, ctx: ToolContext) -> ToolResult:
        if args.action == "formula" and not args.formula.startswith("="):
            raise EnvironmentProblem("A formula must start with =, e.g. =SUM(B2:B6).")
        window = find_window(ctx, args.window_title)
        if window.process.lower() != "excel.exe":
            raise EnvironmentProblem(f"“{window.title}” is not Excel.")
        from deskagent.tools.visible_files import leave_start_screen

        window = leave_start_screen(ctx, window)
        with _control(ctx):
            window = activate(ctx, window)
            human = _human(ctx, window.process)
            _checkpoint(ctx)
            press_into(ctx, window, ["ctrl", "g"])  # Go To (a box of Excel's own)
            human.settle(window.rect)
            human.type(args.cells.upper())
            human.press(["enter"])
            human.settle(window.rect)
            window = activate(ctx, window)
            if args.action == "formula":
                type_into(ctx, window, args.formula)
                press_into(ctx, window, ["enter"])
            elif args.action == "format_as_table":
                press_into(ctx, window, ["ctrl", "t"])  # Create Table (the range is already selected)
                human.settle(window.rect)
                human.press(["enter"])
            elif args.action == "rename_sheet":
                if not args.text.strip() or any(c in args.text for c in '\\/?*[]:'):
                    raise EnvironmentProblem("Give the sheet a name without \\ / ? * [ ] : (up to 31 characters).")
                ribbon_letters_ok()
                press_into(ctx, window, ["alt"])
                human.type("hor")  # Home → Format → Rename Sheet
                human.settle(window.rect)
                human.type(args.text.strip())
                human.press(["enter"])
            elif args.action in EXCEL_KEYS:
                how, what = EXCEL_KEYS[args.action]
                if how == "keys":
                    press_into(ctx, window, list(what))
                else:  # the ribbon's key tips: Alt, then the letters shown on the ribbon
                    ribbon_letters_ok()
                    press_into(ctx, window, ["alt"])
                    human.type(what)
            human.settle(window.rect)
        return ToolResult(True, f"Excel: {args.action.replace('_', ' ')} on {args.cells.upper()}"
                                f"{' (' + args.formula + ')' if args.formula else ''}.")


VISIBLE_CODE_TOOLS = (OpenProjectInVSCode, EditLines, ExcelAction)


def register_visible_code_tools(registry: ToolRegistry) -> ToolRegistry:
    for tool_class in VISIBLE_CODE_TOOLS:
        registry.register(tool_class())
    return registry


AI_ASSISTANT_WORDS = ("copilot", "ask copilot", "open chat", "chat with", "inline chat", "generate code",
                      "ask ai", "codeium", "tabnine", "cody", "gemini code assist", "amazon q", "claude",
                      "windsurf", "roo code", "supermaven", "blackbox", "chatgpt", "codex")


def is_ai_assistant(text: str, *, in_editor: bool = False) -> bool:
    """True for buttons that hand the work to an editor's built-in AI (Copilot and friends)."""
    t = " ".join(text.lower().split())
    return any(word in t for word in AI_ASSISTANT_WORDS) or (in_editor and t in {"chat", "agent", "ask"})


class ClickTextArgs(ToolArgs):
    window_title: str = Field(description="The app window (title contains), e.g. Excel or Microsoft Edge")
    text: str = Field(min_length=1, max_length=120, description="The words to click, as they appear on screen")
    clicks: int = Field(1, ge=1, le=2, description="1 = click, 2 = double-click")


class ClickText(Tool):
    name = "desktop.click_text"
    risk = "write"
    description = ("Find words on screen inside a window by reading it (OCR, on this PC, no AI needed) and click "
                   "them with the cursor. Quicker and cheaper than taking a screenshot and guessing coordinates.")
    Args = ClickTextArgs

    def run(self, args: ClickTextArgs, ctx: ToolContext) -> ToolResult:
        from deskagent.computer import protection
        from deskagent.computer.ocr import read_lines

        desktop = _desktop(ctx)
        window = find_window(ctx, args.window_title)
        protection.check_window(window.process, window.title)
        protection.check_control_name(args.text, approved=ctx.approved)  # "Send", "Pay", "Delete" ask first
        if is_ai_assistant(args.text, in_editor=window.process.lower() in VSCODE_PROCESSES):
            raise EnvironmentProblem(f"“{args.text}” is an AI assistant (Copilot/chat). DeskAgent writes all code itself and "
                            "never uses another AI's help. Click something else.")
        with _control(ctx):
            window = activate(ctx, window)
            image = desktop.screenshot(window.rect)
            wanted = " ".join(args.text.lower().split())
            found = read_lines(image)
            exact = [ln for ln in found if " ".join(ln.text.lower().split()) == wanted]
            partial = [ln for ln in found if wanted in " ".join(ln.text.lower().split())]
            matches = exact or partial
            if not matches:
                seen = ", ".join(f"“{ln.text}”" for ln in found[:15])
                raise EnvironmentProblem(f"“{args.text}” is not visible in {window.title}. "
                                         f"Visible text includes: {seen or 'nothing readable'}.")
            line = sorted(matches, key=lambda ln: (ln.top, ln.left))[0]
            x = window.rect[0] + (line.left + line.right) // 2
            y = window.rect[1] + (line.top + line.bottom) // 2
            _human(ctx, window.process).click(x, y, "left", args.clicks, expect_process=window.process)
        return ToolResult(True, f"Clicked “{line.text}” at ({x}, {y}) in {window.title}.", {"x": x, "y": y})


VISIBLE_CODE_TOOLS = VISIBLE_CODE_TOOLS + (ClickText,)
