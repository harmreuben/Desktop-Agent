import json
from pathlib import Path

import pandas as pd
import pytest
from openpyxl import load_workbook

from deskagent.core.errors import EnvironmentProblem, PermissionDenied
from deskagent.core.task_state import TaskStatus
from deskagent.office import files as office_files
from deskagent.office.formula import FormulaError, check_formula, evaluate
from deskagent.orchestration.engine import AgentEngine
from deskagent.security.file_access import default_policy
from deskagent.tools.base import ToolContext
from deskagent.tools.builtin import default_registry
from deskagent.tools.office import register_office_tools
from tests.integration.test_tools_and_planner import ScriptedLLM

SALES = pd.DataFrame({
    "Invoice": ["INV-1", "INV-2", "INV-3", "INV-4", "INV-5", "INV-5"],
    "Customer": ["Acme", "Beta", "Acme", "Cobalt", "Beta", "Beta"],
    "Amount": [1200.5, 800, 450.25, 3000, 99.99, 99.99],
    "Status": ["Paid", "Unpaid", "Unpaid", "Paid", "Unpaid", "Unpaid"],
})


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "home"
    (h / "Documents").mkdir(parents=True)
    SALES.to_excel(h / "Documents" / "sales.xlsx", index=False)
    SALES.to_csv(h / "Documents" / "sales.csv", index=False)
    pd.DataFrame({"Invoice": ["INV-1", "INV-2"], "Paid on": ["2026-11-02", "2026-11-09"]}).to_excel(
        h / "Documents" / "payments.xlsx", index=False)
    return h


