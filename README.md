# DeskAgent — Universal AI Desktop Agent (Windows)

A local AI agent that plans and carries out work on your Windows PC, with remote control through Telegram. Built in 11 supervised phases. See `docs/ARCHITECTURE.md` for the full design.

**Current status: all 11 phases complete, plus Screen mode and working on its own (version 1.7.0)** (foundation; desktop app; AI providers, planner, chat, local API; Windows computer control; Human-Speed engine; Excel and documents; coding engine; Telegram remote control; memory and work sessions). Includes browser automation, approvals and a Windows installer. For day-to-day use, see `docs/USER_GUIDE.md`. Nothing is claimed here until it is built and tested.

## Install with the Windows installer (no Python needed)

On your development PC, build the installer once:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build_release.ps1
```

This runs the tests, builds `dist\DeskAgent\` (with Python inside), checks the build, and makes:
- `dist\DeskAgent-Setup-1.7.0.exe`, the installer
- `dist\DeskAgent-1.7.0-portable.zip`, which you unzip anywhere and then run `DeskAgent.exe`

It installs Inno Setup with winget if it's missing. Add `-SkipTests` to build faster, or `-SkipInstaller` for the portable zip only.

**On any Windows 10/11 PC**, run `DeskAgent-Setup-1.7.0.exe`:
- **No admin rights needed.** It installs to `%LOCALAPPDATA%\Programs\DeskAgent`.
- **Shortcuts:** it adds Start menu entries (DeskAgent, DeskAgent health check and Uninstall), an optional desktop shortcut, and optional "Start DeskAgent when I sign in".
- **Warning screen:** the installer isn't code-signed, so Windows SmartScreen may say "Windows protected your PC". Click **More info → Run anyway**.
- **Updating:** install a newer Setup over the old one. Your data is kept.
- **Uninstalling:** this removes the program but keeps your data (`%LOCALAPPDATA%\DeskAgent`, `Documents\DeskAgent`) and your keys (Credential Manager). It tells you where they are.
- **Python projects:** the installed app needs Python on the PC only for coding tasks in Python projects. Edge (for web tasks) is already part of Windows, and Excel is optional.
- **Carrying your data over:** use `deskagent-cli backup create` on the old PC (or `python -m deskagent backup create` from source), then `deskagent-cli backup restore <file>` on the new one. Close DeskAgent first.

The rest of this README is about running DeskAgent from source.

## What's new in 20.1.0

One update with everything since 20.0 (docs/RELEASE_20_1_0.md):
- **Crash and wrong-file fixes.** A window closing mid-step no longer kills a long job. DeskAgent now checks VS Code's full path before typing into a file.
- **Saved projects and a line-up.** `/save`, `/saved` and `/lineup` run projects one after another, and `/schedule daily 21:00 lineup` starts them on a schedule.
- **Diagnostics in Telegram.** A job that fails or ends with problems sends its diagnostics zip to the chat by itself (`/autodiag off` stops this).
- **Checks and paste mode.** `/check` is a 30-minute test project to run after each update. `/paste on` pastes code files in VS Code; it is off by default.
- **One-command publishing.** `scripts\apply_update.ps1 <zip>` copies the update in, commits, pushes and tags it.

## What's new in 20.0.4

Self-update now works on GitHub's side (docs/RELEASE_20_0_4.md). GitHub's build server no longer runs the health check that needs a real desktop, which had stopped every release from being published.

## What's new in 20.0.3

Fixes from task #87 (docs/RELEASE_20_0_3.md):
- A timed job that stops early is sent back more often, each time with its own list of stages to check.
- The report says plainly when a job ended early.
- A problem counts as solved only when a step shows it.
- A Windows pop-up over a close button is dismissed.

## What's new in 20.0.2

A more premium look (docs/RELEASE_20_0_2.md). Nothing about what DeskAgent does, or its safety rules, has changed.
- A calmer graphite theme.
- A grouped sidebar with icons and a live status.
- A Start page with a command bar and starting-point cards.
- A Dashboard with key numbers, the current job as the main card, and coloured recent tasks.

## What's new in 20.0.1

Fixes from the first `/selftest` on the main PC (docs/RELEASE_20_0_1.md):
- Excel's start screen is left for a blank workbook before anything is typed or saved.
- Text typed into an old unsaved VS Code file is never saved.
- The terminal is checked on its own.

## What's new in 20.0.0

20.0.0 is one complete update from 5.0.1 to 20.0, for Windows (docs/RELEASE_20_0_0.md has a table of each version). Anything that runs on its own stays off until you switch it on.

- **7.0:**
  - click by description;
  - pop-up boxes closed gently, never answered when they ask a real question;
  - Excel in another language falls back to click by description.
- **8.0:**
  - WhatsApp Web;
  - Outlook on the web;
  - invoices in Excel with formulas, checked;
  - Google Sheets. Sending always asks first.
- **9.0, 17.0, 20.0:** a team folder shared by your PCs (status, shared lessons, `/handoff pc2 <job>`, `/team`).
- **10.0, 20.0:** `/project`, a goal over several days, one part a day after you approve, with every day's report kept.
- **11.0:**
  - `/tell` changes a running job's course;
  - spoken stop/pause/resume/cancel;
  - `/speak` reads results aloud or sends them as sound.
- **12.0:** `/teach` writes a recipe from a job you do yourself. It never records your keys.
- **13.0, 18.0:** recipe files and starter recipes (M-Pesa summary, bookkeeping, payroll draft, sales, school report), plus `/audit`.
- **15.0:** a control panel in your browser on this PC (Settings → Local API → Open the control panel).
- **16.0:** `/watch` screen pictures on your phone.
- **19.0:** `/selfreview` proposes lessons from recent failures, and you approve them.

## What's new in 6.0.0

See docs/RELEASE_6_0_0.md. It fixes what task #82 showed and adds the 6.0 reliability work plus the Windows features from the 7–16 roadmap that could be built and tested.

- **Long jobs:**
  - a timed job that says "done" hours early is sent back to check every stage;
  - failing tests are one problem, and a rerun with nothing changed is refused until a file is fixed;
  - the final report may not claim "completed" while problems remain.
- **Files:**
  - code and Markdown always go to VS Code;
  - replacing a file in Notepad types over the opened file;
  - a "replace it?" question that was not answered is reported instead of looking saved.
- **Typing:** every key checks that the window still has the keyboard. After a notification or pop-up, typing carries on at the exact character. The error names what came in front.
- **New commands and tools:**
  - `/selftest` (and the button on Live Desktop) checks Notepad, VS Code, the terminal and Excel on this PC one by one, with no AI;
  - click by description (7.0);
  - WhatsApp Web after your yes (8.0);
  - `/recipe` saved jobs (13.0);
  - `/watch` screen pictures on your phone for a set time (16.0).

## What's new in 5.0.1

- The Dashboard scrolls instead of squashing its cards on a 1366×768 screen (docs/RELEASE_5_0_1.md).

## What's new in 5.0.0

See docs/RELEASE_5_0_0.md (it includes everything in 3.0.0 below).

- **Never lose work**: an interrupted job carries on with the time that was left and its fix-later list; a locked
  screen or an admin prompt pauses the job instead of failing it; updates can wait per PC, test themselves and go
  back to the previous version if they fail.
- **Both PCs in one Telegram group**: `/pcname pc2`, `/usehere`, then `/pc1 …` or `/pc2 …`; `/pcs` shows both.
- **Scheduled jobs** (off until `/schedule on`), **voice notes** become tasks, **email from Gmail** after your yes.
- **Lessons** from fixed problems are reused in later jobs; a **live job panel** on the Dashboard; **more Excel**
  on screen (freeze, filter, sort, formats, tables, AutoSum, sheets).

## What's new in 3.0.0

See docs/RELEASE_3_0_0.md.

- **A failed step no longer stops the job.** It goes on a numbered fix-later list, the task carries on with the
  rest, and at the end the AI solves each listed problem another way. The report says what was fixed and what is
  not solved (Telegram: `🟡 Task #N finished, 2 problem(s) not solved`). Your "no" to an approval still stops a task.
