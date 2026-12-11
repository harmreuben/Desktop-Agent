"""Formatted Excel reports with live formulas, verified against an independent calculation.

A report workbook has:
- Summary: title, source, date, key figures as formulas (row count, totals, averages,
  each filter's count and totals), an optional breakdown with SUMIF formulas and a chart.
- Data: a clean, formatted copy of the source table (your original file is untouched).
- One sheet per filter (e.g. "Unpaid invoices"), listing the matching rows.

After building, every key figure is recomputed two ways (pandas, and by evaluating the
formula) and the report is only reported as verified when they agree.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from deskagent.core.errors import EnvironmentProblem
from deskagent.office.excel import (
    BORDER, HEADER_FILL, HEADER_FONT, _clean, _find, _write_frame, autofit, computed_value, filter_frame,
    read_frame, style_table,
)

MONEY = "#,##0.00"


def _q(sheet: str) -> str:
    return f"'{sheet}'" if not sheet.isalnum() else sheet


def _close(a: Any, b: Any) -> bool:
    try:
        return abs(float(a) - float(b)) < 0.005 + abs(float(b)) * 1e-9
    except (TypeError, ValueError):
        return False


def create_report(source: Path, sheet: str | None, target: Path, title: str, total_columns: list[str],
                  filters: list[dict[str, Any]] | None = None, group_by: str | None = None,
                  chart: bool = True) -> dict[str, Any]:
    frame = read_frame(source, sheet)
    if frame.empty:
        raise EnvironmentProblem("The source sheet has no data rows.")
    totals = [_find(frame, c) for c in total_columns]
    for col in totals:
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
    n = len(frame)

    wb = Workbook()
    summary = wb.active
    summary.title = "Summary"
    data_ws = _write_frame(wb, "Data", frame)
    data_ws.auto_filter.ref = f"A1:{get_column_letter(len(frame.columns))}{n + 1}"
    letters = {str(c): get_column_letter(i + 1) for i, c in enumerate(frame.columns)}

    summary["A1"] = title
    summary["A1"].font = Font(bold=True, size=16, color="1F4E78")
    summary["A2"] = f"Source: {source.name}   ·   Prepared by DeskAgent on {datetime.now():%Y-%m-%d %H:%M}"
    summary["A2"].font = Font(italic=True, color="595959")
    row = 4
    summary.cell(row, 1, "Key figures")
    summary.cell(row, 2, "Value")
    style_table(summary, row, row, 1, 2)
    checks: list[tuple[str, str, Any]] = []  # (label, cell, expected)

    def figure(label: str, formula: str, expected: Any, money: bool = False) -> None:
        nonlocal row
        row += 1
        summary.cell(row, 1, label).border = BORDER
        cell = summary.cell(row, 2, formula)
        cell.border = BORDER
        if money:
            cell.number_format = MONEY
        checks.append((label, f"B{row}", expected))

    first_letter = get_column_letter(1)
    figure("Rows of data", f"=COUNTA(Data!{first_letter}2:{first_letter}{n + 1})", int(n))
    for col in totals:
        rng = f"Data!{letters[str(col)]}2:{letters[str(col)]}{n + 1}"
        figure(f"Total {col}", f"=SUM({rng})", round(float(frame[col].sum()), 2), money=True)
        figure(f"Average {col}", f"=AVERAGE({rng})", round(float(frame[col].mean()), 2), money=True)

    filter_results = []
    for spec in filters or []:
        label = str(spec.get("label") or "Filtered")[:31]
        subset = filter_frame(frame, spec.get("conditions") or [])
        _write_frame(wb, label, subset, title=label)
        start = 4  # data rows start under the title and header
        end = start + max(len(subset), 1) - 1
        figure(f"{label}: count", f"=COUNTA({_q(label)}!A{start}:A{end})" if len(subset) else "=0", int(len(subset)))
        for col in totals:
            letter = get_column_letter(list(subset.columns).index(col) + 1)
            figure(f"{label}: total {col}", f"=SUM({_q(label)}!{letter}{start}:{letter}{end})" if len(subset) else "=0",
                   round(float(subset[col].sum()), 2), money=True)
        filter_results.append({"label": label, "rows": int(len(subset))})

    group_info = None
    if group_by:
        key = _find(frame, group_by)
        groups = sorted(frame[key].dropna().astype(str).unique().tolist())[:50]
        row += 2
        top = row
        summary.cell(row, 1, str(key))
        for i, col in enumerate(totals, start=2):
            summary.cell(row, i, f"Total {col}")
        style_table(summary, row, row, 1, max(2, len(totals) + 1))
        key_rng = f"Data!{letters[str(key)]}2:{letters[str(key)]}{n + 1}"
        for group in groups:
            row += 1
            summary.cell(row, 1, group).border = BORDER
            for i, col in enumerate(totals, start=2):
                sum_rng = f"Data!{letters[str(col)]}2:{letters[str(col)]}{n + 1}"
                cell = summary.cell(row, i, f"=SUMIF({key_rng},A{row},{sum_rng})")
                cell.number_format, cell.border = MONEY, BORDER
                expected = round(float(frame.loc[frame[key].astype(str) == group, col].sum()), 2)
                checks.append((f"{key} {group}: total {col}", f"{get_column_letter(i)}{row}", expected))
        group_info = {"column": str(key), "groups": len(groups)}
        if chart and totals and groups:
            bar = BarChart()
            bar.type, bar.title = "col", f"Total {totals[0]} by {key}"
            bar.add_data(Reference(summary, min_col=2, max_col=2, min_row=top, max_row=row), titles_from_data=True)
            bar.set_categories(Reference(summary, min_col=1, min_row=top + 1, max_row=row))
            bar.height, bar.width = 8, 16
            summary.add_chart(bar, f"{get_column_letter(len(totals) + 3)}{top}")

    autofit(summary)
    summary.column_dimensions["A"].width = max(summary.column_dimensions["A"].width or 0, 32)
    for cell in summary[4]:
        cell.fill, cell.font = HEADER_FILL, HEADER_FONT
    wb.save(target)

    mismatches = []
    for label, ref, expected in checks:
        actual = computed_value(target, "Summary", ref)
        if not _close(actual, expected):
            mismatches.append(f"{label}: formula gives {actual}, data gives {expected}")
    figures = {label: _clean(expected) for label, _ref, expected in checks}
    return {"verified": not mismatches, "mismatches": mismatches, "figures": figures,
            "filters": filter_results, "group": group_info, "rows": int(n),
            "sheets": wb.sheetnames}
