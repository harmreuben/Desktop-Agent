# Screen mode (version 1.1.0)

## What was built
- **The AI can see.** `ChatMessage.images` carries JPEG screenshots to all providers: OpenAI-compatible (`image_url` data URLs, which covers OpenRouter and Ollama), Anthropic (base64 image blocks) and Gemini (`inline_data`). The planner attaches the latest two screenshots to its next round.
- **`desktop.look`** shows the main screen or one window.
  - **The picture:** scaled to at most 1,400 px wide, with a grid every 100 px whose labels are **real screen coordinates** (multi-monitor offsets included), so the AI can give `click_at` positions directly. A screenshot is about 100–300 KB.
  - **The text it gets alongside:** the open windows, the active window's named controls with their centre points, and OCR text with centre points (wrapped as untrusted).
- **`desktop.open_in`** opens a file or folder in a chosen app (VS Code, Notepad, Excel, Word, PowerPoint, Paint, File Explorer). VS Code is found in the usual install folders. The path must be readable under the file policy or inside an approved coding folder. It uses `os.startfile(program, "open", argument)`, so no shell is involved.
- **Screen mode** (migration `0004_on_screen`, `tasks.on_screen`)
  - **Tools:** the registry keeps desktop, browser and read-only tools, plus tests and checkpoints in the background, and leaves out every direct file-writing tool, so the work has to go through the apps.
  - **Instructions to the AI:** look first, at most 3 actions per round, look again, save with the app, then verify by reading the file.
  - **Rounds:** up to 30 planning rounds instead of 8. Screen mode needs Windows desktop control.
- **Protection:** VS Code's terminal shortcuts (Ctrl+`, Ctrl+Shift+`, and the external-terminal shortcut) are blocked like other terminals.
- **Controls:** "Do it on screen" in Chat, a "Work on screen" tile on the Start page, `/screen` on Telegram (with "(on screen)" in its reply), `ask --screen`, `"on_screen"` in the local API, and the Settings option "Do tasks on screen by default".
- **Build:** `build_release.ps1` finds any installed Inno Setup version.

## Tests
599 passed and 8 skipped. The new tests cover:
- grid scaling and offsets
- the screen tool set leaving out the shortcuts
- terminal keys being blocked
- a full screen task where the AI looks, then receives the JPEG and the control list, then types
- Screen mode needing Windows
- `open_in` with VS Code, and its path check
- all three providers receiving the image
- the Chat option, the Start tile, the default setting, and Telegram `/screen`

## Known limits
- **Speed and reliability depend on the AI model's vision and on the app.** Unusual layouts, animations or pop-ups can need extra look rounds.
- **Apps that don't expose their buttons** (some games, remote desktops) can only be used by coordinates.

## 1.2.3: closing windows and follow-up questions

- New tool `desktop.close_window`. It closes a window the way clicking its X does. In Screen mode the real cursor moves to the X. If the app asks "Save changes?", the window stays open and you are told; nothing is ever discarded without your approval ("Don't save" is a danger word). Protected apps stay protected, and Alt+F4 stays blocked.
- Chrome tabs are closed with Ctrl+W on the focused tab (allowed; it is not a blocked key).
- Follow-up messages: when you send a message within 60 minutes of your previous task (same Telegram account, or the same Chat window), the AI is shown what that task was, how it ended and which steps failed. "Why?", "did it work?" and "try again" now make sense. One Telegram user never sees another user's tasks.
- The AI now describes DeskAgent correctly: normal mode uses Windows accessibility (no cursor movement); Screen mode moves the real cursor.

## 1.2.4: the cursor by default

- Screen mode is now ON by default on Windows, for Chat and Telegram. Plain Telegram messages run on screen with the visible cursor; there is no need to type /screen. Turn it off with `/screenmode off` (or Settings → General).
- In Screen mode DeskAgent never clicks invisibly. If a button can't be found on screen, the step fails with a hint and the AI looks at the screen and clicks by coordinates instead.
- Bringing a window to the front moves the cursor to it.
- The AI is told the user is watching: it clicks visible buttons rather than using shortcuts, and clicks into a field before typing.
- `/status` now shows the version, AI model, whether Screen mode is on, and why the last task ended.

## 1.3.0: finished agent

