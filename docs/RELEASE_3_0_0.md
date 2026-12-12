# DeskAgent 3.0.0

Three big changes, each built from what the diagnostics of tasks #1–#13 on the second PC (11–12 December 2026)
actually showed.

## 1. A failed step no longer stops the job

- A step that fails goes on a numbered **fix-later list**. The task carries on with the rest of the job straight
  away; the AI is told to try another way now only if the next work depends on it.
- The same failure repeated (same action, same thing, same error) is counted on one problem, and after the second
  time the AI is told not to try it again until the end.
- When the rest is done (or, for a job with a time set, when the last 15 % of the time comes, 5 to 60 minutes), the
  **fix-up phase** starts: the AI gets each open problem back and must solve it with a different approach and check
  the result.
- The report says what was **fixed along the way** and what is **not solved**. Telegram shows
  `🟡 Task #N finished, 2 problem(s) not solved` instead of failing the whole job. A task where nothing at all
  worked is still reported as failed.
- If 8 steps in a row fail, DeskAgent waits a minute (a pop-up may close, the screen may unlock) and tells you on
  Telegram, then carries on. Only after 24 failures in a row with nothing working in between does it stop, with the
  full report, instead of repeating itself for hours.
- A reply from the AI that is not valid JSON is mended (a stray comma, typographic quotes) or asked for again; it
  no longer ends a task (task #10 lost 60 good steps that way).
- Approvals: **your "no" still stops the task**, as before. An approval nobody answers (you are away during a
  long run) now skips only that one action, and the task carries on without it.
- A job with a time set ("Work for 10 hours") is never cut into parts that each need your yes: the next part just
  continues in the same task. A job without a time that does go on in parts now carries your **whole** request into
  each part (1.8.6 kept only its first 600 characters, so the rules at the end of a long prompt were lost).
- Long jobs: up to 1.5 planning rounds and 8 steps per minute asked for (a 10-hour job: 900 rounds, 4,800 steps),
  a one-line log of every step so the AI never loses track, and a short final summary instead of sending the AI
  every step of a 10-hour job.
- "Work for 6 hours 20 minutes" is now read as 380 minutes (1.8.6 read 6 hours).
- The AI is told the real number of rounds a long job has (before, it was told "last round" at round 240 and
  stopped), and when the AI service is busy a timed job waits up to a tenth of its time (at most an hour) instead
  of 10 minutes before giving up.

## 2. What went wrong on the second PC, fixed at the cause

- **"The terminal window did not open"** (every command in tasks #7–#10): DeskAgent from source runs under
  `pythonw.exe`, which has no console, and the terminal was started with that same program, so no window could
  ever appear. The terminal is now started with `python.exe` from the same folder.
- **`python -m shamba` was refused** (task #10): a project's own package can now be run with `python -m`, like
  `python app.py`. Other modules stay on the allowed list.
- **Typed files changed after saving** (README.md got blank lines, store.py lost indentation, task #7): settings for
  one language (from the Python extension or Prettier) beat DeskAgent's general settings. The project settings now
  turn formatting and auto-indent off for Python, Markdown, JSON, JavaScript, TypeScript, HTML and CSS too.
- **"Could not bring VS Code to the front"** over and over (task #9): bringing a window forward now tries three
  ways, including joining the input of the window in front and minimising then restoring, which Windows always
  allows.
- **Ctrl+` (VS Code's terminal)** is still never pressed, but the message no longer says approval "arrives in a
  later phase" (which made the AI ask you for approvals 6 times); it says to use `code.run`.

## 3. The whole PC, not a list of apps and folders

- **Any app by name**: `desktop.open_app` opens any installed app (Loggy3, Zoom, Spotify…): an open window of it is
  brought to the front, otherwise its taskbar button is clicked, otherwise it is opened from Start, otherwise from
  its desktop icon. New `desktop.click_taskbar` clicks an app's taskbar button. Terminals, system tools, password
  managers and Telegram are still refused, by name and by program.
- **Any file**: any document, picture, video or page opens in its usual program; only files that would run a
  program (.exe, .bat, .py, .lnk…) are not opened this way.
- **Any folder**: DeskAgent may read and write anywhere on the PC except Windows and program folders (read only),
  `AppData`, `.ssh` and similar key folders, and its own data. Projects can be anywhere (C:\Projects\…), not only in
  the coding folders. Replacing an existing file still asks you first. Setting: `files.reach` = `machine` (default)
  or `home` (the 2.x rules).
- **Deleting**: new `desktop.delete_files` moves files and folders to the **Recycle Bin**, after you approve a
  message that names every item. On screen it selects each item in File Explorer and deletes it there. It never
  deletes permanently (if Windows says an item is too big for the Recycle Bin, it answers No), never deletes your
  home folder, Documents/Desktop/Downloads themselves, the DeskAgent folder itself or DeskAgent's own program.

## 4. Updates install themselves from GitHub

- Every few hours DeskAgent checks the newest release of `harmreuben/Desktop-Agent` (Settings → General → Updates
  from GitHub). When it is newer, it downloads it, checks its **SHA-256** against the release's `SHA256SUMS.txt`,
  waits until **no task is running or waiting**, installs it and restarts. Telegram says
  `✅ DeskAgent updated to 3.0.1 (from 3.0.0)`.
- PCs installed with the installer get `DeskAgent-Setup-<version>.exe` (installed silently, then DeskAgent starts
  again). PCs that run DeskAgent from its folder (the second PC) get `deskagent-source-<version>.zip`: the code is
  replaced, your `.venv`, `.env`, data and keys are kept, packages are installed only if `requirements.txt` changed.
- Telegram: `/update` checks; `/update now` installs (approvers only). Settings: Check now / Install now, turn
  checking or installing off, and a read-only access token if the repository is private (kept in Windows
  Credential Manager).
- Publishing: push a tag (`git tag v3.0.1`, `git push origin v3.0.1`) and GitHub builds the installer and the
  release by itself (`.github/workflows/release.yml`). Without GitHub Actions: `scripts\publish_release.ps1`.
- Trust: whoever can publish a release in that repository can change DeskAgent on every PC. Protect the GitHub
  account with two-factor sign-in.

## Still open

- Task #6's file that saved empty from character 43 (converter.py): the cause is not in the log.
- Both PCs still use the **Slow** typing profile and **no backup AI service**; Gemini hit its limit 19 times on
  12 December.
