"""Excel, Word, PowerPoint and PDF tools.

Reading works on any file the file policy allows. Creating writes new files in the
workspace. Editing works on workspace files only (use excel.working_copy for your own
files) and backs the file up first. Every tool re-opens the result to verify it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from openpyxl import load_workbook
from pydantic import BaseModel, ConfigDict, Field, model_validator

from deskagent.core.errors import EnvironmentProblem
from deskagent.office import documents, excel
from deskagent.office import files as office_files
from deskagent.office.files import SPREADSHEET, WRITABLE_SPREADSHEET
from deskagent.office.report import create_report
from deskagent.tools.base import Tool, ToolArgs, ToolContext, ToolRegistry, ToolResult

PATH_HELP = "File path, e.g. Documents\\sales.xlsx or C:\\Users\\me\\Documents\\sales.xlsx"
OUT_HELP = "New file name; relative names are created in the DeskAgent workspace"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _fmt_rows(rows: list[list[Any]], limit: int = 15) -> str:
    shown = rows[:limit]
    text = "\n".join(" | ".join("" if v is None else str(v) for v in row) for row in shown)
    return text + (f"\n… {len(rows) - limit} more row(s)" if len(rows) > limit else "")


def _in(ctx: ToolContext, raw: str, kinds: set[str] = SPREADSHEET) -> Path:
    return office_files.input_file(ctx.policy, ctx.home, raw, kinds)


def _out(ctx: ToolContext, raw: str, kinds: set[str]) -> Path:
    return office_files.new_output(ctx.policy, ctx.workspace, raw, kinds)


def _edit(ctx: ToolContext, raw: str) -> tuple[Path, Path]:
    path = office_files.editable_file(ctx.policy, ctx.home, ctx.workspace, raw, WRITABLE_SPREADSHEET)
    return path, office_files.backup(path, ctx.workspace)


def _edited(path: Path, saved: Path, message: str, **data: Any) -> ToolResult:
    return ToolResult(True, f"{message} Saved {path.name} (backup of the previous version: {saved.name}).",
                      {"output_path": str(path), "backup_path": str(saved), **data})


def _sheet_names(path: Path) -> list[str]:
    return load_workbook(path, read_only=True).sheetnames

# ───────────── reading ─────────────


class PathArgs(ToolArgs):
    path: str = Field(description=PATH_HELP)


class ExcelInspect(Tool):
    name = "excel.inspect"
    description = "Describe a spreadsheet (xlsx, xlsm, xls, csv): sheets, columns, row counts, sample rows, formulas, charts."
    Args = PathArgs

    def run(self, args: PathArgs, ctx: ToolContext) -> ToolResult:
        path = _in(ctx, args.path)
        info = excel.inspect(path)
        parts = [f"{path.name}:"]
        for s in info["sheets"]:
            parts.append(f"\nSheet “{s['name']}”: {s['rows']} data row(s), {s['formulas']} formula(s), {s['charts']} chart(s)")
            parts.append("Columns: " + ", ".join("" if c is None else str(c) for c in s["columns"]))
            if s["sample"]:
                parts.append("First rows:\n" + _fmt_rows(s["sample"], 5))
        return ToolResult(True, "\n".join(parts), info)


class ReadArgs(ToolArgs):
    path: str = Field(description=PATH_HELP)
    sheet: str | None = None
    cell_range: str | None = Field(default=None, description="e.g. A1:F20. Omit to read from the top.")
    max_rows: int = Field(default=100, ge=1, le=1000)


class ExcelRead(Tool):
    name = "excel.read"
    description = "Read cell values (calculated results, not formulas) from a sheet or range."
    Args = ReadArgs

    def run(self, args: ReadArgs, ctx: ToolContext) -> ToolResult:
        path = _in(ctx, args.path)
        rows = excel.read_range(path, args.sheet, args.cell_range, args.max_rows)
        return ToolResult(True, f"{path.name} {args.sheet or ''} {args.cell_range or ''}:\n{_fmt_rows(rows, args.max_rows)}",
                          {"rows": len(rows)})


class AnalyseArgs(ToolArgs):
    path: str = Field(description=PATH_HELP)
    sheet: str | None = None


class ExcelAnalyse(Tool):
    name = "excel.analyse"
    description = ("Summarise a table: row count, duplicates, and per column the totals/averages/min/max (numbers) "
                   "or most common values (text). Use it to understand data before building a report.")
    Args = AnalyseArgs

    def run(self, args: AnalyseArgs, ctx: ToolContext) -> ToolResult:
        path = _in(ctx, args.path)
        info = excel.analyse(path, args.sheet)
        lines = [f"{path.name}: {info['rows']} row(s), {info['duplicate_rows']} exact duplicate row(s)"]
        for c in info["columns"]:
            if c["kind"] == "number":
                lines.append(f"• {c['name']}: total {c['total']:,}, average {c['average']:,}, min {c['min']}, "
                             f"max {c['max']}, empty {c['empty']}")
            else:
                top = ", ".join(f"{k} ({v})" for k, v in c["top_values"].items())
                lines.append(f"• {c['name']}: {c['distinct']} distinct value(s); most common: {top}; empty {c['empty']}")
        return ToolResult(True, "\n".join(lines), info)

# ───────────── creating ─────────────


class WorkingCopy(Tool):
    name = "excel.working_copy"
    risk = "write"
    description = ("Copy one of the user's spreadsheets into the DeskAgent workspace so it can be edited. The original "
                   "is never changed. CSV and .xls become .xlsx. Returns the copy's path; edit that.")
    Args = PathArgs

    def run(self, args: PathArgs, ctx: ToolContext) -> ToolResult:
        copy = office_files.working_copy(ctx.policy, ctx.home, ctx.workspace, args.path)
        return ToolResult(True, f"Working copy created: {copy}", {"output_path": str(copy), "original": args.path})

    def verify(self, args, result, ctx) -> bool:
        return result.ok and bool(_sheet_names(Path(result.data["output_path"])))


class SheetSpec(_Strict):
    name: str = Field(min_length=1, max_length=31)
    rows: list[list[Any]] = Field(default_factory=list, description="First row is the header. Formulas start with =")


class CreateArgs(ToolArgs):
    path: str = Field(description=OUT_HELP + " (.xlsx)")
    sheets: list[SheetSpec] = Field(min_length=1, max_length=20)


class ExcelCreate(Tool):
    name = "excel.create"
    risk = "write"
    description = "Create a new formatted workbook with one or more sheets of data (header row styled, columns sized)."
    Args = CreateArgs

    def run(self, args: CreateArgs, ctx: ToolContext) -> ToolResult:
        path = _out(ctx, args.path, {".xlsx"})
        excel.create_workbook(path, [s.model_dump() for s in args.sheets])
        return ToolResult(True, f"Created {path} with sheet(s): {', '.join(s.name for s in args.sheets)}",
                          {"output_path": str(path)})

    def verify(self, args, result, ctx) -> bool:
        return result.ok and _sheet_names(Path(result.data["output_path"])) == [s.name for s in args.sheets]

# ───────────── editing ─────────────


class WriteCellsArgs(ToolArgs):
    path: str = Field(description="A workbook in the DeskAgent workspace")
    sheet: str
    start_cell: str = Field(default="A1", pattern=r"^[A-Za-z]{1,3}[1-9]\d{0,6}$")
    rows: list[list[Any]] = Field(min_length=1)


class ExcelWriteCells(Tool):
    name = "excel.write_cells"
    risk = "write"
    description = "Write values or formulas into cells, starting at start_cell (creates the sheet if needed)."
    Args = WriteCellsArgs

    def run(self, args: WriteCellsArgs, ctx: ToolContext) -> ToolResult:
        path, saved = _edit(ctx, args.path)
        info = excel.write_cells(path, args.sheet, args.start_cell, args.rows)
        return _edited(path, saved, f"Wrote {info['range']} in “{info['sheet']}”.", **info)

    def verify(self, args, result, ctx) -> bool:
        ws = load_workbook(Path(result.data["output_path"]))[args.sheet[:31]]
        first = args.rows[0][0] if args.rows and args.rows[0] else None
        return ws[args.start_cell.upper()].value == first


class FormulaArgs(ToolArgs):
    path: str = Field(description="A workbook in the DeskAgent workspace")
    sheet: str | None = None
    cell: str = Field(pattern=r"^[A-Za-z]{1,3}[1-9]\d{0,6}$")
    formula: str = Field(description="e.g. =SUM(C2:C200) or =SUMIF(D2:D200,\"Unpaid\",C2:C200)")
    number_format: str | None = Field(default=None, description="number, integer, currency, percent, date, or an Excel format")


class ExcelFormula(Tool):
    name = "excel.set_formula"
    risk = "write"
    description = "Put a formula in a cell. Formulas that reach outside the workbook are refused. Reports the computed result when it can."
    Args = FormulaArgs

    def run(self, args: FormulaArgs, ctx: ToolContext) -> ToolResult:
        path, saved = _edit(ctx, args.path)
        info = excel.set_formula(path, args.sheet, args.cell, args.formula, args.number_format)
        value = info["expected"]
        note = f" It calculates to {value:,.2f}." if isinstance(value, (int, float)) else \
            " (Excel will calculate it when the file is opened; use excel.recalculate to check it now.)"
        return _edited(path, saved, f"{info['cell']} in “{info['sheet']}” = {info['formula']}.{note}", **info)

    def verify(self, args, result, ctx) -> bool:
        ws = load_workbook(Path(result.data["output_path"]))[result.data["sheet"]]
        return ws[result.data["cell"]].value == result.data["formula"]


class FormatArgs(ToolArgs):
    path: str = Field(description="A workbook in the DeskAgent workspace")
    sheet: str | None = None
    cell_range: str = Field(description="The whole table including its header row, e.g. A1:F120")
    number_format: str | None = Field(default=None, description="number, integer, currency, percent, date")
    number_columns: list[str] | None = Field(default=None, description="Columns (header names or letters) to apply number_format to")
    header: bool = True
    banded: bool = True


class ExcelFormat(Tool):
    name = "excel.format"
    risk = "write"
    description = "Format a table: styled header, banded rows, borders, column widths, frozen header, filter buttons, number formats."
    Args = FormatArgs

    def run(self, args: FormatArgs, ctx: ToolContext) -> ToolResult:
        path, saved = _edit(ctx, args.path)
        info = excel.format_range(path, args.sheet, args.cell_range, header=args.header, banded=args.banded,
                                  number_format=args.number_format, number_columns=args.number_columns)
        return _edited(path, saved, f"Formatted {info['range']} in “{info['sheet']}”.", **info)

    def verify(self, args, result, ctx) -> bool:
        ws = load_workbook(Path(result.data["output_path"]))[result.data["sheet"]]
        top_left = result.data["range"].split(":")[0]
        return not args.header or bool(ws[top_left].font.bold)


class ConditionalArgs(ToolArgs):
    path: str = Field(description="A workbook in the DeskAgent workspace")
    sheet: str | None = None
    cell_range: str
    rule: Literal["greater_than", "less_than", "equal", "not_equal", "greater_or_equal", "less_or_equal",
                  "text_contains", "color_scale"]
    value: Any = None
    color: str = Field(default="F8CBAD", pattern=r"^#?[0-9A-Fa-f]{6}$")


class ExcelConditional(Tool):
    name = "excel.conditional_format"
    risk = "write"
    description = "Highlight cells by a rule (e.g. Status equals Unpaid in red, amounts over 1000, or a colour scale)."
    Args = ConditionalArgs

    def run(self, args: ConditionalArgs, ctx: ToolContext) -> ToolResult:
        path, saved = _edit(ctx, args.path)
        before = len(excel._sheet(load_workbook(path), args.sheet).conditional_formatting)
        info = excel.conditional_format(path, args.sheet, args.cell_range, args.rule, args.value, args.color.lstrip("#"))
        return _edited(path, saved, f"Highlight rule “{args.rule}” added to {info['range']}.", before=before, **info)

    def verify(self, args, result, ctx) -> bool:
        ws = load_workbook(Path(result.data["output_path"]))[result.data["sheet"]]
        return len(ws.conditional_formatting) > result.data["before"]


class SortArgs(ToolArgs):
    path: str = Field(description="A workbook in the DeskAgent workspace")
    sheet: str | None = None
    cell_range: str = Field(description="Table including the header row, e.g. A1:F120")
    by_column: str = Field(description="Header name or column letter")
    descending: bool = False


class ExcelSort(Tool):
    name = "excel.sort"
    risk = "write"
    description = "Sort a values-only table in place by one column (tables containing formulas are refused; use excel.query)."
    Args = SortArgs

    def run(self, args: SortArgs, ctx: ToolContext) -> ToolResult:
        path, saved = _edit(ctx, args.path)
        info = excel.sort_range(path, args.sheet, args.cell_range, args.by_column, args.descending)
        return _edited(path, saved, f"Sorted {info['rows']} row(s) by {args.by_column}.", **info)


class Condition(_Strict):
    column: str
    op: Literal["equals", "not_equals", "contains", "greater_than", "less_than", "at_least", "at_most",
                "is_empty", "not_empty"] = "equals"
    value: Any = None


class QueryArgs(ToolArgs):
    path: str = Field(description="A workbook in the DeskAgent workspace")
    sheet: str | None = None
    conditions: list[Condition] = Field(default_factory=list)
    output_sheet: str = Field(min_length=1, max_length=31, description="New sheet for the matching rows")
    sort_by: str | None = None
    descending: bool = False


class ExcelQuery(Tool):
    name = "excel.query"
    risk = "write"
    description = "Filter (and optionally sort) rows by conditions and write the matches to a new sheet, e.g. unpaid invoices."
    Args = QueryArgs

    def run(self, args: QueryArgs, ctx: ToolContext) -> ToolResult:
        path, saved = _edit(ctx, args.path)
        info = excel.query(path, args.sheet, [c.model_dump() for c in args.conditions], args.output_sheet,
                           args.sort_by, args.descending)
        preview = _fmt_rows([info["columns"]] + info["preview"])
        return _edited(path, saved, f"{info['matches']} matching row(s) written to “{info['sheet']}”:\n{preview}\n", **info)

    def verify(self, args, result, ctx) -> bool:
        ws = load_workbook(Path(result.data["output_path"]))[result.data["sheet"]]
        return ws.max_row >= result.data["matches"] + 1


class DedupeArgs(ToolArgs):
    path: str = Field(description="A workbook in the DeskAgent workspace")
    sheet: str | None = None
    columns: list[str] | None = Field(default=None, description="Columns that define a duplicate; omit for whole rows")
    output_sheet: str = Field(default="Without duplicates", max_length=31)


class ExcelDedupe(Tool):
    name = "excel.remove_duplicates"
    risk = "write"
    description = "Write a copy of a sheet without duplicate rows to a new sheet (the original sheet is kept)."
    Args = DedupeArgs

    def run(self, args: DedupeArgs, ctx: ToolContext) -> ToolResult:
        path, saved = _edit(ctx, args.path)
        info = excel.remove_duplicates(path, args.sheet, args.columns, args.output_sheet)
        return _edited(path, saved, f"Removed {info['removed']} duplicate(s): {info['before']} → {info['after']} rows "
                                    f"in “{info['sheet']}”.", **info)

    def verify(self, args, result, ctx) -> bool:
        ws = load_workbook(Path(result.data["output_path"]))[result.data["sheet"]]
        return ws.max_row == result.data["after"] + 1


class PivotArgs(ToolArgs):
    path: str = Field(description="A workbook in the DeskAgent workspace")
    sheet: str | None = None
    rows: str = Field(description="Column to group by, e.g. Customer")
    values: str = Field(description="Column to summarise, e.g. Amount")
    aggregate: Literal["sum", "average", "count", "min", "max"] = "sum"
    columns: str | None = Field(default=None, description="Optional second grouping across the top, e.g. Month")
    output_sheet: str = Field(default="Summary table", max_length=31)


class ExcelPivot(Tool):
    name = "excel.pivot"
    risk = "write"
    description = "Build a summary table (like a pivot table) on a new sheet, with a Total row and column."
    Args = PivotArgs

    def run(self, args: PivotArgs, ctx: ToolContext) -> ToolResult:
        path, saved = _edit(ctx, args.path)
        info = excel.pivot(path, args.sheet, args.rows, args.values, args.aggregate, args.output_sheet, args.columns)
        preview = _fmt_rows([info["columns"]] + info["preview"])
        return _edited(path, saved, f"{args.aggregate.title()} of {args.values} by {args.rows} "
                                    f"({info['groups']} group(s)) in “{info['sheet']}”:\n{preview}\n", **info)


class MergeArgs(ToolArgs):
    left: str = Field(description=PATH_HELP)
    right: str = Field(description=PATH_HELP)
    on: str = Field(description="Column both tables share, e.g. Invoice")
    how: Literal["inner", "left", "right", "outer"] = "left"
    output: str = Field(description=OUT_HELP + " (.xlsx)")
    left_sheet: str | None = None
    right_sheet: str | None = None


class ExcelMerge(Tool):
    name = "excel.merge"
    risk = "write"
    description = "Join two tables on a shared column into a new workbook (e.g. invoices + payments by invoice number)."
    Args = MergeArgs

    def run(self, args: MergeArgs, ctx: ToolContext) -> ToolResult:
        left, right = _in(ctx, args.left), _in(ctx, args.right)
        target = _out(ctx, args.output, {".xlsx"})
        info = excel.merge_workbooks(left, args.left_sheet, right, args.right_sheet, args.on, args.how, target)
        return ToolResult(True, f"Merged {left.name} ({info['left_rows']} rows) and {right.name} ({info['right_rows']} "
                                f"rows) into {target}: {info['rows']} row(s).", {"output_path": str(target), **info})

    def verify(self, args, result, ctx) -> bool:
        return load_workbook(Path(result.data["output_path"]))["Merged"].max_row == result.data["rows"] + 1


class ChartArgs(ToolArgs):
    path: str = Field(description="A workbook in the DeskAgent workspace")
    sheet: str | None = None
    data_range: str = Field(description="Labels in the first column, values in the next column(s), header row included, e.g. A1:B13")
    chart_type: Literal["column", "bar", "line", "pie"] = "column"
    title: str = Field(min_length=1, max_length=120)
    anchor: str | None = Field(default=None, description="Top-left cell for the chart; default is right of the data")


class ExcelChart(Tool):
    name = "excel.chart"
    risk = "write"
    description = "Add a column, bar, line or pie chart to a sheet."
    Args = ChartArgs

    def run(self, args: ChartArgs, ctx: ToolContext) -> ToolResult:
        path, saved = _edit(ctx, args.path)
        info = excel.add_chart(path, args.sheet, args.data_range, args.chart_type, args.title, args.anchor)
        return _edited(path, saved, f"Added a {args.chart_type} chart “{args.title}” to “{info['sheet']}”.", **info)

    def verify(self, args, result, ctx) -> bool:
        ws = load_workbook(Path(result.data["output_path"]))[result.data["sheet"]]
        return len(ws._charts) >= result.data["charts"]


class ExportCsvArgs(ToolArgs):
    path: str = Field(description=PATH_HELP)
    sheet: str | None = None
    output: str = Field(description=OUT_HELP + " (.csv)")


class ExcelExportCsv(Tool):
    name = "excel.export_csv"
    risk = "write"
    description = "Save one sheet as a CSV file."
    Args = ExportCsvArgs

    def run(self, args: ExportCsvArgs, ctx: ToolContext) -> ToolResult:
        source = _in(ctx, args.path)
        target = _out(ctx, args.output, {".csv"})
        info = excel.export_csv(source, args.sheet, target)
        return ToolResult(True, f"Exported {info['rows']} row(s) to {target}", {"output_path": str(target), **info})

    def verify(self, args, result, ctx) -> bool:
        return Path(result.data["output_path"]).stat().st_size > 0


class FilterSpec(_Strict):
    label: str = Field(min_length=1, max_length=31, description="Sheet name for these rows, e.g. Unpaid invoices")
    conditions: list[Condition] = Field(min_length=1)


class ReportArgs(ToolArgs):
    source: str = Field(description=PATH_HELP)
    sheet: str | None = None
    output: str = Field(description=OUT_HELP + " (.xlsx), e.g. Sales report.xlsx")
    title: str = Field(min_length=1, max_length=120)
    total_columns: list[str] = Field(default_factory=list, description="Number columns to total and average, e.g. [Amount]")
    filters: list[FilterSpec] = Field(default_factory=list, description="Row groups to list separately, e.g. unpaid invoices")
    group_by: str | None = Field(default=None, description="Column for a breakdown with a chart, e.g. Customer")
    chart: bool = True


class ExcelReport(Tool):
    name = "excel.create_report"
    risk = "write"
    description = ("Build a formatted report workbook from a table in one step: Summary sheet with live formulas "
                   "(row count, totals, averages, per-filter counts and totals, optional breakdown and chart), a Data "
                   "sheet and one sheet per filter. Every figure is double-checked. The source file is not changed.")
    Args = ReportArgs

    def run(self, args: ReportArgs, ctx: ToolContext) -> ToolResult:
        source = _in(ctx, args.source)
        target = _out(ctx, args.output, {".xlsx"})
        info = create_report(source, args.sheet, target, args.title, args.total_columns,
                             [f.model_dump() for f in args.filters], args.group_by, args.chart)
        figures = "\n".join(f"• {k}: {v:,}" if isinstance(v, (int, float)) else f"• {k}: {v}"
                            for k, v in info["figures"].items())
        status = "All figures verified." if info["verified"] else "MISMATCHES: " + "; ".join(info["mismatches"])
        return ToolResult(info["verified"], f"Report saved to {target} (sheets: {', '.join(info['sheets'])}).\n"
                                            f"{figures}\n{status}", {"output_path": str(target), **info})

    def verify(self, args, result, ctx) -> bool:
        return result.data.get("verified", False) and Path(result.data["output_path"]).exists()


class RecalcArgs(ToolArgs):
    path: str = Field(description="A workbook in the DeskAgent workspace")
    export_pdf: str | None = Field(default=None, description="Optional new PDF file name to export the workbook to")


class ExcelRecalculate(Tool):
    name = "excel.recalculate"
    risk = "write"
    description = ("Open the workbook in a hidden Microsoft Excel, recalculate every formula, save the results, report "
                   "any error cells (#DIV/0!, #REF!, ...), and optionally export it as a PDF. Macros stay disabled.")
    Args = RecalcArgs

    def run(self, args: RecalcArgs, ctx: ToolContext) -> ToolResult:
        from deskagent.office.excel_live import recalculate

        path, saved = _edit(ctx, args.path)
        pdf = _out(ctx, args.export_pdf, {".pdf"}) if args.export_pdf else None
        info = recalculate(path, pdf)
        problems = info["errors"]
        message = ("Recalculated in Excel: no error cells." if not problems else
                   f"Recalculated in Excel: {len(problems)} error cell(s): " + "; ".join(problems[:10]))
        if pdf:
            message += f" PDF: {pdf}"
        result = _edited(path, saved, message, errors=problems, pdf=str(pdf) if pdf else None)
        return ToolResult(not problems, result.observation, result.data)

    def verify(self, args, result, ctx) -> bool:
        return result.ok and (not result.data.get("pdf") or Path(result.data["pdf"]).exists())

# ───────────── documents ─────────────


class DocReadArgs(ToolArgs):
    path: str = Field(description=PATH_HELP)
    max_pages: int = Field(default=30, ge=1, le=300, description="PDF only")


class DocumentRead(Tool):
    name = "document.read"
    description = "Read the text of a Word (.docx), PowerPoint (.pptx) or PDF file (headings, bullets, tables, slides, pages)."
    Args = DocReadArgs

    def run(self, args: DocReadArgs, ctx: ToolContext) -> ToolResult:
        path = _in(ctx, args.path, {".docx", ".pptx", ".pdf"})
        suffix = path.suffix.lower()
        if suffix == ".docx":
            info = documents.read_docx(path)
            head = f"{path.name}: {len(info['headings'])} heading(s), {info['tables']} table(s)"
        elif suffix == ".pptx":
            info = documents.read_pptx(path)
            head = f"{path.name}: {info['slides']} slide(s)"
        else:
            info = documents.read_pdf(path, args.max_pages)
            head = f"{path.name}: {info['pages']} page(s){info['note']}"
        return ToolResult(True, f"{head}\n\n{info['text']}", {"chars": len(info["text"])})


class Section(_Strict):
    """One part of a document: an optional heading, then paragraphs, bullets and/or a table."""

    @model_validator(mode="before")
    @classmethod
    def _accept_common_names(cls, data: Any) -> Any:
        if isinstance(data, str):
            return {"paragraphs": [data]}
        if not isinstance(data, dict):
            return data
        data = dict(data)
        for alias in ("title", "header", "name"):
            if alias in data and "heading" not in data:
                data["heading"] = data.pop(alias)
        for alias in ("content", "text", "body", "paragraph"):
            if alias in data:
                value = data.pop(alias)
                data.setdefault("paragraphs", [])
                data["paragraphs"] = list(data["paragraphs"]) + (value if isinstance(value, list) else [value])
        for alias in ("items", "list", "bullet_points", "points"):
            if alias in data:
                value = data.pop(alias)
                data["bullets"] = list(data.get("bullets", [])) + (value if isinstance(value, list) else [value])
        data.pop("type", None)
        if isinstance(data.get("paragraphs"), str):
            data["paragraphs"] = [data["paragraphs"]]
        if isinstance(data.get("bullets"), str):
            data["bullets"] = [data["bullets"]]
        return data

    heading: str | None = None
    paragraphs: list[str] = Field(default_factory=list)
    bullets: list[str] = Field(default_factory=list)
    table: dict[str, list[Any]] | None = Field(default=None, description='{"header": [...], "rows": [[...], ...]}')


class WordCreateArgs(ToolArgs):
    output: str = Field(description=OUT_HELP + " (.docx)")
    title: str = Field(min_length=1, max_length=200)
    sections: list[Section] = Field(min_length=1, max_length=60)


class WordCreate(Tool):
    name = "word.create"
    risk = "write"
    description = "Create a new Word document with a title and sections (headings, paragraphs, bullet lists, tables)."
    Args = WordCreateArgs

    def run(self, args: WordCreateArgs, ctx: ToolContext) -> ToolResult:
        target = _out(ctx, args.output, {".docx"})
        info = documents.create_docx(target, args.title, [s.model_dump() for s in args.sections])
        return ToolResult(True, f"Created {target} ({info['sections']} section(s)).", {"output_path": str(target), **info})

    def verify(self, args, result, ctx) -> bool:
        return args.title in documents.read_docx(Path(result.data["output_path"]))["text"]


class Slide(_Strict):
    title: str = Field(min_length=1, max_length=200)
    bullets: list[str] = Field(default_factory=list, max_length=12)
    notes: str | None = None


class PptCreateArgs(ToolArgs):
    output: str = Field(description=OUT_HELP + " (.pptx)")
    title: str = Field(min_length=1, max_length=200)
    subtitle: str | None = None
    slides: list[Slide] = Field(min_length=1, max_length=60)


class PowerPointCreate(Tool):
    name = "powerpoint.create"
    risk = "write"
    description = "Create a new PowerPoint presentation: a title slide plus bullet slides (with optional speaker notes)."
    Args = PptCreateArgs

    def run(self, args: PptCreateArgs, ctx: ToolContext) -> ToolResult:
        target = _out(ctx, args.output, {".pptx"})
        info = documents.create_pptx(target, args.title, args.subtitle, [s.model_dump() for s in args.slides])
        return ToolResult(True, f"Created {target} ({info['slides']} slide(s)).", {"output_path": str(target), **info})

    def verify(self, args, result, ctx) -> bool:
        return documents.read_pptx(Path(result.data["output_path"]))["slides"] == len(args.slides) + 1


class PdfMergeArgs(ToolArgs):
    paths: list[str] = Field(min_length=2, max_length=50, description="PDF files in the order to join them")
    output: str = Field(description=OUT_HELP + " (.pdf)")


class PdfMerge(Tool):
    name = "pdf.merge"
    risk = "write"
    description = "Join several PDF files into one new PDF."
    Args = PdfMergeArgs

    def run(self, args: PdfMergeArgs, ctx: ToolContext) -> ToolResult:
        sources = [_in(ctx, p, {".pdf"}) for p in args.paths]
        target = _out(ctx, args.output, {".pdf"})
        info = documents.merge_pdfs(sources, target)
        return ToolResult(True, f"Joined {info['files']} PDF(s) into {target} ({info['pages']} page(s)).",
                          {"output_path": str(target), **info})

    def verify(self, args, result, ctx) -> bool:
        return documents.read_pdf(Path(result.data["output_path"]), 1)["pages"] == result.data["pages"]


OFFICE_TOOLS = (ExcelInspect, ExcelRead, ExcelAnalyse, WorkingCopy, ExcelCreate, ExcelWriteCells, ExcelFormula,
                ExcelFormat, ExcelConditional, ExcelSort, ExcelQuery, ExcelDedupe, ExcelPivot, ExcelMerge, ExcelChart,
                ExcelExportCsv, ExcelReport, DocumentRead, WordCreate, PowerPointCreate, PdfMerge)


def register_office_tools(registry: ToolRegistry, live_excel: bool | None = None) -> ToolRegistry:
    for tool_class in OFFICE_TOOLS:
        registry.register(tool_class())
    if live_excel is None:
        from deskagent.office.excel_live import excel_installed

        live_excel = excel_installed()
    if live_excel:
        registry.register(ExcelRecalculate())
    return registry


__all__ = ["register_office_tools", "EnvironmentProblem"]
