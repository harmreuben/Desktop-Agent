# DeskAgent 20.1.0: one update with everything since 20.0

This one release holds 20.0.1, 20.0.2, 20.0.3 and 20.0.4 as well as the new work below. Install it over any 20.0.x.
After this, updates should come through GitHub by themselves (see "Publishing an update in one command").

## Fixed from the 15 December diagnostics

| What happened | Cause | Fix |
|---|---|---|
| Tasks #86 (Shule) and #88 (Maji) died after 1–2¼ hours with `int() argument must be … not 'NoneType'` | A window closed while DeskAgent was reading it during `code.run_tests`, and the error was not caught | Reading a window that has gone now counts as "no window", and any unexpected error in one step becomes a problem on the fix-later list. The job carries on. |
| "Saved text differs from what was asked" again and again in #84, #87 and #89 | VS Code showed only `db.py` in its title, so DeskAgent typed into another project's `db.py` | VS Code now shows the full path in its title, DeskAgent checks the full path before typing, and it refuses to type when the wrong file is in front |
| Ended hours early with problems "solved another way" (#87) | The AI said "done" too soon | Early-stop guard: it is sent back to the numbered stages up to 8 times, and "solved another way" needs a later step that proves it |
| No updates ever arrived | GitHub's build stopped at a browser check that cannot pass on GitHub's machines | The release build skips that check on GitHub (`-OnBuildServer`) |
| Excel start screen, VS Code old untitled tabs, terminal check (self-test #83) | See 20.0.1 | Fixed in 20.0.1 |

## New

- **Saved projects and a line-up.** `/save NAME` saves the last job you sent (or `/save NAME 86` for task #86).
  `/saved` lists them. `/lineup add NAME …` queues up to 30, and `/lineup start` runs them one after another.
  `/lineup` shows where it is. A cancelled job stops the line-up; a job with problems does not.
- **Scheduling.** `/schedule daily 21:00 lineup` starts the line-up every night. `/schedule … project NAME` runs one
  saved project. Schedules stay off until you switch them on.
- **Diagnostics come to you.** When a job fails or ends with problems, the diagnostics zip arrives in the same
  Telegram chat by itself. Forward it for fixes. `/autodiag off` stops this. A job you cancel sends nothing.
- **Pictures as evidence.** When a saved file does not match, a picture of the screen is kept and added to the
  diagnostics zip (at most 6 pictures).
- **`/check`.** A 30-minute project that uses everything long jobs use: files, tests, Excel, README rewrites and a
  checkpoint. Run it after each update instead of a 10-hour job.
- **`/paste on`** (off by default). Code files in VS Code are pasted instead of typed. Long code jobs finish much
  faster; you can still watch every file open and save. Notes, Notepad and everything else are still typed at human
  speed. `/paste off` goes back.
- **Premium look** (20.0.2): new theme, Start screen with a command bar, and a new Dashboard.
- **Control panel** shows saved projects and the line-up.

## Publishing an update in one command

Instead of the five git commands, after this release you can run:

```
powershell -ExecutionPolicy Bypass -File C:\Projects\ai-desktop-agent\scripts\apply_update.ps1 "$env:USERPROFILE\Downloads\ai-desktop-agent-vX.zip"
```

It copies the zip's files into `C:\Projects\ai-desktop-agent`, commits "DeskAgent X", pushes, tags vX and prints the
GitHub Actions link. It never uploads `.env`, and it refuses to publish a version that already exists. Both PCs then
install the release by themselves, or at once with `/update now`.

## Safety

Unchanged: approvals for deleting, overwriting, destructive commands, messages, payments and security settings;
Recycle Bin only; no typing into terminals other than DeskAgent's own; nothing runs in the background unless you
switch it on. Paste mode is opt-in and only for code files in VS Code.
