import asyncio

import pytest

from deskagent.core.errors import (
    ErrorClass, LockTimeout, OperationCancelled, PermissionDenied, TransientError, classify,
)


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (TimeoutError(), ErrorClass.TRANSIENT),
        (ConnectionResetError(), ErrorClass.TRANSIENT),
        (PermissionError(), ErrorClass.PERMISSION),
        (FileNotFoundError(), ErrorClass.ENVIRONMENT),
        (ValueError(), ErrorClass.LOGIC),
        (asyncio.CancelledError(), ErrorClass.CANCELLED),
        (RuntimeError(), ErrorClass.FATAL),
        (LockTimeout(), ErrorClass.TRANSIENT),
        (PermissionDenied(), ErrorClass.PERMISSION),
        (OperationCancelled(), ErrorClass.CANCELLED),
    ],
)
def test_classification(exc, expected):
    assert classify(exc) is expected


def test_only_transient_errors_are_retryable():
    assert TransientError().retryable
    assert not PermissionDenied().retryable
