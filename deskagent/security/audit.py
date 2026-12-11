"""Append-only audit trail of everything security-relevant."""

from __future__ import annotations

import json
import logging
from typing import Any, Literal

from deskagent.database.connection import Database
from deskagent.security.redaction import Redactor, default_redactor

log = logging.getLogger("deskagent.audit")

Outcome = Literal["success", "failure", "denied", "pending"]


class AuditLog:
    def __init__(self, db: Database, redactor: Redactor = default_redactor) -> None:
        self._db = db
        self._redactor = redactor

    def record(
        self,
        action: str,
        *,
        actor: str = "system",
        source: str = "engine",
        target: str | None = None,
        outcome: Outcome = "success",
        details: dict[str, Any] | None = None,
    ) -> int:
        if not action:
            raise ValueError("action is required")
        details_json = None
        if details:
            details_json = self._redactor.redact(json.dumps(details, default=str))
        target = self._redactor.redact(target) if target else target
        with self._db.connection() as conn:
            cur = conn.execute(
                "INSERT INTO audit_logs (actor, source, action, target, outcome, details_json) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (actor, source, action, target, outcome, details_json),
            )
        log.info("audit %s actor=%s source=%s outcome=%s", action, actor, source, outcome)
        return int(cur.lastrowid)

    def recent(self, limit: int = 50, action: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM audit_logs"
        params: list[Any] = []
        if action:
            sql += " WHERE action = ?"
            params.append(action)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, min(limit, 1000)))
        with self._db.connection() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]
