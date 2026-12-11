"""Excel workbook operations on files (openpyxl + pandas). Excel itself does not need to be open.

Functions take paths that the caller has already checked (see office/files.py) and
save in place; the caller makes the backup first. Every function returns a small
dict describing what it did, used both for the agent's report and for verification.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd
from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, LineChart, PieChart, Reference
from openpyxl.formatting.rule import CellIsRule, ColorScaleRule, FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.utils.cell import column_index_from_string, coordinate_from_string, range_boundaries
from openpyxl.worksheet.worksheet import Worksheet

from deskagent.core.errors import EnvironmentProblem
from deskagent.office.formula import check_formula, evaluate

HEADER_FILL = PatternFill("solid", start_color="1F4E78", end_color="1F4E78")
HEADER_FONT = Font(bold=True, color="FFFFFF")
BAND_FILL = PatternFill("solid", start_color="EEF3F8", end_color="EEF3F8")
THIN = Side(style="thin", color="C8D0DA")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
NUMBER_FORMATS = {"number": "#,##0.00", "integer": "#,##0", "currency": '"KES" #,##0.00', "percent": "0.0%",
                  "date": "yyyy-mm-dd", "text": "@"}
MAX_PREVIEW_ROWS = 15


# ───────────── loading ─────────────

def _load(path: Path, data_only: bool = False):
    try:
        return load_workbook(path, data_only=data_only, keep_vba=path.suffix.lower() == ".xlsm")
    except Exception as exc:
        raise EnvironmentProblem(f"Could not open {path.name}: {exc}") from exc


def _sheet(wb, name: str | None) -> Worksheet:
    if not name:
        return wb.active
    for ws in wb.worksheets:
        if ws.title.lower() == name.strip().lower():
            return ws
    raise EnvironmentProblem(f"No sheet named “{name}”. Sheets: {', '.join(wb.sheetnames)}")


def read_frame(path: Path, sheet: str | None = None, header_row: int = 1) -> pd.DataFrame:
    """The sheet as a table with calculated values (cached results for formulas)."""
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return pd.read_csv(path, sep=None, engine="python")
    if suffix == ".xls":
        return pd.read_excel(path, sheet_name=sheet or 0, header=header_row - 1, engine="xlrd")
    ws = _sheet(_load(path, data_only=True), sheet)
    rows = list(ws.iter_rows(min_row=header_row, values_only=True))
    if not rows:
        return pd.DataFrame()
    header = [str(h).strip() if h is not None else f"Column {i + 1}" for i, h in enumerate(rows[0])]
    body = [r for r in rows[1:] if any(v not in (None, "") for v in r)]
    return pd.DataFrame(body, columns=header)


def convert_to_xlsx(source: Path, target: Path) -> None:
    if source.suffix.lower() == ".csv":
        frames = {"Data": pd.read_csv(source, sep=None, engine="python")}
    else:
        frames = pd.read_excel(source, sheet_name=None, engine="xlrd")
    with pd.ExcelWriter(target, engine="openpyxl") as writer:
        for name, frame in frames.items():
            frame.to_excel(writer, sheet_name=str(name)[:31], index=False)


def column_letter(ws: Worksheet, column: str, header_row: int = 1) -> str:
    """Accepts a header name ('Amount') or a column letter ('C')."""
    wanted = column.strip()
    for cell in ws[header_row]:
        if cell.value is not None and str(cell.value).strip().lower() == wanted.lower():
            return cell.column_letter
    if wanted.isalpha() and len(wanted) <= 3:
        column_index_from_string(wanted.upper())
        return wanted.upper()
    headers = [str(c.value) for c in ws[header_row] if c.value is not None]
    raise EnvironmentProblem(f"No column “{column}”. Columns: {', '.join(headers)}")


def last_row(ws: Worksheet, column: str = "A") -> int:
    for row in range(ws.max_row, 0, -1):
        if ws[f"{column}{row}"].value not in (None, ""):
            return row
    return 1


def _clean(value: Any) -> Any:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if hasattr(value, "item"):  # numpy scalars
        return value.item()
    if isinstance(value, pd.Timestamp):
        return value.to_pydatetime()
    return value


# ───────────── reading ─────────────

def chart_counts(path: Path) -> dict[str, int]:
    """Charts on each sheet, counted in the file itself. openpyxl throws charts away when it opens a workbook, so
    asking it always says 0 (tasks #61 and #62 reported "0 charts" for workbooks that had them)."""
    import posixpath
    import zipfile
    from xml.etree import ElementTree

    main = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    office = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
    package = "{http://schemas.openxmlformats.org/package/2006/relationships}"
    try:
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())

            def relationships(part: str) -> dict[str, tuple[str, str]]:
                folder, name = posixpath.split(part)
                rel_file = posixpath.join(folder, "_rels", name + ".rels")
                if rel_file not in names:
                    return {}
                found = {}
                for rel in ElementTree.fromstring(archive.read(rel_file)).iter(package + "Relationship"):
                    target = rel.get("Target", "")
                    full = posixpath.normpath(target.lstrip("/") if target.startswith("/")
                                              else posixpath.join(folder, target))
                    found[rel.get("Id", "")] = (rel.get("Type", ""), full)
                return found

            workbook = ElementTree.fromstring(archive.read("xl/workbook.xml"))
            book_rels = relationships("xl/workbook.xml")
            counts: dict[str, int] = {}
            for sheet in workbook.iter(main + "sheet"):
                _kind, part = book_rels.get(sheet.get(office + "id", ""), ("", ""))
                total = 0
                for kind, target in relationships(part).values():
                    if kind.endswith("/drawing") and target in names:
                        total += sum(1 for k, _t in relationships(target).values() if k.endswith("/chart"))
                counts[sheet.get("name", "")] = total
            return counts
    except (KeyError, zipfile.BadZipFile, ElementTree.ParseError, OSError):
        return {}