@pytest.fixture
def tctx(home, tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    return ToolContext(policy=default_policy(home, ws, tmp_path / "data"), workspace=ws, home=home)


def run(name, args, tctx):
    tool = register_office_tools(default_registry(), live_excel=False).get(name)
    parsed = tool.parse_args(args)
    result = tool.run(parsed, tctx)
    return result, tool.verify(parsed, result, tctx)


def copy_of(tctx, name="Documents/sales.xlsx"):
    result, ok = run("excel.working_copy", {"path": name}, tctx)
    assert ok
    return result.data["output_path"]

# ───────────── formulas ─────────────


@pytest.mark.parametrize("bad", ["SUM(A1:A3)", "=WEBSERVICE(\"http://x\")", "=[other.xlsx]Sheet1!A1",
                                 "=HYPERLINK(\"http://evil\")", "=SUM(A1:A3", "=CALL(\"kernel32\")",
                                 "='C:\\\\secret\\\\[x.xlsx]S'!A1"])
def test_unsafe_or_broken_formulas_refused(bad):
    with pytest.raises(FormulaError):
        check_formula(bad)


def test_evaluator():
    cells = {("S", "A1"): 10, ("S", "A2"): 20.5, ("S", "A3"): None, ("S", "A4"): "x",
             ("S", "B1"): "Paid", ("S", "B2"): "Unpaid", ("S", "B3"): "unpaid", ("S", "B4"): "Paid",
             ("S", "C1"): 100, ("S", "C2"): 50, ("S", "C3"): 25, ("S", "C4"): 1500}
    read = lambda s, r: cells.get((s, r))  # noqa: E731
    assert evaluate("=SUM(A1:A4)", "S", read) == 30.5
    assert evaluate("=AVERAGE(A1:A4)", "S", read) == 15.25
    assert evaluate("=COUNTA(A1:A4)", "S", read) == 3 and evaluate("=COUNT(A1:A4)", "S", read) == 2
    assert evaluate("=MAX(C1:C4)", "S", read) == 1500
    assert evaluate('=SUMIF(B1:B4,"Unpaid",C1:C4)', "S", read) == 75
    assert evaluate('=COUNTIF(C1:C4,">99")', "S", read) == 2
    assert evaluate("=ROUND(A2*3,0)", "S", read) == 62
    assert evaluate("=(C1+C2)/2", "S", read) == 75
    assert evaluate("=VLOOKUP(1,A1:B4,2,FALSE)", "S", read) is None  # left for Excel

# ───────────── originals and the workspace ─────────────


def test_working_copy_leaves_original_untouched(tctx, home):
    original = home / "Documents" / "sales.xlsx"
    before = office_files.sha256(original)
    copy = copy_of(tctx)
    assert Path(copy).parent == tctx.workspace and "working copy" in copy
    run("excel.set_formula", {"path": copy, "cell": "C10", "formula": "=SUM(C2:C7)"}, tctx)
    run("excel.format", {"path": copy, "cell_range": "A1:D7", "number_format": "currency",
                         "number_columns": ["Amount"]}, tctx)
    assert office_files.sha256(original) == before


def test_originals_cannot_be_edited_directly(tctx):
    with pytest.raises(PermissionDenied, match="working_copy"):
        run("excel.set_formula", {"path": "Documents/sales.xlsx", "cell": "C10", "formula": "=1"}, tctx)


def test_csv_working_copy_becomes_xlsx(tctx):
    copy = copy_of(tctx, "Documents/sales.csv")
    assert copy.endswith(".xlsx") and load_workbook(copy)["Data"].max_row == 7


def test_new_files_never_overwrite(tctx):
    args = {"path": "out.xlsx", "sheets": [{"name": "S", "rows": [["a"], [1]]}]}
    assert run("excel.create", args, tctx)[1]
    with pytest.raises(PermissionDenied, match="already exists"):
        run("excel.create", args, tctx)


def test_every_edit_makes_a_backup(tctx):
    copy = copy_of(tctx)
    result, ok = run("excel.write_cells", {"path": copy, "sheet": "Notes", "rows": [["Checked by", "DeskAgent"]]}, tctx)
    assert ok and Path(result.data["backup_path"]).exists()
    assert ".backups" in result.data["backup_path"]
    with pytest.raises(PermissionDenied):
        run("excel.write_cells", {"path": result.data["backup_path"], "sheet": "x", "rows": [[1]]}, tctx)

# ───────────── reading ─────────────


def test_inspect_read_analyse(tctx):
    result, ok = run("excel.inspect", {"path": "Documents/sales.xlsx"}, tctx)
    assert ok and "6 data row(s)" in result.observation and "Amount" in result.observation
    result, ok = run("excel.read", {"path": "Documents/sales.xlsx", "cell_range": "A1:C3"}, tctx)
    assert ok and "INV-2 | Beta | 800" in result.observation
    result, ok = run("excel.analyse", {"path": "Documents/sales.csv"}, tctx)
    assert ok and "1 exact duplicate" in result.observation and "total 5,650.73" in result.observation

# ───────────── editing ─────────────


def test_formula_reports_computed_value_and_blocks_unsafe(tctx):
    copy = copy_of(tctx)
    result, ok = run("excel.set_formula", {"path": copy, "cell": "C9", "formula": '=SUMIF(D2:D7,"Unpaid",C2:C7)',
                                           "number_format": "currency"}, tctx)
    assert ok and "1,450.23" in result.observation
    with pytest.raises(FormulaError):
        run("excel.set_formula", {"path": copy, "cell": "C10", "formula": '=WEBSERVICE("http://x")'}, tctx)


def test_format_conditional_sort(tctx):
    copy = copy_of(tctx)
    _, ok = run("excel.format", {"path": copy, "cell_range": "A1:D7"}, tctx)
    assert ok
    _, ok = run("excel.conditional_format", {"path": copy, "cell_range": "D2:D7", "rule": "equal",
                                             "value": "Unpaid", "color": "#F4B183"}, tctx)
    assert ok
    result, ok = run("excel.sort", {"path": copy, "cell_range": "A1:D7", "by_column": "Amount",
                                    "descending": True}, tctx)
    assert ok and result.data["first"][2] == 3000
    run("excel.set_formula", {"path": copy, "cell": "E2", "formula": "=C2*2"}, tctx)
    with pytest.raises(EnvironmentProblem, match="formulas"):
        run("excel.sort", {"path": copy, "cell_range": "A1:E7", "by_column": "Amount"}, tctx)


def test_query_dedupe_pivot_chart(tctx):
    copy = copy_of(tctx)
    result, ok = run("excel.query", {"path": copy, "conditions": [{"column": "status", "op": "equals", "value": "unpaid"}],
                                     "output_sheet": "Unpaid", "sort_by": "Amount", "descending": True}, tctx)
    assert ok and result.data["matches"] == 4 and "INV-2" in result.observation
    result, ok = run("excel.remove_duplicates", {"path": copy}, tctx)
    assert ok and result.data["removed"] == 1
    result, ok = run("excel.pivot", {"path": copy, "rows": "Customer", "values": "Amount"}, tctx)
    assert result.ok and "Acme" in result.observation and result.data["groups"] == 3
    _, ok = run("excel.chart", {"path": copy, "sheet": "Summary table", "data_range": "A3:B6",
                                "title": "Sales by customer"}, tctx)
    assert ok
    with pytest.raises(EnvironmentProblem, match="already exists"):
        run("excel.query", {"path": copy, "conditions": [], "output_sheet": "Unpaid"}, tctx)


def test_merge_and_export(tctx):
    result, ok = run("excel.merge", {"left": "Documents/sales.xlsx", "right": "Documents/payments.xlsx",
                                     "on": "Invoice", "output": "joined.xlsx"}, tctx)
    assert ok and result.data["rows"] == 6 and "Paid on" in result.data["columns"]
    result, ok = run("excel.export_csv", {"path": "Documents/sales.xlsx", "output": "sales export.csv"}, tctx)
    assert ok and Path(result.data["output_path"]).read_text(encoding="utf-8-sig").startswith("Invoice,")

# ───────────── report ─────────────


def test_report_end_to_end(tctx, home):
    before = office_files.sha256(home / "Documents" / "sales.xlsx")
    result, ok = run("excel.create_report", {
        "source": "Documents/sales.xlsx", "output": "November sales report.xlsx", "title": "November sales",
        "total_columns": ["Amount"], "group_by": "Customer",
        "filters": [{"label": "Unpaid invoices", "conditions": [{"column": "Status", "value": "Unpaid"}]},
                    {"label": "Large invoices", "conditions": [{"column": "Amount", "op": "at_least", "value": 1000}]}],
    }, tctx)
    assert ok, result.observation
    figures = result.data["figures"]
    assert figures["Total Amount"] == 5650.73 and figures["Unpaid invoices: count"] == 4
    assert figures["Unpaid invoices: total Amount"] == 1450.23 and figures["Large invoices: count"] == 2
    assert figures["Customer Beta: total Amount"] == 999.98
    wb = load_workbook(result.data["output_path"])
    assert wb.sheetnames == ["Summary", "Data", "Unpaid invoices", "Large invoices"]
    summary = wb["Summary"]
    assert summary["B6"].value.startswith("=SUM(Data!C2:C7")  # live formulas, not pasted numbers
    assert len(summary._charts) == 1
    assert "All figures verified" in result.observation
    assert office_files.sha256(home / "Documents" / "sales.xlsx") == before

# ───────────── documents ─────────────


def test_word_powerpoint_pdf(tctx):
    result, ok = run("word.create", {"output": "memo.docx", "title": "Sales memo", "sections": [
        {"heading": "Summary", "paragraphs": ["Total sales were 5,650.73."], "bullets": ["4 unpaid invoices"],
         "table": {"header": ["Customer", "Total"], "rows": [["Acme", 1650.75], ["Beta", 999.98]]}}]}, tctx)
    assert ok
    result, ok = run("document.read", {"path": result.data["output_path"]}, tctx)
    assert ok and "# Summary" in result.observation and "• 4 unpaid invoices" in result.observation
    assert "Acme | 1650.75" in result.observation

    result, ok = run("powerpoint.create", {"output": "deck.pptx", "title": "November", "subtitle": "Sales",
                                           "slides": [{"title": "Totals", "bullets": ["5,650.73 total", "4 unpaid"],
                                                       "notes": "Mention Beta"}]}, tctx)
    assert ok and result.data["slides"] == 2
    result, _ = run("document.read", {"path": result.data["output_path"]}, tctx)
    assert "[Slide 2]" in result.observation and "(notes) Mention Beta" in result.observation

    from pypdf import PdfWriter

    for name, pages in (("a.pdf", 2), ("b.pdf", 3)):
        writer = PdfWriter()
        for _ in range(pages):
            writer.add_blank_page(200, 200)
        with open(tctx.home / "Documents" / name, "wb") as fh:
            writer.write(fh)
    result, ok = run("pdf.merge", {"paths": ["Documents/a.pdf", "Documents/b.pdf"], "output": "both.pdf"}, tctx)
    assert ok and result.data["pages"] == 5
    result, ok = run("document.read", {"path": "Documents/a.pdf"}, tctx)
    assert ok and "scanned PDF" in result.observation

# ───────────── engine ─────────────


def test_agent_builds_report_and_records_the_file(ctx, home):
    plan = json.dumps({"goal": "report", "steps": [
        {"description": "Look at the workbook", "tool": "excel.analyse", "arguments": {"path": "Documents/sales.xlsx"}},
        {"description": "Build the report", "tool": "excel.create_report", "arguments": {
            "source": "Documents/sales.xlsx", "output": "Sales report.xlsx", "title": "Sales",
            "total_columns": ["Amount"],
            "filters": [{"label": "Unpaid invoices", "conditions": [{"column": "Status", "value": "Unpaid"}]}]}}]})
    llm = ScriptedLLM(plan, "Total sales 5,650.73; 4 unpaid invoices worth 1,450.23. Report saved.")
    engine = AgentEngine(ctx, lambda: llm, home=home,
                         policy=default_policy(home, ctx.settings.resolved_workspace_dir, ctx.settings.resolved_data_dir))
    assert "excel.create_report" in engine.registry.names()
    task = ctx.tasks.create_task("Analyse the sales workbook and prepare a report", "desktop")
    done = engine.run_task(task.id)
    assert done.status == TaskStatus.COMPLETED, done.error_message
    [record] = ctx.tasks.files(task.id, "output")
    assert record["path"].endswith("Sales report.xlsx") and record["sha256"] and record["size_bytes"] > 0
    assert "excel.working_copy" in llm.calls[0][0].content  # planner told how to protect originals


def test_live_excel_tool_only_when_excel_installed():
    names = register_office_tools(default_registry(), live_excel=False).names()
    assert "excel.recalculate" not in names
    assert "excel.recalculate" in register_office_tools(default_registry(), live_excel=True).names()


def test_open_file_shows_document(tmp_path, home):
    from deskagent.core.desktop_lock import DesktopControlLock
    from deskagent.tools.desktop import register_desktop_tools
    from tests.fakes import FakeDesktop

    fake = FakeDesktop()
    ctx = ToolContext(policy=default_policy(home, tmp_path / "ws", tmp_path / "d"), workspace=tmp_path / "ws",
                      home=home, desktop=fake, desktop_lock=DesktopControlLock())
    tool = register_desktop_tools(default_registry()).get("desktop.open_file")
    result = tool.run(tool.parse_args({"path": "Documents/sales.xlsx"}), ctx)
    assert result.ok and tool.verify(tool.parse_args({"path": "Documents/sales.xlsx"}), result, ctx)
    (home / "Documents" / "run.bat").write_text("x")
    with pytest.raises(PermissionDenied, match="would run a program"):
        tool.run(tool.parse_args({"path": "Documents/run.bat"}), ctx)
    (home / "Documents" / "clip.mp4").write_bytes(b"\0")  # 3.0: any file that does not run something opens
    fake.launchable[str((home / "Documents" / "clip.mp4").resolve())] = ("clip.mp4 - Media Player", "player.exe")
    assert tool.run(tool.parse_args({"path": "Documents/clip.mp4"}), ctx).ok


def test_inspect_counts_charts_that_are_in_the_saved_file(tmp_path):
    """Tasks #61 and #62 were told "0 charts" for workbooks that had them: openpyxl drops charts when it reads."""
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, Reference

    from deskagent.office import excel

    path = tmp_path / "charts.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "Ledger"
    for row in (["item", "qty"], ["a", 1], ["b", 2]):
        ws.append(row)
    for top in (2, 22):
        chart = BarChart()
        chart.add_data(Reference(ws, min_col=2, min_row=1, max_row=3), titles_from_data=True)
        ws.add_chart(chart, f"E{top}")
    wb.create_sheet("Empty").append(["x"])
    wb.save(path)
    sheets = {s["name"]: s["charts"] for s in excel.inspect(path)["sheets"]}
    assert sheets == {"Ledger": 2, "Empty": 0}
    assert excel.chart_counts(tmp_path / "missing.xlsx") == {}
