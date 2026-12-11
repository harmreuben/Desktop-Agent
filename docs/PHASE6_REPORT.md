# Phase 6 Report — Excel and Document Automation

## Objective

Real work on real spreadsheets and documents: read, analyse, create, edit, format, chart, summarise, merge and report. Formulas and figures must be checked, and **your originals are never changed** unless you approve it.

## How files are protected (`deskagent/office/files.py`)

- **Reading:** any file the file policy allows (your user folder, minus protected folders); up to 50 MB.
- **Creating:** new files only, in the DeskAgent workspace (`Documents\DeskAgent`); never over an existing file.
- **Editing:** only files inside the workspace. To work on one of your own files, the agent first makes a **working copy** in the workspace (`excel.working_copy`; CSV and .xls become .xlsx). The original isn't touched; the tests check this by comparing its SHA-256 before and after.
- **Backups:** before every edit, a timestamped copy goes to `workspace\.backups`. Backups themselves can never be edited.
- **Formula safety:** formulas may only refer to the same workbook. WEBSERVICE, CALL, REGISTER, DDE, HYPERLINK, links to other files and web addresses are refused.
- **Live Excel:** macros are force-disabled before a workbook is opened, and external links aren't updated.

## Tools

| Tool | What it does |
|---|---|
| `excel.inspect` / `excel.read` / `excel.analyse` | Sheets, columns, samples, formulas and charts; cell values; per-column totals, averages, min/max, common values and duplicates |
| `excel.working_copy` | Safe editable copy of your file |
| `excel.create` | New formatted workbook from data |
| `excel.write_cells`, `excel.set_formula` | Values and validated formulas (reports the calculated result when it can) |
| `excel.format`, `excel.conditional_format` | Styled header, banding, borders, widths, frozen header, filter buttons, number formats (number, currency in KES, percent, date); highlight rules and colour scales |
| `excel.sort`, `excel.query`, `excel.remove_duplicates` | Sort values-only tables; filter rows to a new sheet; de-duplicate to a new sheet |
| `excel.pivot`, `excel.merge`, `excel.chart`, `excel.export_csv` | Summary table with totals; join two tables; column/bar/line/pie charts; CSV export |
| **`excel.create_report`** | One-step report: Summary with **live formulas** (row count, totals, averages, per-filter counts and totals, SUMIF breakdown and chart), Data sheet, one sheet per filter. Every figure is recomputed two ways and must agree. |
| `excel.recalculate` *(Excel installed)* | Hidden Excel recalculates, saves results, lists error cells (#DIV/0!, #REF!, …) and can export a PDF |
| `document.read` | Text of Word (headings, bullets, tables), PowerPoint (slides, notes) and PDF (pages; flags scanned PDFs) |
| `word.create`, `powerpoint.create`, `pdf.merge` | New documents and decks; join PDFs |
| `desktop.open_file` | Show a result in its usual program (documents only, never programs or scripts) |

Every output file is recorded in the database (`file_records`, with SHA-256 and size), ready for Telegram to send back in Phase 8.

## Verification

- `excel.create_report` is only marked verified when every Summary formula, evaluated by DeskAgent's own formula engine, equals the same figure computed with pandas. Example from the tests: total 5,650.73; 4 unpaid invoices worth 1,450.23; per-customer totals.
- The formula engine handles SUM, AVERAGE, MIN, MAX, COUNT, COUNTA, ROUND, SUMIF, COUNTIF and cell arithmetic. Anything else is left to Excel; with Excel installed, `excel.recalculate` computes it.
- While checking the live-Excel code against xlwings' source, I found that xlwings by default turns error cells into empty values, which would have hidden `#DIV/0!`. Fixed (`err_to_str=True`).

## Tests

381 tests: 373 pass here; 1 live-Excel test (runs during setup on Windows, skipped if Excel isn't installed); 1 Credential Manager test; 6 real desktop tests. New: formula safety and evaluation; originals unchanged after edits; direct edits of originals refused; CSV conversion; no overwriting; backups; every Excel tool; the full report with exact figures and live formulas; Word, PowerPoint and PDF creation, reading and merging; the agent building a report end to end and recording the file; `open_file` refusing scripts.

## Limits

- Pivot tables are written as formatted summary tables (sums, averages, counts with totals), not interactive Excel PivotTables.
- `.xls` and CSV files are read, and converted to `.xlsx` when edited.
- Word to PDF and PowerPoint to PDF conversion aren't included (they need Word/PowerPoint automation). Excel to PDF works when Excel is installed.