def inspect(path: Path) -> dict[str, Any]:
    if path.suffix.lower() in (".csv", ".xls"):
        frame = read_frame(path)
        return {"sheets": [{"name": "Data" if path.suffix.lower() == ".csv" else "Sheet1",
                            "rows": len(frame), "columns": list(frame.columns),
                            "sample": frame.head(5).astype(str).values.tolist(), "formulas": 0, "charts": 0}]}
    wb = _load(path)
    charts = chart_counts(path)
    sheets = []
    for ws in wb.worksheets:
        formulas = sum(1 for row in ws.iter_rows() for c in row if isinstance(c.value, str) and c.value.startswith("="))
        header = [c.value for c in ws[1]] if ws.max_row >= 1 else []
        sample = [[_clean(v) for v in r] for r in ws.iter_rows(min_row=2, max_row=6, values_only=True)]
        sheets.append({"name": ws.title, "rows": max(0, ws.max_row - 1), "columns": header, "sample": sample,
                       "formulas": formulas, "charts": charts.get(ws.title, len(ws._charts)), "range": ws.dimensions})
    return {"sheets": sheets}


def read_range(path: Path, sheet: str | None, cell_range: str | None, max_rows: int = 200) -> list[list[Any]]:
    if path.suffix.lower() in (".csv", ".xls"):
        frame = read_frame(path, sheet)
        return [list(frame.columns)] + [[_clean(v) for v in row] for row in frame.head(max_rows).values.tolist()]
    ws = _sheet(_load(path, data_only=True), sheet)
    area = ws[cell_range] if cell_range else ws.iter_rows(max_row=min(ws.max_row, max_rows + 1))
    if cell_range and not isinstance(area, tuple):
        area = ((area,),)
    elif cell_range and area and not isinstance(area[0], tuple):
        area = (area,)
    return [[_clean(c.value) for c in row] for row in list(area)[: max_rows + 1]]


