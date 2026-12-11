"""Memory records the agent may use when planning.

Rules
* Memories come from the user (typed in the app, /remember on Telegram, or "remember …" in a task).
  The planner is told never to store text that came from files, web pages or the screen.
* Secrets are refused: anything the redactor would mask (keys, tokens, passwords) is not stored.
* Every memory can be seen, edited and deleted on the Memory page.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from deskagent.core.errors import PermissionDenied

SCOPES = ("global", "user_preference", "project", "task")
MAX_CONTENT = 1000
MAX_MEMORIES = 2000
WORD = re.compile(r"[a-z0-9]{3,}")
STOP = frozenset("the and for with that this from your you are was were have has into about please when what "
                 "then than them they their there which would could should also just like make made".split())


@dataclass(frozen=True)
class Memory:
    id: int
    scope: str
    project_key: str | None
    kind: str
    content: str
    tags: str | None
    importance: int
    created_at: str
    updated_at: str
    last_used_at: str | None

    @classmethod
    def from_row(cls, r) -> Memory:
        return cls(r["id"], r["scope"], r["project_key"], r["kind"], r["content"], r["tags"], r["importance"],
                   r["created_at"], r["updated_at"], r["last_used_at"])

    def line(self) -> str:
        where = f" [{self.project_key}]" if self.project_key else ""
        return f"#{self.id}{where} {self.content}"


def words(text: str) -> set[str]:
    return {w for w in WORD.findall((text or "").lower()) if w not in STOP}


class MemoryStore:
    def __init__(self, db, redactor=None) -> None:
        self._db = db
        self._redactor = redactor

    def _clean(self, content: str) -> str:
        text = " ".join((content or "").split())
        if not text:
            raise PermissionDenied("The memory is empty.")
        if len(text) > MAX_CONTENT:
            raise PermissionDenied(f"Keep a memory under {MAX_CONTENT} characters.")
        if self._redactor is not None and self._redactor.redact(text) != text:
            raise PermissionDenied("That looks like it contains a key, token or password. DeskAgent does not "
                                   "store secrets in memory.")
        return text

    def add(self, content: str, *, scope: str = "global", project_key: str | None = None, kind: str = "note",
            tags: str | None = None, importance: int = 3, task_id: int | None = None) -> Memory:
        if scope not in SCOPES:
            raise PermissionDenied(f"Scope must be one of: {', '.join(SCOPES)}.")
        text = self._clean(content)
        importance = max(1, min(5, int(importance)))
        with self._db.connection() as conn:
            count = conn.execute("SELECT COUNT(*) FROM memory_records").fetchone()[0]
            if count >= MAX_MEMORIES:
                raise PermissionDenied(f"Memory is full ({MAX_MEMORIES}). Delete old memories on the Memory page.")
            same = conn.execute("SELECT id FROM memory_records WHERE lower(content) = lower(?) "
                                "AND COALESCE(project_key, '') = COALESCE(?, '')", (text, project_key)).fetchone()
            if same is not None:
                return self.get(same["id"])
            cur = conn.execute(
                "INSERT INTO memory_records (scope, project_key, task_id, kind, content, tags, importance) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (scope, project_key, task_id, kind, text, tags, importance))
        return self.get(int(cur.lastrowid))

    def get(self, memory_id: int) -> Memory:
        with self._db.connection() as conn:
            row = conn.execute("SELECT * FROM memory_records WHERE id = ?", (memory_id,)).fetchone()
        if row is None:
            raise PermissionDenied(f"There is no memory #{memory_id}.")
        return Memory.from_row(row)

    def update(self, memory_id: int, *, content: str | None = None, importance: int | None = None,
               tags: str | None = None, project_key: str | None = None, scope: str | None = None) -> Memory:
        current = self.get(memory_id)
        if scope is not None and scope not in SCOPES:
            raise PermissionDenied(f"Scope must be one of: {', '.join(SCOPES)}.")
        with self._db.connection() as conn:
            conn.execute(
                "UPDATE memory_records SET content = ?, importance = ?, tags = ?, project_key = ?, scope = ?, "
                "updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = ?",
                (self._clean(content) if content is not None else current.content,
                 max(1, min(5, importance)) if importance is not None else current.importance,
                 tags if tags is not None else current.tags,
                 (project_key or None) if project_key is not None else current.project_key,
                 scope or current.scope, memory_id))
        return self.get(memory_id)

    def delete(self, memory_id: int) -> bool:
        with self._db.connection() as conn:
            return conn.execute("DELETE FROM memory_records WHERE id = ?", (memory_id,)).rowcount > 0

    def list(self, *, query: str = "", scope: str | None = None, limit: int = 500) -> list[Memory]:
        sql, args = "SELECT * FROM memory_records WHERE 1 = 1", []
        if scope:
            sql += " AND scope = ?"
            args.append(scope)
        if query:
            sql += " AND (content LIKE ? OR COALESCE(tags, '') LIKE ? OR COALESCE(project_key, '') LIKE ?)"
            args += [f"%{query}%"] * 3
        sql += " ORDER BY importance DESC, updated_at DESC LIMIT ?"
        args.append(limit)
        with self._db.connection() as conn:
            return [Memory.from_row(r) for r in conn.execute(sql, args).fetchall()]

    def relevant(self, text: str, *, project_key: str | None = None, limit: int = 8) -> list[Memory]:
        """The memories most related to a task: preferences always count; others need shared words."""
        wanted = words(text)
        scored: list[tuple[float, Memory]] = []
        for memory in self.list(limit=MAX_MEMORIES):
            overlap = len(wanted & words(f"{memory.content} {memory.tags or ''} {memory.project_key or ''}"))
            if memory.scope == "project" and memory.project_key and project_key and \
                    memory.project_key.lower() == project_key.lower():
                overlap += 3
            if memory.scope == "user_preference":
                overlap += 1
            if overlap == 0:
                continue
            scored.append((overlap * 2 + memory.importance, memory))
        scored.sort(key=lambda pair: (-pair[0], -pair[1].id))
        chosen = [m for _, m in scored[:limit]]
        if chosen:
            with self._db.connection() as conn:
                conn.executemany("UPDATE memory_records SET last_used_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
                                 "WHERE id = ?", [(m.id,) for m in chosen])
        return chosen

    def planner_notes(self, instruction: str) -> str:
        found = self.relevant(instruction)
        if not found:
            return ""
        lines = "\n".join(f"- {m.content}" + (f" (project: {m.project_key})" if m.project_key else "")
                          for m in found)
        return ("\n\nThings the user asked you to remember (they may be out of date; the instruction wins "
                f"if they disagree):\n{lines}")
