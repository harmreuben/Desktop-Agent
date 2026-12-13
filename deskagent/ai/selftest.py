"""/selftest (6.0): a visible check of everything a long job relies on, on THIS PC, with no AI service.

Each check is its own round, so one that fails is reported and the next one still runs (the 3.0 rule). The
plans are written here, not by an AI: when a check fails, the app it names is the thing to fix on this PC
(an Excel that is not installed, a VS Code that opens a welcome page, Python missing from the terminal).
Files go into the "selftest" folder of the DeskAgent workspace; nothing outside it is touched.
"""

from __future__ import annotations

import json
import re
from datetime import datetime

from deskagent.ai.base import LLMResponse

SELFTEST_MARK = "[DeskAgent self-test]"


def selftest_instruction() -> str:
    return (f"{SELFTEST_MARK} Check Notepad, replacing a file, VS Code, the terminal and Excel on this PC (no AI "
            "needed).")


def is_selftest(instruction: str) -> bool:
    return instruction.startswith(SELFTEST_MARK)


def _one(description: str, tool: str, arguments: dict, more: bool = True) -> str:
    return json.dumps({"goal": "Self-test", "continue_after": more,
                       "steps": [{"description": description, "tool": tool, "arguments": arguments}]})


def checks(stamp: str) -> list[tuple[str, str, dict]]:
    note = f"selftest/notepad-{stamp}.txt"
    code = f"check_{stamp}.py"
    book = f"selftest/excel-{stamp}.xlsx"
    return [
        ("Notepad: type a note and save it", "desktop.write_file",
         {"path": note, "content": "DeskAgent self-test.\nCapitals, numbers, symbols: ABC xyz 123 (a+b) {ok} #1!\n",
          "app": "notepad"}),
        ("Notepad: replace that note (open it, type over it, Ctrl+S)", "desktop.write_file",
         {"path": note, "content": "DeskAgent self-test: this note was replaced.\n", "app": "notepad"}),
        ("VS Code: type a small Python file", "desktop.write_file",
         {"path": f"selftest/{code}", "content": "total = sum(range(1, 11))\nprint('self-test total', total)\n",
          "app": "vs code"}),
        ("Terminal: Python answers", "code.run", {"project": "selftest", "command": ["python", "--version"]}),
        ("Terminal: run the VS Code file", "code.run", {"project": "selftest", "command": ["python", code]}),
        ("Excel: open it", "desktop.open_app", {"app": "excel"}),
        ("Excel: type a small table", "desktop.type_table",
         {"window_title": "Excel", "rows": [["Item", "Amount"], ["Rent", "12000"], ["Water", "850"]]}),
        ("Excel: save the workbook", "desktop.save_as", {"window_title": "Excel", "path": book}),
        ("Excel: close it", "desktop.close_window", {"window_title": f"excel-{stamp}"}),
    ]


class SelfTestLLM:
    """Stands in for the AI: one check per round, then a plain report of what worked and what did not."""

    provider_name = "DeskAgent self-test"
    model = "built-in"

    def __init__(self, stamp: str | None = None) -> None:
        self.stamp = stamp or datetime.now().strftime("%H%M%S")
        self.plan = checks(self.stamp)
        self.next = 0

    def complete(self, messages, **kwargs) -> LLMResponse:
        system = messages[0].content if messages else ""
        if system.startswith("You report finished work"):
            return LLMResponse(text=self.report(messages[-1].content), model=self.model, latency_ms=0)
        if self.next < len(self.plan):
            description, tool, arguments = self.plan[self.next]
            self.next += 1
            return LLMResponse(text=_one(description, tool, arguments), model=self.model, latency_ms=0)
        # every check has run: finish, and leave failed checks as they are (the report names them)
        numbers = [int(n) for n in re.findall(r"problem #(\d+)", messages[-1].content if messages else "")]
        done = {"goal": "Self-test", "continue_after": False, "gave_up": {n: "self-test check" for n in numbers},
                "steps": [{"description": "Finish the self-test", "tool": "agent.reply",
                           "arguments": {"text": "Self-test finished."}}]}
        return LLMResponse(text=json.dumps(done), model=self.model, latency_ms=0)

    def report(self, results: str) -> str:
        lines = []
        for description, _tool, _arguments in self.plan:
            at = results.find(f"Step: {description}")
            if at < 0:
                lines.append(f"– {description}: not run")
                continue
            body = results[at:at + 600]
            failed = "FAILED" in body.split("</untrusted_data>")[0]
            lines.append(f"{'✗' if failed else '✓'} {description}")
        bad = sum(line.startswith("✗") for line in lines)
        head = ("Self-test: everything works on this PC." if not bad else
                f"Self-test: {bad} check(s) failed on this PC (see the problems below for why).")
        return head + "\n" + "\n".join(lines) + f"\nFiles: the selftest folder in your DeskAgent workspace ({self.stamp})."
