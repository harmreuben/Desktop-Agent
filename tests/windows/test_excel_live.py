"""Live Microsoft Excel: recalculation, error detection, PDF export. Skipped when Excel is not installed.
Excel runs hidden; nothing appears on screen and your open workbooks are not touched."""

from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook

pytestmark = pytest.mark.windows


@pytest.fixture(scope="module")
def excel():
    from deskagent.office.excel_live import excel_installed

    if not excel_installed():
        pytest.skip("Microsoft Excel is not installed")
    from deskagent.office import excel_live

    return excel_live


def test_recalculate_finds_errors_and_saves_results(excel, tmp_path):
    path = tmp_path / "calc.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append(["Amount"])
    for value in (100, 250.5, 49.5):
        ws.append([value])
    ws["B1"] = "=SUM(A2:A4)"
    ws["B2"] = "=VLOOKUP(250.5,A2:A4,1,FALSE)"  # beyond DeskAgent's own evaluator: Excel must compute it
    ws["B3"] = "=1/0"
    wb.save(path)

    result = excel.recalculate(path, export_pdf=tmp_path / "calc.pdf")
    assert result["errors"] == ["Sheet!B3 = #DIV/0!"]
    values = load_workbook(path, data_only=True).active
    assert values["B1"].value == 400 and values["B2"].value == 250.5  # cached by Excel, readable without it
    assert Path(result["pdf"]).stat().st_size > 1000