def analyse(path: Path, sheet: str | None = None) -> dict[str, Any]:
    frame = read_frame(path, sheet)
    columns = []
    for name in frame.columns:
        series = frame[name]
        numeric = pd.to_numeric(series, errors="coerce")
        info: dict[str, Any] = {"name": str(name), "empty": int(series.isna().sum()),
                                "distinct": int(series.nunique(dropna=True))}
        if numeric.notna().sum() >= max(1, len(series) * 0.8):
            info.update(kind="number", total=round(float(numeric.sum()), 2), average=round(float(numeric.mean()), 2),
                        min=_clean(numeric.min()), max=_clean(numeric.max()))
        else:
            top = series.dropna().astype(str).value_counts().head(5)
            info.update(kind="text", top_values={str(k): int(v) for k, v in top.items()})
        columns.append(info)
    return {"rows": int(len(frame)), "duplicate_rows": int(frame.duplicated().sum()), "columns": columns}


# ───────────── creating and writing ─────────────

def style_table(ws: Worksheet, first_row: int, last_row_: int, first_col: int, last_col: int,
                banded: bool = True) -> None:
    for col in range(first_col, last_col + 1):
        cell = ws.cell(first_row, col)
        cell.fill, cell.font, cell.border = HEADER_FILL, HEADER_FONT, BORDER
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    for row in range(first_row + 1, last_row_ + 1):
        for col in range(first_col, last_col + 1):
            cell = ws.cell(row, col)
            cell.border = BORDER
            if banded and (row - first_row) % 2 == 0:
                cell.fill = BAND_FILL
    autofit(ws)


def autofit(ws: Worksheet, minimum: int = 8, maximum: int = 60) -> None:
    widths: dict[int, int] = {}
    for row in ws.iter_rows():
        for cell in row:
            if cell.value is not None:
                text = str(cell.value)
                length = 12 if text.startswith("=") else max(len(line) for line in text.splitlines() or [""])
                widths[cell.column] = max(widths.get(cell.column, 0), length)
    for col, width in widths.items():
        ws.column_dimensions[get_column_letter(col)].width = max(minimum, min(maximum, width + 2))


def create_workbook(target: Path, sheets: list[dict[str, Any]]) -> dict[str, Any]:
    wb = Workbook()
    wb.remove(wb.active)
    for spec in sheets:
        ws = wb.create_sheet(str(spec["name"])[:31])
        rows = spec.get("rows") or []
        for row in rows:
            ws.append([_check_value(v) for v in row])
        if rows and spec.get("header", True):
            style_table(ws, 1, len(rows), 1, max(len(r) for r in rows))
            ws.freeze_panes = "A2"
    wb.save(target)
    return {"sheets": [s["name"] for s in sheets]}


def _check_value(value: Any) -> Any:
    if isinstance(value, str) and value.startswith("="):
        check_formula(value)
    return value


def write_cells(path: Path, sheet: str, start_cell: str, rows: list[list[Any]]) -> dict[str, Any]:
    wb = _load(path)
    ws = wb[sheet] if sheet in wb.sheetnames else wb.create_sheet(sheet[:31])
    col_letter, row0 = coordinate_from_string(start_cell.upper())
    col0 = column_index_from_string(col_letter)
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            ws.cell(row0 + r, col0 + c, _check_value(value))
    wb.save(path)
    end = f"{get_column_letter(col0 + max(len(r) for r in rows) - 1)}{row0 + len(rows) - 1}"
    return {"sheet": ws.title, "range": f"{start_cell.upper()}:{end}"}


def set_formula(path: Path, sheet: str | None, cell: str, formula: str, number_format: str | None = None) -> dict[str, Any]:
    formula = check_formula(formula)
    wb = _load(path)
    ws = _sheet(wb, sheet)
    ws[cell.upper()] = formula
    if number_format:
        ws[cell.upper()].number_format = NUMBER_FORMATS.get(number_format, number_format)
    wb.save(path)
    return {"sheet": ws.title, "cell": cell.upper(), "formula": formula,
            "expected": computed_value(path, ws.title, cell.upper())}


def computed_value(path: Path, sheet: str, cell: str) -> Any:
    """Value of a cell, computing simple formulas ourselves (None if only Excel can compute it)."""
    wb = _load(path)
    values = _load(path, data_only=True)

    def read(sheet_name: str, ref: str, depth: int = 0) -> Any:
        ws = _sheet(wb, sheet_name)
        raw = ws[ref].value
        if isinstance(raw, str) and raw.startswith("=") and depth < 20:
            cached = _sheet(values, sheet_name)[ref].value
            if cached is not None:
                return cached
            return evaluate(raw, ws.title, lambda s, r: read(s, r, depth + 1))
        return raw

    return read(sheet, cell)