- Screen mode can now create spreadsheets, reports, Word documents and text files in the background (excel.*, word.create, files.write_text), then opens them on screen. Deleting and replacing originals stay out of Screen mode, and they still need approval elsewhere.
- Telegram: a "Started" message, the current step in /status, /screenshot on demand (approvers only, audited), and /screenshots on|off for a picture at the end of each on-screen task (off by default).
- /status warns when a "lite" AI model is in use.
- Tests: 624 passed.

## 1.3.1: the AI sees every tool's full argument shape

- Task #27 failed with "word.create: sections: Extra inputs are not permitted". The tool list given to the AI dropped the shape of nested arguments (Word sections, Excel sheets and filters), so the AI had to guess field names. Nested shapes are now written out in full for word.create, excel.create, excel.create_report, excel.query and powerpoint.create.
- Word sections also accept the common names models use (title, content, text, items, a plain string).

## 1.3.2: approval timing fix

- If an approval was answered at the exact moment the agent checked it, the agent could read the request just before the answer was saved. It then logged a false "approval.tampered" and lost who approved. It now reads its own record of the answer first, and the database row after. A new test reproduces the timing.

## 1.3.3: the cursor follows the work

- In Screen mode, after an app, file or project opens, the cursor glides to that window's title bar. It only moves there and never clicks.
- The AI's description of itself is accurate again: Screen mode is on by default, and the cursor stays still only while a file is being made in the background (about a second) and for answer-only questions.

## 1.4.0: strictly visible Screen mode

- The user's requirement: every move, every keystroke and every step on screen, with nothing in the background.
- New on-screen tools:
  - desktop.write_file: Notepad, every character typed, saved through Save As (quoted path), then the saved text is compared with what was meant.
  - desktop.make_folder: File Explorer, Ctrl+Shift+N, the name typed.
  - desktop.type_table: cells typed with Tab and Enter.
  - desktop.save_as: the app's own Save As box (F12 for Office).
- desktop.type_text never pastes in Screen mode.
- Commands in Screen mode (code.run, code.run_tests, code.create_venv, code.start_server) open their own console window via `deskagent-cli show-run`. The window prints the command and streams its output; DeskAgent reads the same output from a log. Servers keep their window until stopped. The agent still never types into terminals.
- Removed from Screen mode: code.write_file / edit_file / create_project / checkpoint, files.write_text, excel.*, word.*, powerpoint.*, browser.* (Playwright clicks are invisible).
- Replacing an existing file on screen needs approval.
- Not shown, because nothing changes: the AI's thinking, screenshots, and read-only checks.

## 1.4.1: fixes from task #31

- **Doubled paths.** A relative path such as "Documents/DeskAgent/visible-demo" was put under the workspace a second time (Documents\DeskAgent\Documents\DeskAgent\...), so File Explorer was asked to make the wrong folders. Paths that start with a home folder or the workspace name are now resolved once.
- **Changing window titles.** Win11 Notepad renames its window after the text as soon as you type ("Untitled - Notepad" becomes "*for i in range(1, 6) - Notepad"). Window lookups now fall back to the app's name, and the AI is told to use app names and not to open a second copy to retry.
- **Save As box detection.** If the box's title isn't recognised, the app's newly active window is used.

## 1.5.0: like a person, every time

- **Visible-only by default.** Wherever desktop control exists (Windows), every task with something to do runs in Screen mode, from every source: Chat, Telegram, `deskagent-cli ask`, the local API and follow-up milestones. Only the user can switch background mode on (Settings or /screenmode off).
- **Commands are typed.** Screen-mode commands open a DeskAgent terminal window that shows a prompt. DeskAgent focuses it and types the command key by key, then presses Enter. The terminal compares what was typed with the exact command DeskAgent checked and runs only that; anything else runs nothing (exit 126). Only this terminal, found by its unique title, is typed into; all other terminals stay protected.

## 1.5.1: approval timing, properly

- The 1.3.2 fix closed one gap and opened the opposite one. If the database row was saved a moment before the in-memory answer, a real "yes" looked like tampering and was rejected (seen on the Windows test run).
- A decision's database write and in-memory answer now happen under one lock, and wait() reads both under the same lock, so it can never see half a decision. Tests cover both orders.
