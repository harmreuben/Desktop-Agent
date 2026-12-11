import os

# Render off-screen so tests never pop up windows (works on Windows and Linux).
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app
    # Tear the test windows down in an orderly way while Qt is still fully alive. Leaving them for Python's
    # shutdown can crash the interpreter after all tests passed (a known PySide6 exit-order problem).
    import gc

    for widget in app.topLevelWidgets():
        widget.close()
        widget.deleteLater()
    app.processEvents()
    gc.collect()
    app.processEvents()


@pytest.fixture
def yes():
    """Stands in for the 'Are you sure?' dialog: always answers Yes."""
    return lambda *_args: True


@pytest.fixture
def no():
    return lambda *_args: False