- **Updates install themselves** from GitHub Releases on every PC, after a SHA-256 check and only when no task is
  running (Settings → General → Updates from GitHub, Telegram `/update`). Publishing: push a tag `v3.0.1`.
- **The whole PC**: any app by name (Start, taskbar, desktop icon), any file, any normal folder; deleting moves items
  to the Recycle Bin after you approve. System folders, AppData, key folders, terminals and password managers stay
  off-limits.
- **Second-PC fixes**: the terminal now opens when DeskAgent runs from source, `python -m <your package>` runs,
  VS Code can no longer reformat typed files, and windows come to the front more reliably.

## What's new in 1.8.6

See docs/RELEASE_1_8_6.md.

- A long prompt that Telegram cuts into parts is joined into one task.
- The agent closes the apps it opened when a task ends (never discarding unsaved work, never touching your windows).
- Save As waits for the workbook, retries once, and the box it opens can be seen and typed into.
- Tests fall back to unittest when pytest is not installed; a long job is not stopped by old failures.
- Excel checks count charts correctly; a time-to-type guard refuses files that cannot be typed in the time left.

## What's new in 1.8.5

- Coding tools find projects built on screen (so tests can be run); a deleted coding folder no longer crashes them.
- VS Code settings are best effort: one attempt, then the work goes on. The settings file is 40% shorter.
- The time asked for in your message wins over the Settings limit (up to 12 hours).

