"""Error types and classification used for recovery decisions."""

from __future__ import annotations

import asyncio
from enum import StrEnum


class ErrorClass(StrEnum):
    TRANSIENT = "transient"      # retry with back-off (timeouts, network blips)
    ENVIRONMENT = "environment"  # missing file/app/window: re-plan or ask user
    LOGIC = "logic"              # plan or verification failed: re-plan
    PERMISSION = "permission"    # denied by user/policy/OS: stop, never bypass
    CANCELLED = "cancelled"      # stop/pause/emergency stop
    FATAL = "fatal"              # unknown or unrecoverable: stop the task


RETRYABLE = frozenset({ErrorClass.TRANSIENT})


class AgentError(Exception):
    error_class: ErrorClass = ErrorClass.FATAL

    @property
    def retryable(self) -> bool:
        return self.error_class in RETRYABLE


class TransientError(AgentError):
    error_class = ErrorClass.TRANSIENT


class EnvironmentProblem(AgentError):
    error_class = ErrorClass.ENVIRONMENT


class VerificationFailed(AgentError):
    error_class = ErrorClass.LOGIC


class InvalidTransition(AgentError):
    error_class = ErrorClass.LOGIC


class PermissionDenied(AgentError):
    error_class = ErrorClass.PERMISSION


class ApprovalRequired(PermissionDenied):
    """An action that needs the user's yes first (sending, paying, deleting, submitting…)."""

    def __init__(self, message: str, *, action_type: str = "external", summary: str = "",
                 details: dict | None = None) -> None:
        super().__init__(message)
        self.action_type = action_type      # write | destructive | external | financial | security
        self.summary = summary or message
        self.details = details or {}


class ApprovalDenied(PermissionDenied):
    """The user said no (or did not answer). The agent must not try another way around it."""


class ApprovalTimedOut(ApprovalDenied):
    """Nobody answered in time. That action is skipped, and an unattended task carries on with the rest (3.0); an
    explicit no still stops the task."""


class TaskLimitReached(AgentError):
    """A task used up its time or step allowance; it stops instead of carrying on."""
    error_class = ErrorClass.FATAL


class OperationCancelled(AgentError):
    error_class = ErrorClass.CANCELLED


class EmergencyStopActive(OperationCancelled):
    """Raised when something tries to take desktop control during an emergency stop."""


class LockTimeout(TransientError):
    """The desktop-control lock was not free within the timeout."""


class SecretStoreUnavailable(EnvironmentProblem):
    """No secure OS credential store could be found."""


def classify(exc: BaseException) -> ErrorClass:
    """Map any exception to an ``ErrorClass``. Order matters: specific first."""
    if isinstance(exc, AgentError):
        return exc.error_class
    if isinstance(exc, asyncio.CancelledError):
        return ErrorClass.CANCELLED
    if isinstance(exc, PermissionError):
        return ErrorClass.PERMISSION
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return ErrorClass.TRANSIENT
    if isinstance(exc, (FileNotFoundError, NotADirectoryError, IsADirectoryError)):
        return ErrorClass.ENVIRONMENT
    if isinstance(exc, (ValueError, KeyError, TypeError)):
        return ErrorClass.LOGIC
    return ErrorClass.FATAL
