# DeskAgent 1.8.5 — fixes from the diagnostics of tasks #40–#59

Everything here comes from DeskAgent's own task log, not from guesses.

1. **Deleted coding folder no longer crashes `code.list_projects`** (tasks #53, #55, #58, #59: `[WinError 3] ...scoe-school-system`).
   A coding folder that no longer exists is listed as "does not exist yet" and skipped.
2. **The coding tools now see projects built on screen** (tasks #55–#59: "There is no project folder at ...\DeskAgent\projects\duka-tracker").
   On-screen tools build projects in `DeskAgent\<name>`; the coding tools only looked in `DeskAgent\projects\<name>`, so
   running tests, reading files and Git checkpoints failed and the AI wandered off. Both places are searched now.
3. **VS Code settings never fail a job again.** Tasks #56, #57 and #59 spent 17–50 minutes on settings.json. Now there is
   one attempt; if it cannot be confirmed the job goes on with a note (every file is still checked after saving).
4. **Existing settings.json is retyped in Plain Text mode** (Ctrl+K M). In JSON mode VS Code dropped letters
   ("editor.aBrackets") and added braces ("Extra data").
5. **The settings file is about 40% shorter** (822 characters instead of ~1,460) because every character is typed at human
   speed: it saves several minutes per project.
6. **No tool may type into or edit any settings.json** (desktop.write_file, desktop.type_text, desktop.edit_lines).
7. **The time you ask for wins over Settings** ("work for 5 hours" up to 12 hours), VS Code's open window is reused instead
   of opening a new "Welcome" window each time, and AI buttons (Copilot, Claude...) are never clicked.
8. **A saved file that is slow to appear** (the demo, task #54: `[Errno 2] ... demo-100630.txt`) is waited for, and a
   missing file is reported clearly instead of as a raw Windows error.