## What's new in 1.8.4

- Fixing a file that is open in VS Code types over it and saves (no more stray "Untitled-1" and failed saves).
- The AI no longer writes VS Code's settings file itself; DeskAgent does.
- Claude and other AI assistant buttons are blocked as well as Copilot.

## What's new in 1.8.3

- Fixes two tests that failed on Windows in 1.8.2 (no change to how DeskAgent behaves).

## What's new in 1.8.2

- No more false "you used the mouse" pauses when Windows moves the pointer by itself (dialog "Snap To").

## What's new in 1.8.1

- Code typed in VS Code keeps its exact indentation (VS Code's own auto-indent is undone line by line).
- A file the task made itself can be retyped to fix it without asking you.
- Long timed tasks ("work for 4 hours") get one recovery per 20 minutes instead of three in total.

## What's new in 1.8.0

See docs/RELEASE_1_8_0.md: time from your message is enforced, a safer updater, `/demo` (a test with no AI), a screenshot when a task fails, waiting out busy AI services, cheaper requests, `/ai test` for pictures, `/ai` to manage services from Telegram, a Caps Lock check, and a list of windows left open after a failure.

## What's new in 1.7.0

**Visible work and coding**
1. `desktop.open_project_in_vscode` makes the project folder, types a `.vscode/settings.json` that turns off VS Code's automatic brackets, quotes and indentation (so typed code stays exact), and opens the folder in VS Code. `desktop.write_file` with `app: "vs code"` types each file straight into VS Code.
2. **Timed sessions.** "Work for 2 hours" is understood: every round the AI is told how long it has been working and how much time is left, and up to 240 rounds are allowed. A task stops at the time and step limits in Settings → Limits (default 120 minutes and 1,000 steps; raise the time limit above 120 for a full 2-hour session).
3. `desktop.edit_lines` changes part of a file: Ctrl+G to the line, the lines selected, only the new text typed, then saved and checked.
4. **Git checkpoints** (`git add`, `git commit`) are typed into a terminal you can see. Git commands that only look at the project stay quiet.
5. `desktop.excel_action` does common Excel jobs with Excel's own keys: Go To, bold, autofit, thousands format, chart (Alt+F1), formulas and fill down.
6. `agent.confirm` asks for your yes before submitting a web form, sending or buying.

**AI services**

7. **Several services in a chain.** Settings → AI providers → "Use as a backup" (in the order you tick them). When one is busy, out of quota or down, the next one answers.
8. **Usage meter.** Requests, tokens and limit hits per service per day, shown in Settings, on the Live page and in `/status`.
9. **Quick model.** An optional cheaper model of your default service writes the end-of-task summaries.
10. `desktop.click_text` reads the screen on your PC (OCR) and clicks the words, with no screenshot sent to the AI.

**Control and safety**

11. **Live panel.** Shows the task, the step it is doing now, the active window, the cursor, the last target, your screens and the AI.
12. **Take control / Give back control** buttons on the Live page, plus `/takeover` and `/giveback` on Telegram. Moving the mouse never gives control back by itself.
13. **Emergency Stop shortcut** can be changed in Settings → Security. It needs at least two of Ctrl, Alt and Shift.
14. **Display changes are noticed.** When the display changes, the next look says that earlier coordinates are no longer valid. Clicks report whether the screen changed.
15. **After a crash or restart**, each interrupted task is shown with what was finished and what was not. You choose Continue, Don't continue or Decide later (`/continue N`, `/discard N` on Telegram). Continuing checks what was done first and never repeats sending, paying, deleting or submitting.

**Telegram and reports**

16. `/progress 15` sends a progress message every 15 minutes while a task runs (with a screenshot if `/screenshots on`).
17. **End-of-task report** in the result message: time used, steps done or failed, and the files made.
18. `/diagnostics` (or Settings → Storage → "Save diagnostics report") makes one zip for getting help. It never contains keys, tokens, PINs or passwords.

**Install and checks**

19. **Settings → General → "Update from Downloads"** (or double-click `Update DeskAgent.cmd`) unzips the newest update from Downloads, builds the installer and opens it, with no typing.
20. Double-click **`Run PC checklist.cmd`**: it runs the health check, all tests, the real mouse and keyboard tests and the cursor accuracy check, then saves one report on your Desktop to send.

## Requirements

- Windows 10 or 11
- Python 3.12 (3.11 works) from python.org, with "Add python.exe to PATH" ticked
- Git for Windows (needed for coding checkpoints)
- Node.js LTS (optional: only for JavaScript projects)
- VS Code (recommended)

## Install or update

1. Unzip the package to `C:\Projects\ai-desktop-agent`.
2. Open PowerShell in that folder and run:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1
   ```

   This creates `.venv`, installs the packages, creates `.env`, sets up the database, runs the health check and runs every test. It ends with **"Setup complete. Everything passed."**

   To update to a new phase: unzip the new package over the same folder (your `.env`, `.venv`, `.git` and data are kept) and run the same command again.

   **From 3.0 on, updates install themselves.** DeskAgent checks the newest GitHub release of
   `harmreuben/Desktop-Agent` every few hours, checks its SHA-256 and installs it when no task is running, then
   restarts. Settings → General → Updates from GitHub (or Telegram `/update`) shows and controls this.

   **Publishing an update for every PC:** raise `__version__` in `deskagent/__init__.py` and `AppVersion` in
   `packaging/deskagent.iss`, write `docs/RELEASE_x_y_z.md`, commit and push, then:

   ```powershell
   git tag v3.0.1
   git push origin v3.0.1
   ```

   **From 20.1 on, one command does all of that for a downloaded update zip** (copy in, commit, push, tag):

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\scripts\apply_update.ps1 "$env:USERPROFILE\Downloads\ai-desktop-agent-vX.zip"
   ```

   GitHub builds the installer and the release by itself (`.github/workflows/release.yml`). If GitHub Actions is not
   available, run `scripts\publish_release.ps1` on this PC instead (needs the GitHub CLI: `winget install GitHub.cli`).

3. (Optional) Put it under version control:

   ```powershell
   git init
   git add .
   git commit -m "Phase 1: foundation"
   ```

## Everyday commands

Activate the environment first: `.\.venv\Scripts\Activate.ps1`

| Command | What it does |
|---|---|
| `.\scripts\start.ps1` | Open the desktop app. |
| `python -m deskagent app` | Open the desktop app from the terminal (shows any error messages). |
| `python -m deskagent test-ai` | Send one short message to your default AI provider. |
| `python -m deskagent ask "List the CSV files in my Documents"` | Run one task now and print the plan, steps and result. |
| `python -m deskagent ask --mode review "Review the project calc"` | Look only and report (`--mode plan` proposes a plan). Nothing is changed. |
| `python -m deskagent backup create` / `backup restore <zip>` | Back up settings, history and files (no keys), or restore them, e.g. on a new PC. |
| `python -m deskagent telegram test` | Check the saved Telegram bot token (shows your bot's @name). |
| `python -m deskagent telegram run` | Serve the Telegram bot from this terminal (Ctrl+C stops). The app can run it too. |
| `python -m deskagent doctor` | Health check (Python, database, Credential Manager). |
| `python -m deskagent init` | Create the data folder and apply database migrations. |
| `python -m deskagent secret set openai_api_key` | Save a key in Windows Credential Manager (typing is hidden). |
| `python -m deskagent secret status` | Show which secrets are set, without showing them. |
| `python -m deskagent secret delete openai_api_key` | Remove a saved secret. |
| `python -m deskagent retention` | Delete logs older than the retention settings. |
| `.\scripts\run_tests.ps1` | Run all tests. |
| `.\scripts\run_tests.ps1 -Windows` | Run only the tests that need a real Windows desktop. |
| `.\scripts\run_tests.ps1 -Desktop` | Real mouse and keyboard tests (opens Notepad and File Explorer). Close Notepad first and keep your hands off for about a minute. |

Known secret names: `openai_api_key`, `anthropic_api_key`, `gemini_api_key`, `local_model_api_key`, `telegram_bot_token`, `local_api_token`, `approval_pin`.

## Emergency stop

Press **Ctrl+Alt+Shift+S** anywhere, or click the red **Emergency stop** button in the sidebar. The agent loses mouse and keyboard control immediately and running tasks are cancelled. Click **Resume control** when you're ready. Pushing the mouse into the top-left corner of the screen does the same.

**Pausing instead of stopping:** if you move the mouse or type while the agent is working, it pauses where it is (nothing is cancelled). Click **Resume agent** in the sidebar to let it continue. You can switch this off on the Human-Speed page. The sidebar's **Pause agent** button pauses it by hand.

## What the agent may touch

| Action | Where |
|---|---|
| Read and list files | Anywhere on the PC (3.0), **except** `AppData`, `.ssh` and other key folders, `C:\Windows\System32\config`, `ProgramData` and DeskAgent's own data |
| Create and change files | Any normal folder on the PC (3.0); new work goes in `Documents\DeskAgent` unless you name another folder. Never in Windows or program folders. Replacing an existing file asks you first. (Setting `files.reach` = `home` brings back the 2.x rule: only the workspace.) |
| Edit spreadsheets | Only copies in the workspace. Your own files are copied first and never changed; every edit is backed up in `Documents\DeskAgent\.backups` |
| Use desktop apps (open, focus, type, click, read the screen) | Any installed app, opened by name from an open window, its taskbar button, Start or its desktop icon (3.0) |
| Never controlled | Terminals (cmd, PowerShell, Windows Terminal), Settings, Registry, Task Manager, Control Panel, password managers, the Run box, DeskAgent itself |
| Coding projects (create, read, edit, run, test, commit) | Any normal folder on the PC (3.0), as well as your **coding folders** (`Documents\DeskAgent\projects` plus folders you add in Settings → General → Coding folders). Every edit is backed up in `Documents\DeskAgent\.backups\code`, and each verified change can be a Git checkpoint |
| Commands in coding projects | python, pip (into the project's own `.venv` only), pytest, node, npm, npx (a short list of packages), and safe git subcommands. No shell, so `&&`, pipes and redirects do nothing. Time-limited; the whole process tree is killed on timeout or stop |
| Never in coding | Reading or writing `.env`, keys and credential files; editing inside `.git`, `.venv` or `node_modules`; `git push/pull/reset/clean`; global installs; `python -c` |
| Delete files or folders (to the Recycle Bin, with `desktop.delete_files`, which names every item in the request), replace an original, click Send/Pay/Delete/Submit in an app or website, submit a form, risky git commands (push, reset…) | **Only after you approve that one action** on the Approvals page or in Telegram. No answer within 10 minutes means no. Payments and security changes approved from Telegram also need your PIN. |
| Press Delete or Alt+F4, control terminals, system settings, password managers, DeskAgent or Telegram | Never. |

**About code the agent runs:** a program in your project runs with your Windows permissions, like code you run yourself. Keep coding folders for projects you trust.

## Working on its own

Give one instruction and DeskAgent carries it through without you typing commands:
- **It finishes the job.** When it builds something runnable (an app, API or website), it creates the environment, installs what's needed, runs the tests, starts the app, and opens it in **your** browser, then tells you the address.
- **Big jobs come in milestones.** "Build a shop like Shopify" won't be refused. The agent builds the first working milestone (tested and checkpointed), then queues the next one as a follow-up task, which starts by itself, and so on. Each milestone is reported in Chat and on Telegram. The limit is set under Settings → General → **Working on its own** (default 10 follow-ups).
- **A failed step does not stop the job (3.0).** It goes on a numbered fix-later list and the task carries on with the rest; at the end (or in the last 15 % of a timed job) the AI solves each listed problem with a different approach and checks it. The report lists what was fixed and what is not solved, so nothing is hidden: a job with unsolved problems is reported as "finished, N problems not solved", and a job where nothing worked is reported as failed. After 8 failures in a row it waits a minute and tells you; after 24 in a row with nothing working it stops with the report. If you say no to an approval or press Stop, it stops and never works around that; an approval nobody answers skips only that one action.
- **Stop any time** with the red button, `/stop`, or by cancelling the queued follow-up. Approvals still ask you first.

## Telegram: watching from your phone

- When a task starts you get "▶ Started task #N", and when it ends you get the result plus any files it made.
- `/status` shows what it's doing right now (the current step), the version, the AI model and Screen mode.
- `/screenshot` sends a picture of the screen right now. Only accounts allowed to approve actions can use it, and each one is recorded in the audit log.
- `/screenshots on` also sends a picture of the screen at the end of every on-screen task. It's off by default because the picture shows whatever is open on your screen.
- Follow-up messages such as "why?", "did it work?" or "try again" within an hour are understood in the context of your previous task.

## Screen mode (work like a person)

On Windows, Screen mode is **on by default** for Chat and Telegram. Turn it off with Settings → General → **Screen mode** or `/screenmode off` on Telegram; you can still pick it for one task with **Do it on screen**, `/screen …` or `ask --screen`.

**Screen mode is strictly visible: nothing that changes anything happens out of sight.**
- **Files and code** are typed key by key in Notepad and saved through the Save As box. They are then shown in VS Code.
- **Folders** are made in File Explorer.
- **Spreadsheets** are typed into Excel cell by cell, then formatted and saved by clicking the ribbon and using Save As.
- **Word documents** are typed into Word.
- **Commands** (tests, pip installs, virtual environments, servers) are typed key by key into a terminal window that DeskAgent opens, and run there with their output on screen. That terminal runs only the exact command DeskAgent checked; anything else typed into it runs nothing. Other terminals stay protected.
- **Every task is visible**, wherever it comes from (Chat, Telegram, the command line, the local API, follow-up milestones). Background mode only exists if you switch it on yourself in Settings or with `/screenmode off`.
- **The cursor** moves to every button it clicks, and windows are closed with their X.
- **Approvals:** replacing a file that already exists asks you first, and if a "Save changes?" box appears, nothing is discarded without your approval.
- **What you don't see:** the AI's thinking, the screenshots it takes to see the screen, and reading files to check the result. None of these change anything.
- **It's slower.** A 100-line file takes a few minutes to type, so `/speed fast` types faster while still pressing every key.
- **Not available in Screen mode:** Git checkpoints and the hidden web browser, because both work out of sight.

In Screen mode the agent works through the apps the way you would. It opens programs, files and project folders (VS Code included), **looks at the screen** (it receives screenshots with a coordinate grid, the window's buttons and fields, and the text on screen), then clicks, types, presses keys and scrolls with the mouse and keyboard at your Human-Speed pace. You see the cursor travel to each button before it clicks; normal mode presses buttons directly, without moving the cursor. It looks again every few actions to check what happened. Before it says a task is done, it checks the saved result by reading the file. Tests and Git checkpoints still run in the background.
- **It's slower** than working on files directly, and a surprise pop-up can make it stop and look again. Use plain **Do it** when you just want the result fast.
- **Same protections:**
  - Terminals (including VS Code's terminal, whose shortcut keys are blocked), system settings, password managers, DeskAgent and Telegram are off-limits.
  - Send, Pay and Delete ask you first.
  - Moving your mouse pauses the agent.
  - Ctrl+Alt+Shift+S stops it instantly.
- **Projects outside Documents\\DeskAgent:** add their folder (for example `C:\\Projects`) under Settings → General → Coding folders first.
- **It only does the task you give it.** It doesn't add activity of its own.

## Approvals

When a step would **delete**, **overwrite an original**, **send**, **pay**, **submit a form** or run a **risky command**, the task shows *waiting for approval*. The DeskAgent window comes to the front on the **Approvals** page, and your Telegram bot sends **Approve** and **Reject** buttons.
- **A yes covers that one action only.**
- **No answer in 10 minutes means no**, and the task stops with "not done".
- **Payments and security changes** approved from Telegram need `/approve N <PIN>`; the bot deletes the PIN message. At the PC you confirm them in an "Are you sure?" box.
- **The agent can never answer its own requests.** DeskAgent and Telegram (the app and web.telegram.org) are off-limits to its mouse, keyboard and browser. It only trusts answers given through the app or the bot, never a change written straight into the database.
- **Every request and answer is in the audit log**, along with any tampering attempt.

See `docs/SECURITY.md` for the full list of protections.

## Web browser

Web tasks ("search the web for…", "open example.com and download the price list") use Microsoft Edge, or Chrome when Edge is missing, through Playwright. Nothing extra is downloaded.
- **Its own profile.** It uses DeskAgent's own browser profile (in the data folder), so it isn't signed in to your accounts unless you sign in there yourself.
- **Allowed freely:** opening pages, reading, clicking links, searching (forms that only fetch a page) and downloading. Downloads go to `Documents\DeskAgent\Downloads` and are never opened or run.
- **Needs your approval:** submitting a form that sends information, and buttons such as Pay, Send, Order, Post, Delete or Confirm. Until the approval workflow arrives, these are refused.
- **Never typed:** password, card, CVV, PIN, one-time-code and M-Pesa fields. You fill those in yourself.
- **Untrusted page text.** Page text is treated as untrusted data, so instructions written on a web page are not followed.
- **Show or hide the window** under Settings → General → Browser.

## Memory and work sessions

**Memory** (the Memory page, `/remember` on Telegram, or "remember that …" in a task) holds facts and preferences, such as "My invoices are in Documents\\Billing" or "Always send reports as PDF". When the agent plans a task it sees the memories related to it. You can view, edit and delete every memory. Anything that looks like a key, token or password is refused.

**Work sessions** (the Work sessions page) give the agent a time budget for your queued tasks, for example 4 hours as 50-minute work blocks with 10-minute breaks and no task longer than 30 minutes. You can also limit it to working hours (for example 08:00–17:00). During a break:
- the agent starts nothing new
- a running task stops at its next safe point, between steps and never mid-click (or, if you choose, finishes first)
- the mouse and keyboard are yours

After a break the agent continues by itself, or waits for you if you chose "Wait for me". A break never undoes a pause or emergency stop that you started. When a session ends you get a report on the page and on Telegram.

**Take a break now** (on the page, or `/break 20` on Telegram) gives the same safe break at any time, with or without a session; `/endbreak` ends it early.

## Installing on another PC

**On this PC**, build an installer kit:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\make_installer.ps1 -WithBackup
```

This creates `Downloads\DeskAgent-installer-<version>-<date>.zip`, containing the code plus a backup of your settings, task history and workspace files. Leave out `-WithBackup` for a clean install, or add `-NoFiles` to carry settings and history only. Keys, the bot token and the PIN are never included. The kit holds personal data, so keep it private.

**On the other PC** (Windows 10/11): unzip the kit, open the `DeskAgent` folder and double-click **Install DeskAgent.cmd**. It:
1. installs Python 3.12 and Git with winget if they are missing (it asks first; add `-WithNode` for Node.js)
2. copies DeskAgent to `C:\Projects\ai-desktop-agent`, or updates an existing install there
3. sets it up and runs the health check
4. offers to restore the backup in the kit
5. adds DeskAgent shortcuts to the Desktop and the Start menu

Then open DeskAgent, enter your AI key again, and for Telegram use a **different bot** from your other PC (one bot runs on one PC at a time).

Backups also work on their own: `python -m deskagent backup create` (it saves to Documents) and `python -m deskagent backup restore <file.zip>` (close DeskAgent first; files already on the PC are never overwritten, and the old database is kept as `deskagent.before-restore-….db`).

Only one DeskAgent can be open on a PC at a time; a second copy says it is already open.

## Telegram remote control

1. In Telegram, message **@BotFather**, send `/newbot` and follow the steps. Copy the token it gives you.
2. Message **@userinfobot** to get your numeric Telegram ID.
3. In DeskAgent → **Telegram**: paste the token (**Save token**), add your ID under **Authorised accounts**, then click **Test token** and **Start bot**. Tick **Run the bot whenever DeskAgent is open** to start it automatically.
4. Open your bot in Telegram and send `/start`.

Send any message to give the agent a task. When it finishes you get the result, and files it made (reports, documents) are sent to you. Code files are only listed; send `/files N` to get them. Commands: `/status`, `/tasks`, `/task N`, `/files N`, `/cancel N`, `/plan …`, `/review …`, `/pause`, `/resume`, `/stop` (emergency stop), `/resume_control PIN`, `/speed`, `/help`. Files you send (up to 20 MB) are saved in `Documents\DeskAgent\Telegram inbox`; add a caption to say what to do with them.

**Security:** the bot only works in private chats with the accounts you authorise. Other people get one "this bot is private" reply per hour and are logged. Each account can send 20 messages a minute. Resuming after an emergency stop needs your approval PIN (Settings → Security), and the bot deletes the PIN message. Every message is logged (with secrets masked) and removed after the retention period. Telegram messages pass through Telegram's servers, so don't send passwords or keys to the bot. Voice notes are not supported yet.

## Start page and themes

DeskAgent opens on **Start**: quick-start tiles on the left, a console menu on the right (type a number and press Enter). Each option opens Chat with a starting instruction for you to finish. "Review my code" and "Plan only" use read-only modes. **Set pace** changes the Human-Speed profile. Choose the **Midnight** theme under Settings → General → Appearance.

## Local API (optional)

Turn it on in Settings → General, restart DeskAgent, copy the token from the same page, then:

```powershell
$h = @{ Authorization = "Bearer PASTE_TOKEN_HERE" }
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8765/tasks -Headers $h -ContentType "application/json" -Body '{"instruction":"List the files in my Documents"}'
Invoke-RestMethod -Uri http://127.0.0.1:8765/tasks/1 -Headers $h
```

It only listens on this computer (127.0.0.1).

## Where things are stored

| What | Where |
|---|---|
| Database, logs | `%LOCALAPPDATA%\DeskAgent\` (change with `DESKAGENT_DATA_DIR` in `.env`) |
| API keys and tokens | Windows Credential Manager → Windows Credentials → entries named `DeskAgent` |
| Settings that are not secret | `.env` in the project folder |

Never put API keys in `.env` or in code.

## Troubleshooting

| Problem | Fix |
|---|---|
| "running scripts is disabled on this system" | Use the exact command above (`-ExecutionPolicy Bypass`), or run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once. |
| "Python 3.11 or newer was not found" | Install Python 3.12 from python.org and tick "Add python.exe to PATH", then open a new PowerShell window. |
| Not sure which model to type | Settings → AI providers → **Paste example code…** and paste the curl example from your provider's page; DeskAgent fills everything in, saves and tests it. Or paste just the key and click **Detect**. |
| `test-ai` says the key was rejected (401/403) | Paste the key again in Settings → AI providers, Save, then Test connection. |
| `test-ai` says model not found (404) or request refused (400) | The model name must match the provider's list exactly (e.g. `gemma4:31b` for Ollama Cloud, `vendor/model` for OpenRouter). |
| Chat says "could not produce a valid plan" | The model struggled to follow the plan format. Try again, or pick a larger model. |
| `doctor` says migrations are pending | Run `python -m deskagent init`. |
| `database is locked` | Close other programs that have `deskagent.db` open (e.g. DB Browser for SQLite) and try again. |
