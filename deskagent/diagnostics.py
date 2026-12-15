"""A diagnostics report you can send for help: one zip with what is needed to find a problem, and nothing secret.

Included: version and system, preferences (secret-looking values removed), AI services (names and models only,
never keys), today's AI usage, the last tasks with their steps and errors, and the end of the log file. Everything
passes through the redactor as well.
"""

from __future__ import annotations

import json
import platform
import sys
import zipfile
from datetime import datetime
from pathlib import Path

from deskagent import __version__
from deskagent.bootstrap import AppContext

SECRET_WORDS = ("key", "token", "secret", "password", "pin", "cookie", "auth")
LOG_LINES = 400
TASKS = 20


def _evidence_pictures(ctx, keep: int = 6, most_bytes: int = 3_000_000) -> list[Path]:
    """The latest pictures kept when a save did not match (20.0.5), newest first, within a size limit."""
    folder = Path(ctx.settings.resolved_data_dir) / "screenshots" / "evidence"
    found, total = [], 0
    for picture in sorted(folder.glob("*.jpg"), reverse=True)[:keep] if folder.is_dir() else []:
        total += picture.stat().st_size
        if total > most_bytes:
            break
        found.append(picture)
    return found


def _clean_prefs(prefs: dict) -> dict:
    out = {}
    for key, value in prefs.items():
        if any(word in key.lower() for word in SECRET_WORDS):
            out[key] = "[removed]"
        elif key == "ai.usage" and isinstance(value, dict):
            out[key] = {day: value[day] for day in sorted(value)[-2:]}
        else:
            out[key] = value
    return out


def _tasks(ctx: AppContext) -> list[dict]:
    rows = []
    for task in ctx.tasks.list_tasks(limit=TASKS):
        steps = [{"step": s["description"], "tool": s.get("tool_name") or s.get("tool"), "status": s["status"],
                  "arguments": (s.get("arguments_json") or "")[:240], "time": s.get("started_at"),
                  "observation": (s.get("observation") or "")[:400]} for s in ctx.tasks.steps(task.id)]
        if len(steps) > 100:  # a long job: its start and its end, where problems usually show
            steps = steps[:20] + [{"step": f"… {len(steps) - 100} steps left out …"}] + steps[-80:]
        events = [{"at": log.get("created_at"), "event": log.get("event"), "message": (log.get("message") or "")[:300]}
                  for log in ctx.tasks.logs(task.id, limit=5000)[-60:] if log.get("event") not in ("task.replan",)]
        rows.append({"id": task.id, "status": task.status.value, "on_screen": task.on_screen,
                     "instruction": task.instruction[:1500], "result": (task.result_summary or "")[:1500],
                     "error": (task.error_message or "")[:1000], "created": task.created_at,
                     "finished": task.finished_at, "steps": steps, "events": events})
    return rows


def _terminal_python() -> str:
    try:
        from deskagent.coding.runner import show_run_prefix

        return Path(show_run_prefix()[0]).name
    except Exception:  # noqa: BLE001
        return "?"


def _log_tail(ctx: AppContext) -> str:
    folder = Path(ctx.settings.log_dir)
    logs = sorted(folder.glob("*.log"), key=lambda p: p.stat().st_mtime) if folder.is_dir() else []
    if not logs:
        return "(no log file)"
    lines = logs[-1].read_text(encoding="utf-8", errors="replace").splitlines()[-LOG_LINES:]
    return "\n".join(lines)


def build_report(ctx: AppContext, engine=None) -> Path:
    """Write the report zip into the data folder and return its path."""
    from deskagent.ai.factory import backup_providers, usage_lines
    from deskagent.database.providers_repository import ProviderRepository

    redact = ctx.redactor.redact
    default = ProviderRepository(ctx.db).default()
    summary = {
        "deskagent": __version__,
        "made_at": datetime.now().isoformat(timespec="seconds"),
        "system": f"{platform.system()} {platform.release()} ({platform.version()})",
        "python": sys.version.split()[0],
        "frozen": bool(getattr(sys, "frozen", False)),
        "ai": {"default": f"{default.name} · {default.default_model}" if default else None,
               "backups": [f"{p.name} · {p.default_model}" for p in backup_providers(ctx)],
               "usage_today": usage_lines(ctx)},
        "engine": {"current_task": getattr(engine, "current_task", None),
                   "current_step": getattr(engine, "current_step", None),
                   "paused": bool(getattr(engine, "paused", False)),
                   "pause_reason": getattr(engine, "pause_reason", None),
                   "emergency_stopped": bool(getattr(engine, "emergency_stopped", False))} if engine else None,
        "files_reach": ctx.preferences.get("files.reach", "machine"),
        "updates": {"repo": ctx.preferences.get("update.repo", "harmreuben/Desktop-Agent"),
                    "check": ctx.preferences.get("update.check", True),
                    "auto_install": ctx.preferences.get("update.auto_install", True),
                    "last_check": ctx.preferences.get("update.last_check"),
                    "kind": "installer" if getattr(sys, "frozen", False) else "source",
                    "python_for_terminal": _terminal_python()},
    }
    folder = Path(ctx.settings.resolved_data_dir) / "diagnostics"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"deskagent-diagnostics-{datetime.now():%Y%m%d-%H%M%S}.zip"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("summary.json", redact(json.dumps(summary, indent=2, default=str)))
        zf.writestr("preferences.json", redact(json.dumps(_clean_prefs(ctx.preferences.all()), indent=2,
                                                         default=str)))
        zf.writestr("tasks.json", redact(json.dumps(_tasks(ctx), indent=2, default=str)))
        zf.writestr("log-tail.txt", redact(_log_tail(ctx)))
        pictures = _evidence_pictures(ctx)
        for picture in pictures:
            zf.write(picture, f"evidence/{picture.name}")
        zf.writestr("README.txt", "DeskAgent diagnostics. API keys, tokens, passwords and PINs are never "
                                  "included; values that look secret are removed.\n"
                    + (f"evidence/ holds {len(pictures)} picture(s) of the window in front when a saved file was not "
                       "what was typed (that window only).\n" if pictures else ""))
    ctx.audit.record("diagnostics.created", actor="user", source="desktop", details={"file": path.name})
    return path
