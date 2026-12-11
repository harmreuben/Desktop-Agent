"""Timestamps in one format everywhere (matches the SQLite defaults)."""

from datetime import datetime, timezone


def utc_now_iso() -> str:
    """UTC timestamp like ``2026-11-30T16:34:12.345Z``."""
    now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"
