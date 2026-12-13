"""Your PCs as one team (9.0, 17.0, 20.0), through a folder both PCs can reach (OneDrive, Google Drive, a shared
network folder).

Off until you switch it on. Then, every half minute, each PC:
- writes its status (what it is doing) to ``pcs/<name>.json``, so either PC and the control panel can show all of them;
- shares its lessons (``lessons/<name>.json``) and takes in the other PCs' lessons;
- picks up jobs handed to it (``jobs/``) and writes the results back (``results/``).

Every file is signed with the team key, which the first PC makes and the other PC receives with /team join. A
file that is not signed with it (anyone else who can write to the folder) is ignored. A job from the other PC is
an ordinary task here: every approval and safety rule still applies.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

FOLDER_KEY = "team.folder"
ON_KEY = "team.enabled"
KEY_NAME = "team_key"  # in Windows Credential Manager, never in the preferences or the diagnostics
STALE_SECONDS = 180      # a PC that has not written its status for this long is shown as away
MAX_JOB_CHARS = 8000
MAX_FILE_BYTES = 200_000


def new_key() -> str:
    return secrets.token_urlsafe(18)


def _sign(key: str, body: dict) -> str:
    raw = json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hmac.new(key.encode("utf-8"), raw, hashlib.sha256).hexdigest()


def write_signed(path: Path, key: str, body: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"body": body, "sig": _sign(key, body)}
    temp = path.with_name(path.name + f".{os.getpid()}.tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(temp, path)  # readers never see half a file
    return path


def read_signed(path: Path, key: str) -> dict | None:
    """The body, or None if the file is missing, too big, unreadable or not signed with the team key."""
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        body, sig = data.get("body"), str(data.get("sig") or "")
    except (OSError, ValueError, AttributeError):
        return None
    if not isinstance(body, dict) or not hmac.compare_digest(sig, _sign(key, body)):
        return None
    return body


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Team:
    def __init__(self, folder: Path, key: str, me: str) -> None:
        self.folder = Path(folder)
        self.key = key
        self.me = me.lower()

    # ── status ──
    def write_status(self, status: dict) -> None:
        write_signed(self.folder / "pcs" / f"{self.me}.json", self.key,
                     {**status, "pc": self.me, "updated": _now(), "at": time.time()})

    def statuses(self) -> list[dict]:
        found = []
        for path in sorted((self.folder / "pcs").glob("*.json")):
            body = read_signed(path, self.key)
            if body is not None:
                body["away"] = time.time() - float(body.get("at") or 0) > STALE_SECONDS
                found.append(body)
        return found

    # ── lessons ──
    def share_lessons(self, mine: list[dict]) -> None:
        write_signed(self.folder / "lessons" / f"{self.me}.json", self.key, {"pc": self.me, "lessons": mine[-60:]})

    def others_lessons(self) -> list[dict]:
        found = []
        for path in sorted((self.folder / "lessons").glob("*.json")):
            if path.stem.lower() == self.me:
                continue
            body = read_signed(path, self.key)
            if body is not None:
                found += [x for x in body.get("lessons") or [] if isinstance(x, dict) and x.get("tool")]
        return found

    # ── jobs ──
    def hand_off(self, to: str, text: str, chat_id: int, user_id: int) -> str:
        job_id = uuid.uuid4().hex[:12]
        write_signed(self.folder / "jobs" / f"{job_id}.json", self.key,
                     {"id": job_id, "from": self.me, "to": to.lower(), "text": text[:MAX_JOB_CHARS],
                      "chat_id": chat_id, "user_id": user_id, "created": _now()})
        return job_id

    def take_jobs(self) -> list[dict]:
        """Jobs for this PC, claimed so no other PC takes them too (the file is renamed first)."""
        taken = []
        for path in sorted((self.folder / "jobs").glob("*.json")):
            body = read_signed(path, self.key)
            if body is None or str(body.get("to", "")).lower() != self.me:
                continue
            claimed = path.with_name(f"{path.stem}.taken-{self.me}")
            try:
                os.replace(path, claimed)
            except OSError:
                continue  # someone else has it
            taken.append(body)
        return taken

    def write_result(self, job: dict, ok: bool, summary: str, task_id: int) -> None:
        write_signed(self.folder / "results" / f"{job['id']}.json", self.key,
                     {"id": job["id"], "from": self.me, "to": job.get("from"), "ok": ok, "summary": summary[:3000],
                      "task_id": task_id, "chat_id": job.get("chat_id"), "user_id": job.get("user_id"),
                      "finished": _now()})

    def take_results(self) -> list[dict]:
        """Results of jobs this PC handed off; each is read once."""
        found = []
        for path in sorted((self.folder / "results").glob("*.json")):
            body = read_signed(path, self.key)
            if body is None or str(body.get("to", "")).lower() != self.me:
                continue
            try:
                os.replace(path, path.with_name(path.stem + ".read"))
            except OSError:
                continue
            found.append(body)
        return found


def merge_lessons(mine: list[dict], theirs: list[dict], keep: int = 60) -> list[dict]:
    """Add the other PCs' lessons that this PC does not have yet (same tool and error start = the same)."""
    seen = {(x.get("tool"), str(x.get("error", ""))[:60]) for x in mine}
    added = [dict(x, shared=True) for x in theirs if (x.get("tool"), str(x.get("error", ""))[:60]) not in seen]
    return (mine + added)[-keep:]