# ───────────── formatting ─────────────

def format_range(path: Path, sheet: str | None, cell_range: str, *, header: bool = True, banded: bool = True,
                 number_format: str | None = None, number_columns: list[str] | None = None,
                 freeze_header: bool = True, autofilter: bool = True) -> dict[str, Any]:
    wb = _load(path)
    ws = _sheet(wb, sheet)
    min_col, min_row, max_col, max_row = range_boundaries(cell_range.upper())
    if header:
        style_table(ws, min_row, max_row, min_col, max_col, banded)
        if freeze_header:
            ws.freeze_panes = ws.cell(min_row + 1, min_col).coordinate
        if autofilter:
            ws.auto_filter.ref = cell_range.upper()
    if number_format:
        fmt = NUMBER_FORMATS.get(number_format, number_format)
        targets = [column_letter(ws, c, min_row) for c in number_columns] if number_columns else \
            [get_column_letter(c) for c in range(min_col, max_col + 1)]
        first = min_row + 1 if header else min_row
        for letter in targets:
            for row in range(first, max_row + 1):
                ws[f"{letter}{row}"].number_format = fmt
    wb.save(path)
    return {"sheet": ws.title, "range": cell_range.upper()}


def conditional_format(path: Path, sheet: str | None, cell_range: str, rule: str, value: Any = None,
                       color: str = "F8CBAD") -> dict[str, Any]:
    wb = _load(path)
    ws = _sheet(wb, sheet)
    fill = PatternFill("solid", start_color=color.lstrip("#"), end_color=color.lstrip("#"))
    ops = {"greater_than": "greaterThan", "less_than": "lessThan", "equal": "equal", "not_equal": "notEqual",
           "greater_or_equal": "greaterThanOrEqual", "less_or_equal": "lessThanOrEqual"}
    rng = cell_range.upper()
    if rule in ops:
        literal = value if isinstance(value, (int, float)) else f'"{value}"'
        ws.conditional_formatting.add(rng, CellIsRule(operator=ops[rule], formula=[str(literal)], fill=fill))
    elif rule == "text_contains":
        first = rng.split(":")[0]
        text = str(value).replace('"', '""')
        ws.conditional_formatting.add(rng, FormulaRule(formula=[f'NOT(ISERROR(SEARCH("{text}",{first})))'], fill=fill))
    elif rule == "color_scale":
        ws.conditional_formatting.add(rng, ColorScaleRule(start_type="min", start_color="F8696B", mid_type="percentile",
                                                          mid_value=50, mid_color="FFEB84", end_type="max",
                                                          end_color="63BE7B"))
    else:
        raise EnvironmentProblem(f"Unknown rule “{rule}”.")
    wb.save(path)
    return {"sheet": ws.title, "range": rng, "rule": rule}


# ───────────── data operations ─────────────

def sort_range(path: Path, sheet: str | None, cell_range: str, by_column: str, descending: bool = False) -> dict[str, Any]:
    wb = _load(path)
    ws = _sheet(wb, sheet)
    min_col, min_row, max_col, max_row = range_boundaries(cell_range.upper())
    rows = [[ws.cell(r, c).value for c in range(min_col, max_col + 1)] for r in range(min_row + 1, max_row + 1)]
    if any(isinstance(v, str) and v.startswith("=") for row in rows for v in row):
        raise EnvironmentProblem("This range contains formulas; sorting would break them. Sort a values-only range "
                                 "(or use excel.query to write a sorted copy to a new sheet).")
    key_index = column_index_from_string(column_letter(ws, by_column, min_row)) - min_col
    if not 0 <= key_index < max_col - min_col + 1:
        raise EnvironmentProblem(f"Column {by_column} is outside {cell_range}.")

    def sort_key(row: list[Any]) -> tuple[int, Any]:
        value = row[key_index]
        if value is None:
            return (2, "")
        return (0, value) if isinstance(value, (int, float)) else (1, str(value).lower())

    rows.sort(key=sort_key, reverse=descending)
    for r, row in enumerate(rows, start=min_row + 1):
        for c, value in enumerate(row, start=min_col):
            ws.cell(r, c, value)
    wb.save(path)
    return {"sheet": ws.title, "rows": len(rows), "first": [_clean(v) for v in rows[0]] if rows else []}


