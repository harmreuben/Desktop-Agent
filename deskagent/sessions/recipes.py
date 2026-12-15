"""Recipes (13.0, 18.0): jobs saved under a name, shared as files, and a set of ready-made ones to start from.

A recipe is only words: running it is the same as sending those words as a task, so every approval and safety
rule applies. A recipe file from someone else is shown to you in full before you install it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from deskagent.core.errors import PermissionDenied

NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")
SUFFIX = ".deskagent-recipe.json"
MAX_TEXT = 4000

STARTERS: dict[str, str] = {
    "mpesa-summary": (
        "Open the newest M-Pesa statement (PDF or CSV) in my Downloads folder and read it. In Excel, make a "
        "workbook in Documents\\DeskAgent\\reports that lists money in and money out by day and by type "
        "(sent, received, paybill, buy goods, withdrawals, charges) with totals and the closing balance. Check the "
        "totals against the statement. Do not send it anywhere."),
    "weekly-sales": (
        "Open the newest sales workbook in my Documents folder. Make a new sheet with totals by product and by "
        "week, the best and worst five products, and a column chart of weekly totals. Save it as a copy next to "
        "the original; never change the original."),
    "monthly-bookkeeping": (
        "For last month: open my cash book (the newest workbook with cash book or receipts in its name in "
        "Documents). Check every row adds up, list rows with no receipt number, and make a monthly summary in a new "
        "workbook: income, expenses by category, and the balance at the start and end of the month. Never pay or "
        "send anything."),
    "payroll-prep": (
        "Prepare this month's payroll as a DRAFT from my staff sheet (the newest workbook with staff or payroll in "
        "its name in Documents): gross pay, each deduction and net pay per person, with totals, using ONLY the "
        "rates written in the staff sheet (never guess a rate; if one is missing, list it as missing). Mark the "
        "sheet DRAFT FOR REVIEW. Never pay, upload or send anything."),
    "school-report": (
        "Open the newest marks workbook in my Documents folder. For each student work out the total, the "
        "average and the position in class, and make a report sheet sorted by position with the class average "
        "for each subject. Save it as a copy; never change the original."),
    "tidy-downloads": (
        "Look through my Downloads folder and make a list (in a new workbook in Documents\\DeskAgent) of files "
        "older than 60 days with their size and type, grouped by type, and the total space they use. Do not move "
        "or delete anything: I will decide from the list."),
}


def export(path: Path, name: str, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"deskagent_recipe": 1, "name": name, "text": text}, ensure_ascii=False, indent=2),
                    encoding="utf-8")
    return path


def read_file(path: Path) -> tuple[str, str]:
    """(name, text) of a recipe file, checked: a name, plain text, not too long."""
    try:
        if path.stat().st_size > 20_000:
            raise PermissionDenied("That recipe file is too big to be a recipe.")
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PermissionDenied("That is not a DeskAgent recipe file.") from exc
    if not isinstance(data, dict) or data.get("deskagent_recipe") != 1:
        raise PermissionDenied("That is not a DeskAgent recipe file.")
    name, text = str(data.get("name") or "").lower(), str(data.get("text") or "").strip()
    if not NAME.match(name) or not text or len(text) > MAX_TEXT:
        raise PermissionDenied("That recipe file has no usable name or text.")
    return name, text


# 20.1: /check — half an hour that uses everything long jobs use. Run it after every update, before any long job.
CHECK_PROJECT = """Work for 30 minutes on this check project, on screen, at your normal typing speed.

PROJECT: DeskAgent check. Folder: DeskAgent\\deskagent-check (create it if it is not there; if it is, replace the files in it). Python package: check. Standard library only.

RULES
- Every .py and .md file in VS Code (project folder open), never Notepad.
- Tests: python -m unittest discover -s tests -t . from the project folder. If they fail, read the error and fix the file it names before running them again.
- A failed step goes on the fix-later list; carry on.
- Never claim a stage passed unless a step in this task shows it.

STAGES
1. Files (6 min): check\\__init__.py with version 1.0.0; check\\db.py with a function totals(rows) that returns the sum of the "amount" of each row; check\\__main__.py that prints the total of three sample rows. DONE WHEN: the three files are saved (read them back).
2. Tests (6 min): tests\\__init__.py (empty) and tests\\test_db.py with 3 tests of totals (empty list, one row, three rows). DONE WHEN: the test run shows 3 passed.
3. Replace a file (4 min): write README.md, then write it again with different text. DONE WHEN: reading README.md back shows the second text.
4. Terminal (3 min): run python -m check. DONE WHEN: it prints the total.
5. Excel (7 min): open Excel, type Item/Amount with three rows and a SUM formula under them, save as reports\\check.xlsx. DONE WHEN: the file exists.
6. Checkpoint (2 min): code.checkpoint with the message "check".

FINAL REPORT (exactly this form):
STAGES: 1 ✓/✗ … 6 ✓/✗, each with the step that showed it
PROBLEMS: each failed step and its error, one line each
"""
