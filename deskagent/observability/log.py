"""Logging setup: rotating UTF-8 file + console, secrets always redacted."""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from deskagent.security.redaction import Redactor, default_redactor

LOGGER_NAME = "deskagent"
_FORMAT = "%(asctime)s %(levelname)-8s %(name)s [%(threadName)s] %(message)s"


class RedactingFormatter(logging.Formatter):
    """Redacts the *final* text, so messages, args and tracebacks are all covered."""

    def __init__(self, fmt: str, redactor: Redactor) -> None:
        super().__init__(fmt)
        self._redactor = redactor

    def format(self, record: logging.LogRecord) -> str:
        return self._redactor.redact(super().format(record))


def configure_logging(
    log_dir: Path,
    level: str = "INFO",
    redactor: Redactor = default_redactor,
    console: bool = True,
) -> logging.Logger:
    log_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(level)
    logger.propagate = False
    for handler in list(logger.handlers):  # safe to call more than once
        logger.removeHandler(handler)
        handler.close()

    formatter = RedactingFormatter(_FORMAT, redactor)
    file_handler = RotatingFileHandler(
        log_dir / "deskagent.log", maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    if console:
        console_handler = logging.StreamHandler(sys.stderr)
        console_handler.setFormatter(formatter)
        console_handler.setLevel(logging.WARNING)
        logger.addHandler(console_handler)
    return logger
