"""The line-up (20.0.5): saved projects that run one after another, by themselves.

You save a project once (its whole request, under a short name), put saved projects in a line-up, and start it,
or let a schedule start it. Each project starts when the one before it has ended, whether it finished or not; a
project you cancel (or the emergency stop) stops the line-up, because that is you stepping in. The line-up is
kept in DeskAgent's database, so it survives a restart: "/lineup start" carries on from where it stopped.
"""

from __future__ import annotations

from datetime import datetime

ITEMS_KEY = "lineup.items"
STATE_KEY = "lineup.state"
MAX_ITEMS = 30


def empty_state() -> dict:
    return {"active": False, "index": 0, "task_id": None, "chat_id": None, "user_id": None, "done": []}


def describe(items: list[str], state: dict, recipes: dict) -> str:
    if not items:
        return ("The line-up is empty. Save a project first (/save NAME, right after you sent it, or /save NAME 86 "
                "for task #86), then /lineup add NAME.")
    status = "running" if state.get("active") else "stopped"
    lines = [f"📋 Line-up ({status}), {len(items)} project(s):"]
    finished = {d["index"]: d for d in state.get("done", [])}
    for i, name in enumerate(items):
        if state.get("active") and i == state.get("index"):
            mark = f"▶ now (task #{state.get('task_id')})"
        elif i in finished:
            mark = ("✓ done" if finished[i].get("ok") else "✗ did not finish") + f" (task #{finished[i]['task_id']})"
        else:
            mark = "· waiting"
        missing = "" if name in recipes else "  ⚠ no saved project with this name"
        lines.append(f"{i + 1}. {name} — {mark}{missing}")
    lines.append("\n/lineup start · /lineup stop · /lineup add NAME · /lineup remove N · /lineup clear")
    return "\n".join(lines)


def next_index(items: list[str], state: dict) -> int | None:
    """Where /lineup start begins: the first project not yet done in this round (0 after a finished round)."""
    done = {d["index"] for d in state.get("done", [])}
    for i in range(len(items)):
        if i not in done:
            return i
    return None


def record_end(state: dict, task_id: int, ok: bool, summary: str) -> str:
    """A line-up task ended. Returns "next", "stop" (you cancelled it) or "" (not a line-up task)."""
    if not state.get("active") or state.get("task_id") != task_id:
        return ""
    state["done"] = [d for d in state.get("done", []) if d["index"] != state["index"]] + [
        {"index": state["index"], "task_id": task_id, "ok": bool(ok),
         "ended": datetime.now().isoformat(timespec="minutes")}]
    state["task_id"] = None
    if summary.startswith("Cancelled"):
        state["active"] = False
        return "stop"
    return "next"
