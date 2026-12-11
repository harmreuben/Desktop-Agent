# DeskAgent 1.7.0: the major update (20 items)

The list of all 20 features is in the README ("What's new in 1.7.0").

## Tests
662 automated tests pass. New tests cover:
- coding in VS Code on screen (project settings, typing a file, editing a line)
- Git commits typed into a terminal (and Git's read-only commands staying quiet)
- agent.confirm
- a chain of three services, the usage meter, and the quick model writing the summary
- clicking text found by OCR
- the Live panel and Take / Give back control
- Emergency Stop shortcut rules
- the crash recovery dialog and Telegram /continue and /discard
- progress messages, the end-of-task report, and /diagnostics containing no secrets
- the update button, and that the checklist and update scripts ship with the project

## Must be checked on the user's PC (run `Run PC checklist.cmd`)
- real mouse and keyboard; cursor accuracy on every monitor at the real scaling
- VS Code's real Save As and Open Folder boxes; the `.vscode/settings.json` stopping auto-brackets in the user's VS Code (some extensions add their own)
- Excel key tips (Alt H O I) in the user's Excel language
- Windows Terminal or console accepting the typed command in the DeskAgent terminal window
- a real 2-hour session: it depends on the AI model following the time notes; `flash-lite` models often stop early

## Known limits
- Typing at 1–3 keys a second makes big projects slow (a 1,000-character file takes about 8–9 minutes).
- `edit_lines` in Notepad moves down line by line (Go To is off when word wrap is on); VS Code is preferred.
- The chain switches to the next service only when one is busy, down or has retired its model, never because of a bad answer.

## 1.7.1: keys only go to the window they are meant for (from the video of task #38)

**What the video showed:** Windows+E opened File Explorer, but Windows left Chrome in front. The folder path was then typed into Chrome's address bar ("This site doesn't support a secure connection"), the folder was never made, and the cursor never moved, because that flow used only keys.

**The fix:**
- `activate()` brings a window to the front the way a person does: the cursor goes to the window's title bar and clicks. Only if that spot is covered is Windows asked directly. If the window still is not in front, the step stops and **nothing is typed**.
- `type_into()` / `press_into()` check before every few keys that the window is still in front. If anything else takes the keyboard, typing stops at once and the step reports how far it got.
- This applies to:
  - File Explorer, Notepad, VS Code, Excel and the Save As / Open boxes
  - the DeskAgent terminal
  - the browser address bar
  - desktop.type_text, desktop.press_keys, edit_lines and excel_action in Screen mode
- **More cursor work:**
  - Start is opened by clicking the Start button on the taskbar (the Windows key is only a fallback).
  - File Explorer's address bar is clicked before typing.
  - Each window is clicked to the front before anything is typed into it.
- New tests: Chrome keeping the keyboard (no key typed, folder not made), losing the keyboard in the middle of typing (stops after the keys already typed), and Start opened by the cursor.

## 1.7.2: VS Code really means VS Code, and an even cursor

**Notepad opened instead of VS Code. There were two causes:**
- desktop.open_project_in_vscode typed the project's .vscode/settings.json in Notepad before opening VS Code.
- desktop.write_file used Notepad unless the AI named VS Code.

**Fix:**
- The project folder (and .vscode) is made in File Explorer, opened in VS Code through its Open Folder box, then a new VS Code file has the settings typed **on one line**. A new file is plain text, and without line breaks nothing can be auto-indented. It is saved as .vscode/settings.json and checked as JSON.
- desktop.write_file now defaults to "auto": code files (.py, .js, .html, .json and others) go to VS Code, as does anything typed while VS Code is open. Before any code is typed, its project is opened in VS Code with the typing-safe settings.

**Uneven cursor.** Each step of a move waited with a plain sleep, and Windows' default timer only ticks every 15.6 ms, so steps took 15 or 31 ms at random, which shows as stutter.

**Fix:**
- While the cursor moves, the timer is set to 1 ms (timeBeginPeriod), and is released straight after.
- Each point's moment is measured from the start of the move, so a late step never slows down the rest.
- If a point is late, it is skipped instead of making the cursor crawl.
- 100 points a second instead of 60.

New tests: no Notepad when VS Code is asked for; a code file going to VS Code without naming it; even timing of every point of a move.

## 1.7.3: the project search stays inside your folders

On the Windows test run, the search for a file's project (the nearest folder with `.vscode`) climbed past the workspace. It reached `C:\Users\<you>\.vscode`, the folder VS Code itself keeps in your user folder, and treated the user folder as the project; the typing-safe settings could be written there. Now:
- the search stops at the DeskAgent workspace or the approved coding folder that holds the file
- a project must be a folder inside the workspace or a coding folder; it can never be the workspace itself

The test `test_project_search_never_climbs_above_the_workspace` recreates the Windows layout.

## 1.7.4: two test-run fixes from Windows

- The pause test gave the task only 0.4 s to reach its pause point. A busy PC needs longer, so it now waits up to 10 s. Pausing itself was already working.
- Live Excel: if Windows refuses to start a hidden Excel ("Server execution failed", usually because another Excel is closing, stuck or waiting on a dialog), it tries once more after 3 s. If that also fails, it says how to clear it.

## 1.7.5: keeping tasks going when an AI service fails

These come from tasks #43 and #44: Gemini sent a 401 (key refused) and then a 503 ("high demand"), with no backup set up.
- **Key refused or missing.** When the main service's key is refused or missing, the next service in the chain answers. A refused key is never retried on the same service's other model, because it is the same key. If the main service has no key saved but backups exist, the backups answer.
- **More patience with a busy service.** Retries now wait 5, 15, 30 and 60 seconds (about 2 minutes) before giving up; it was 3, 8 and 15 seconds.
- **No backup set up.** A "busy" error now ends with a tip on adding a backup service.
- Gemini and Anthropic never send a request without a key; the error says where to add it.

## 1.7.6: typing goes into the VS Code editor, and capitals stay capital (from a screenshot)

- **VS Code opened with the keyboard in its chat panel.** There, Ctrl+N starts a new chat, so the settings were typed into the Copilot chat box. Nothing was sent, because no Enter was pressed. Now:
  - Ctrl+1 puts the keyboard into the editor first.
  - After Ctrl+N, the window title must show "Untitled" before a single key is typed.
  - Before an edit, the title must show the file's name.
- **Capital letters came out lowercase** ("autoClosingTags" became "autoclosingtags"). Typing with real key codes added Shift for symbols but not for letters. Every capital letter now gets an explicit Shift.
