"""/demo: a 2-minute visible test of the mouse and keyboard that needs no AI service.

Its plan is written here, not by an AI, so when it works the cursor and typing are fine, and any problem with real
tasks is the AI service; when it fails, the error shows exactly which visible step did not work.
"""

from __future__ import annotations

import json
from datetime import datetime

from deskagent.ai.base import LLMResponse

DEMO_MARK = "[DeskAgent demo]"


def demo_instruction() -> str:
    return f"{DEMO_MARK} Show the mouse and keyboard working on screen (no AI needed)."


def is_demo(instruction: str) -> bool:
    return instruction.startswith(DEMO_MARK)


class DemoLLM:
    """Stands in for the AI: gives one fixed plan, then the summary."""

    provider_name = "DeskAgent demo"
    model = "built-in"

    def __init__(self) -> None:
        stamp = datetime.now().strftime("%H%M%S")
        text = ("DeskAgent demo: every key you see here was typed on screen.\n"
                "Capitals, numbers and symbols: ABC xyz 123 (a+b) {ok} \"quotes\" #1!\n")
        self.replies = [
            json.dumps({"goal": "Show the mouse and keyboard working", "continue_after": False, "steps": [
                {"description": "Open File Explorer with Windows+E", "tool": "desktop.open_app",
                 "arguments": {"app": "file explorer"}},
                {"description": "Close File Explorer with its X", "tool": "desktop.close_window",
                 "arguments": {"window_title": "Home - File Explorer"}},
                {"description": "Type a short note in Notepad and save it", "tool": "desktop.write_file",
                 "arguments": {"path": f"demo-{stamp}.txt", "content": text, "app": "notepad"}},
            ]}),
            "The demo finished: File Explorer opened and closed with the cursor, and a note was typed in Notepad, "
            f"saved as demo-{stamp}.txt in your DeskAgent workspace and checked. Mouse and keyboard work.",
        ]

    def complete(self, messages, **kwargs) -> LLMResponse:
        text = self.replies.pop(0) if self.replies else self.replies_done()
        return LLMResponse(text=text, model=self.model, latency_ms=0)

    @staticmethod
    def replies_done() -> str:
        return "The demo finished."
