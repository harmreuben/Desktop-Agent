"""Live Microsoft Excel (Windows, Excel installed): recalculate, verify, export to PDF.

Excel runs invisibly in its own instance, never touching workbooks you have open.
Macros are force-disabled before anything is opened, and external links are not updated.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from deskagent.core.errors import EnvironmentProblem

MSO_AUTOMATION_SECURITY_FORCE_DISABLE = 3
EXCEL_ERRORS = ("#DIV/0!", "#N/A", "#NAME?", "#NULL!", "#NUM!", "#REF!", "#VALUE!", "#SPILL!", "#CALC!")


def excel_installed() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg

        import importlib.util

        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Excel.Application\CLSID"):
            pass
        return importlib.util.find_spec("xlwings") is not None
    except (OSError, ImportError):
        return False


def _start_excel(xw):
    """A hidden Excel. Windows sometimes refuses the first start ("Server execution failed") while another
    Excel is still closing or busy; one more try after a short wait usually works."""
    import time

    try:
        return xw.App(visible=False, add_book=False)
    except Exception as exc:  # noqa: BLE001
        if "Server execution failed" not in str(exc) and "-2146959355" not in str(exc):
            raise
        time.sleep(3)
        try:
            return xw.App(visible=False, add_book=False)
        except Exception as again:  # noqa: BLE001
            raise EnvironmentProblem("Windows would not start Excel in the background. Close any Excel windows "
                                     "(and any Excel waiting on a sign-in or repair box), or end EXCEL.EXE in "
                                     "Task Manager, then try again.") from again


def recalculate(path: Path, export_pdf: Path | None = None) -> dict[str, Any]:
    """Open in a hidden Excel, recalculate everything, save, report any error cells, optionally export PDF."""
    if not excel_installed():
        raise EnvironmentProblem("Microsoft Excel is not installed on this computer, so live recalculation is "
                                 "not available. DeskAgent's own formula check is used instead.")
    import pythoncom
    import xlwings as xw

    pythoncom.CoInitialize()
    app = None
    try:
        app = _start_excel(xw)
        app.display_alerts = False
        app.screen_updating = False
        app.api.AutomationSecurity = MSO_AUTOMATION_SECURITY_FORCE_DISABLE
        book = app.books.open(str(path), update_links=False, read_only=False)
        used = None
        try:
            app.calculate()
            errors = []
            for sheet in book.sheets:
                used = sheet.used_range
                values = used.options(err_to_str=True).value  # default turns #DIV/0! etc. into None
                if values is None:
                    continue
                if not isinstance(values, list):
                    values = [[values]]
                elif values and not isinstance(values[0], list):
                    values = [values]
                for r, row in enumerate(values):
                    for c, value in enumerate(row):
                        if isinstance(value, str) and value in EXCEL_ERRORS:
                            address = used[r, c].address.replace("$", "")
                            errors.append(f"{sheet.name}!{address} = {value}")
            book.save()
            if export_pdf is not None:
                book.to_pdf(str(export_pdf))
        finally:
            book.close()
            used = sheet = book = None  # drop COM references before Excel quits
        return {"errors": errors, "pdf": str(export_pdf) if export_pdf else None}
    except EnvironmentProblem:
        raise
    except Exception as exc:
        raise EnvironmentProblem(f"Excel could not recalculate {path.name}: {exc}") from exc
    finally:
        if app is not None:
            try:
                app.quit()
            except Exception:
                try:
                    app.kill()
                except Exception:
                    pass
            app = None
        import gc

        gc.collect()  # release remaining proxies while COM is still initialised
        pythoncom.CoUninitialize()