_QUERY_OPS = {"equals": lambda s, v: s.astype(str).str.lower() == str(v).lower(),
              "not_equals": lambda s, v: s.astype(str).str.lower() != str(v).lower(),
              "contains": lambda s, v: s.astype(str).str.contains(str(v), case=False, regex=False),
              "greater_than": lambda s, v: pd.to_numeric(s, errors="coerce") > float(v),
              "less_than": lambda s, v: pd.to_numeric(s, errors="coerce") < float(v),
              "at_least": lambda s, v: pd.to_numeric(s, errors="coerce") >= float(v),
              "at_most": lambda s, v: pd.to_numeric(s, errors="coerce") <= float(v),
              "is_empty": lambda s, v: s.isna() | (s.astype(str).str.strip() == ""),
              "not_empty": lambda s, v: ~(s.isna() | (s.astype(str).str.strip() == ""))}


def _find(frame: pd.DataFrame, column: str) -> str:
    for name in frame.columns:
        if str(name).strip().lower() == column.strip().lower():
            return name
    raise EnvironmentProblem(f"No column “{column}”. Columns: {', '.join(map(str, frame.columns))}")


def filter_frame(frame: pd.DataFrame, conditions: list[dict[str, Any]]) -> pd.DataFrame:
    mask = pd.Series(True, index=frame.index)
    for cond in conditions:
        op = cond.get("op", "equals")
        if op not in _QUERY_OPS:
            raise EnvironmentProblem(f"Unknown condition “{op}”. Use: {', '.join(_QUERY_OPS)}")
        mask &= _QUERY_OPS[op](frame[_find(frame, cond["column"])], cond.get("value")).fillna(False)
    return frame[mask]


def _write_frame(wb, name: str, frame: pd.DataFrame, title: str | None = None) -> Worksheet:
    if name[:31] in wb.sheetnames:
        raise EnvironmentProblem(f"A sheet named “{name}” already exists. Choose another name.")
    ws = wb.create_sheet(name[:31])
    start = 1
    if title:
        ws["A1"] = title
        ws["A1"].font = Font(bold=True, size=14)
        start = 3
    for c, header in enumerate(frame.columns, start=1):
        ws.cell(start, c, str(header))
    for r, row in enumerate(frame.itertuples(index=False), start=start + 1):
        for c, value in enumerate(row, start=1):
            ws.cell(r, c, _clean(value))
    if len(frame.columns):
        style_table(ws, start, start + len(frame), 1, len(frame.columns))
        ws.freeze_panes = ws.cell(start + 1, 1).coordinate
    return ws


def query(path: Path, sheet: str | None, conditions: list[dict[str, Any]], output_sheet: str,
          sort_by: str | None = None, descending: bool = False) -> dict[str, Any]:
    frame = read_frame(path, sheet)
    result = filter_frame(frame, conditions)
    if sort_by:
        result = result.sort_values(_find(result, sort_by), ascending=not descending)
    wb = _load(path)
    _write_frame(wb, output_sheet, result)
    wb.save(path)
    return {"matches": int(len(result)), "sheet": output_sheet[:31],
            "preview": result.head(MAX_PREVIEW_ROWS).astype(str).values.tolist(), "columns": list(map(str, result.columns))}


def remove_duplicates(path: Path, sheet: str | None, columns: list[str] | None, output_sheet: str) -> dict[str, Any]:
    frame = read_frame(path, sheet)
    subset = [_find(frame, c) for c in columns] if columns else None
    result = frame.drop_duplicates(subset=subset, keep="first")
    wb = _load(path)
    _write_frame(wb, output_sheet, result)
    wb.save(path)
    return {"before": int(len(frame)), "after": int(len(result)), "removed": int(len(frame) - len(result)),
            "sheet": output_sheet[:31]}


