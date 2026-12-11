"""Formula safety checks and a small evaluator used to verify results without Excel.

Safety: formulas may only refer to cells in the same workbook. Functions that reach
outside it (web requests, DDE, DLL calls, external links) are refused.

Evaluation: SUM, AVERAGE, MIN, MAX, COUNT, COUNTA, ROUND, SUMIF and COUNTIF over cell
ranges, plus arithmetic between cells and numbers. Anything else is left for Excel to
calculate (and verified with live Excel when it is installed).
"""

from __future__ import annotations

import operator
import re
from collections.abc import Callable
from typing import Any

from openpyxl.utils.cell import column_index_from_string, coordinate_from_string, range_boundaries

_BLOCKED = re.compile(r"\b(WEBSERVICE|FILTERXML|CALL|REGISTER(?:\.ID)?|EXEC|DDE|HYPERLINK|RTD|IMPORTXML|"
                      r"IMPORTDATA|IMAGE|INFO|CELL)\s*\(", re.IGNORECASE)
_EXTERNAL = re.compile(r"\[[^\]]*\]|https?://|file:|\\\\", re.IGNORECASE)
_CELL = r"(?:'[^']+'|[A-Za-z_][\w. ]*?)?!?\$?[A-Z]{1,3}\$?\d+"


class FormulaError(ValueError):
    pass


def check_formula(formula: str) -> str:
    text = (formula or "").strip()
    if not text.startswith("="):
        raise FormulaError("A formula must start with =, e.g. =SUM(B2:B20).")
    if len(text) > 2000:
        raise FormulaError("Formula is too long.")
    if _BLOCKED.search(text):
        raise FormulaError(f"{_BLOCKED.search(text).group(1).upper()} is not allowed: it can reach outside the workbook.")
    if _EXTERNAL.search(text.replace("[@", "").replace("[#", "")):
        raise FormulaError("Formulas may not link to other files or web addresses.")
    if text.count("(") != text.count(")"):
        raise FormulaError("Unbalanced brackets in the formula.")
    return text


# ───────────── evaluation ─────────────

CellReader = Callable[[str, str], Any]  # (sheet, "B3") -> value


def _split_ref(ref: str, default_sheet: str) -> tuple[str, str]:
    if "!" in ref:
        sheet, cells = ref.rsplit("!", 1)
        return sheet.strip("'"), cells.replace("$", "")
    return default_sheet, ref.replace("$", "")


def _range_values(ref: str, sheet: str, read: CellReader) -> list[Any]:
    sheet, cells = _split_ref(ref, sheet)
    if ":" not in cells:
        return [read(sheet, cells)]
    min_col, min_row, max_col, max_row = range_boundaries(cells)
    values = []
    for row in range(min_row, max_row + 1):
        for col in range(min_col, max_col + 1):
            from openpyxl.utils import get_column_letter

            values.append(read(sheet, f"{get_column_letter(col)}{row}"))
    return values


def _numbers(values: list[Any]) -> list[float]:
    return [float(v) for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)]


_CRITERION = re.compile(r"^\s*(<=|>=|<>|<|>|=)?\s*(.*)$")
_OPS = {"<=": operator.le, ">=": operator.ge, "<>": operator.ne, "<": operator.lt, ">": operator.gt,
        "=": operator.eq, None: operator.eq}


def _matches(value: Any, criterion: Any) -> bool:
    if isinstance(criterion, (int, float)):
        return isinstance(value, (int, float)) and value == criterion
    op_text, target = _CRITERION.match(str(criterion)).groups()
    op = _OPS[op_text]
    try:
        number = float(target)
        return isinstance(value, (int, float)) and not isinstance(value, bool) and op(float(value), number)
    except ValueError:
        if op_text in (None, "=", "<>"):
            return op(str(value or "").strip().lower(), target.strip().lower())
        return False


def evaluate(formula: str, sheet: str, read: CellReader) -> float | int | str | None:
    """Value of a simple formula, or None when it is beyond this evaluator (Excel will compute it)."""
    text = check_formula(formula)[1:].strip()

    single = re.fullmatch(r"(SUM|AVERAGE|MIN|MAX|COUNT|COUNTA)\(([^()]+)\)", text, re.IGNORECASE)
    if single:
        name = single.group(1).upper()
        values: list[Any] = []
        for part in single.group(2).split(","):
            values += _range_values(part.strip(), sheet, read)
        nums = _numbers(values)
        if name == "SUM":
            return sum(nums)
        if name == "AVERAGE":
            return sum(nums) / len(nums) if nums else None
        if name == "MIN":
            return min(nums) if nums else 0
        if name == "MAX":
            return max(nums) if nums else 0
        if name == "COUNT":
            return len(nums)
        return sum(1 for v in values if v not in (None, ""))

    rounded = re.fullmatch(r"ROUND\((.+),\s*(-?\d+)\)", text, re.IGNORECASE)
    if rounded:
        inner = evaluate("=" + rounded.group(1), sheet, read)
        return round(inner, int(rounded.group(2))) if isinstance(inner, (int, float)) else None

    conditional = re.fullmatch(r"(SUMIF|COUNTIF)\(([^,()]+),\s*(\"[^\"]*\"|[^,()]+)(?:,\s*([^,()]+))?\)",
                               text, re.IGNORECASE)
    if conditional:
        name, rng, crit, sum_rng = conditional.groups()
        crit_value: Any = crit.strip().strip('"')
        if not crit.strip().startswith('"'):
            try:
                crit_value = float(crit)
            except ValueError:
                crit_value = read(*_split_ref(crit.strip(), sheet))
        check_values = _range_values(rng.strip(), sheet, read)
        if name.upper() == "COUNTIF":
            return sum(1 for v in check_values if _matches(v, crit_value))
        sums = _range_values((sum_rng or rng).strip(), sheet, read)
        return sum(float(s) for v, s in zip(check_values, sums)
                   if _matches(v, crit_value) and isinstance(s, (int, float)) and not isinstance(s, bool))

    # arithmetic of cells and numbers: =B2*C2, =B10-B11, =(A1+A2)/2
    if re.fullmatch(r"[\d\s+\-*/().$A-Z:!']+", text, re.IGNORECASE) and ":" not in text:
        def cell_value(match: re.Match[str]) -> str:
            value = read(*_split_ref(match.group(0), sheet))
            if value is None or value == "":
                return "0"
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise FormulaError("non-number")
            return repr(float(value))

        try:
            expression = re.sub(_CELL, cell_value, text)
            if not re.fullmatch(r"[\d\s+\-*/().e]+", expression):
                return None
            return eval(expression, {"__builtins__": {}}, {})  # digits and operators only (checked above)
        except (FormulaError, SyntaxError, ZeroDivisionError, TypeError, NameError):
            return None
    return None


def column_letter_to_index(letter: str) -> int:
    return column_index_from_string(letter.upper())


__all__ = ["check_formula", "evaluate", "FormulaError", "coordinate_from_string", "column_letter_to_index"]
