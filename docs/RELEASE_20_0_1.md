# DeskAgent 20.0.1

These fixes come from the first `/selftest` on the main PC (task #83), where 5 of 8 checks failed.

| Check that failed | Cause | Fix |
|---|---|---|
| Excel: save the workbook; Excel: close it | Opening Excel from Start shows its start screen (titled just "Excel"). The table was typed there, not into a workbook, so Save As had nothing to save. | Whenever Excel or Word is on its start screen, DeskAgent opens a blank document first: Esc, then Ctrl+N if Esc doesn't work. This applies to opening the app, typing a table, Excel actions and Save As. If it is still on the start screen, nothing is typed and the step says so. |
| VS Code: type a small Python file | VS Code brought back an old unsaved file ("● import os • Untitled-2"), and it was in front instead of the new file. This is also the likely cause of the wrong `__init__.py` text in task #82. | A new file must be a clean, unchanged "Untitled". Before saving, DeskAgent checks that the file's title starts with what was typed. If the text went into another unsaved file, nothing is saved and the step says so. VS Code's Save As box now gets up to 16 seconds to open. |
| Terminal: run that file | The file was missing because the VS Code check had failed. | A new check, "Terminal: Python answers" (`python --version`), tests the terminal on its own. |

Still open: the first Notepad check failed for a reason the report doesn't show (replacing the note then worked). `/diagnostics` from that PC will show why.