def pivot(path: Path, sheet: str | None, rows: str, values: str, aggregate: str, output_sheet: str,
          columns: str | None = None) -> dict[str, Any]:
    frame = read_frame(path, sheet)
    funcs = {"sum": "sum", "average": "mean", "count": "count", "min": "min", "max": "max"}
    if aggregate not in funcs:
        raise EnvironmentProblem(f"Aggregate must be one of: {', '.join(funcs)}")
    value_col = _find(frame, values)
    frame[value_col] = pd.to_numeric(frame[value_col], errors="coerce") if aggregate != "count" else frame[value_col]
    table = pd.pivot_table(frame, index=_find(frame, rows), columns=_find(frame, columns) if columns else None,
                           values=value_col, aggfunc=funcs[aggregate], margins=True,
                           margins_name="Total", fill_value=0).reset_index()
    table.columns = [" ".join(map(str, c)).strip() if isinstance(c, tuple) else str(c) for c in table.columns]
    wb = _load(path)
    _write_frame(wb, output_sheet, table, title=f"{aggregate.title()} of {values} by {rows}")
    wb.save(path)
    return {"sheet": output_sheet[:31], "groups": int(len(table) - 1),
            "preview": table.head(MAX_PREVIEW_ROWS).astype(str).values.tolist(), "columns": list(table.columns)}


def merge_workbooks(left: Path, left_sheet: str | None, right: Path, right_sheet: str | None, on: str,
                    how: str, target: Path) -> dict[str, Any]:
    if how not in ("inner", "left", "right", "outer"):
        raise EnvironmentProblem("how must be inner, left, right or outer.")
    a, b = read_frame(left, left_sheet), read_frame(right, right_sheet)
    merged = a.merge(b, left_on=_find(a, on), right_on=_find(b, on), how=how, suffixes=(" (1)", " (2)"))
    wb = Workbook()
    wb.remove(wb.active)
    _write_frame(wb, "Merged", merged)
    wb.save(target)
    return {"rows": int(len(merged)), "left_rows": int(len(a)), "right_rows": int(len(b)), "columns": list(map(str, merged.columns))}


def add_chart(path: Path, sheet: str | None, data_range: str, chart_type: str, title: str,
              anchor: str | None = None) -> dict[str, Any]:
    wb = _load(path)
    ws = _sheet(wb, sheet)
    min_col, min_row, max_col, max_row = range_boundaries(data_range.upper())
    if max_col <= min_col:
        raise EnvironmentProblem("Give at least two columns: labels first, then one or more value columns.")
    kinds = {"bar": BarChart, "column": BarChart, "line": LineChart, "pie": PieChart}
    if chart_type not in kinds:
        raise EnvironmentProblem("Chart type must be bar, column, line or pie.")
    chart = kinds[chart_type]()
    if chart_type == "bar":
        chart.type = "bar"
    elif chart_type == "column":
        chart.type = "col"
    chart.title = title
    data = Reference(ws, min_col=min_col + 1, max_col=max_col, min_row=min_row, max_row=max_row)
    labels = Reference(ws, min_col=min_col, min_row=min_row + 1, max_row=max_row)
    chart.add_data(data, titles_from_data=True)
    chart.set_categories(labels)
    chart.height, chart.width = 8, 16
    ws.add_chart(chart, anchor or f"{get_column_letter(max_col + 2)}{min_row}")
    wb.save(path)
    return {"sheet": ws.title, "charts": len(ws._charts), "title": title}


def export_csv(path: Path, sheet: str | None, target: Path) -> dict[str, Any]:
    frame = read_frame(path, sheet)
    frame.to_csv(target, index=False, encoding="utf-8-sig")  # BOM so Excel opens accents correctly
    return {"rows": int(len(frame))}


def errors_in(path: Path) -> list[str]:
    """Cells whose saved value is an Excel error (#DIV/0!, #REF!, ...)."""
    wb = _load(path, data_only=True)
    found = []
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if isinstance(cell.value, str) and cell.value.startswith("#") and cell.value.endswith(("!", "?", "A")):
                    found.append(f"{ws.title}!{cell.coordinate} = {cell.value}")
    return found
