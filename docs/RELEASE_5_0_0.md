# DeskAgent 5.0.0

One release with everything planned from 3.0 to 5.0. It contains all of 3.0 (see docs/RELEASE_3_0_0.md): a failed
step no longer stops the job, updates install themselves from GitHub, DeskAgent reaches the whole PC, and the
second PC's terminal, `python -m` and VS Code problems are fixed.

## 3.1 The live job on the Dashboard

- A **Current job** card: the task, a progress bar and "minutes used / left" for a job with a time set, its latest
  steps with ✓ / ✗, and its fix-later list.
- Old labels that still talked about "Phase 8" and "Phase 9" are gone.

## 3.2 More Excel on screen

`desktop.excel_action` now also does, with Excel's own keys and ribbon key tips (English Excel): freeze the top
row, filter, sort A→Z and Z→A, currency / percent / date formats, format as a table, borders, wrap text, center,
AutoSum, a new sheet and renaming a sheet.

## 4.0 Never lose work

- **Resume where it stopped.** While a task works, its place (time used, every step, the fix-later list) is kept
  in a small file that is replaced after each step. If DeskAgent stops in the middle (a crash, a shutdown, a power
  cut, or you closing it), the task is offered again at the next start (`/continue N` in Telegram, or the
  question in the app). The new task gets only the time that was **left**, the whole work log and the same
  fix-later list. Closing DeskAgent during a task now counts as an interruption, not a cancellation.
- **The screen guard.** When the screen is locked or Windows asks for an administrator's yes, nothing can be
  clicked, so the job waits (its time keeps running), Telegram says `🔒 Task #N is waiting…`, and it carries on by
  itself when the screen is back (`🔓`). These waits are not failures.
- **Safer updates.**
  - Each PC can wait a number of hours after a release comes out (Settings → Updates from GitHub, or
    `/update delay 24` in Telegram). With 0 on the main PC and 24 on the second, a bad release reaches one PC
    first.
  - After every update DeskAgent tests itself: the database, the AI's tools and instructions, and desktop control.
    If that fails, it goes back to the version before (a copy is kept for PCs that run from their folder; the
    previous installer is fetched from GitHub otherwise), tells you, and never installs that version again on
    this PC.
- A timed job keeps updates waiting until it is finished (updates never start in the middle of your work).

## 4.1 Both PCs in one Telegram chat, and scheduled jobs

- **One group for both PCs.** Each PC has a short name (`/pcname pc1` on the main PC, `/pcname pc2` on the other,
  in each bot's private chat). Put both bots in one Telegram group and send `/usehere` there. Then:
  - `/pc2 build the ledger…` starts a task on pc2 only; `/pc1 …` on pc1;
  - a **reply** to a PC's message goes to that PC;
  - `/all /status` asks both; `/pcs` lists both and what they are doing;
  - replies start with `[pc1]` or `[pc2]`.
  Only authorised accounts can give tasks; strangers in the group get nothing. Everyone in the group sees the
  replies, screenshots and files. Approvals still come to your private chat with each bot.
  Each bot must be allowed to read group messages: in @BotFather send `/setprivacy`, choose the bot, **Disable**
  (do it for both bots, then add them to the group).
- **Scheduled jobs (off until you switch them on).** Your rule is that nothing starts unless you start it, so
  `/schedule add …` stores a job and nothing runs until `/schedule on`. Examples:
  `/schedule add daily 07:30 List new files in Downloads`, `/schedule add every monday 08:00 Build the weekly
  report`, `/schedule add weekdays 17:45 …`, `/schedule add once 2026-12-20 09:00 …`. `/schedule` lists them,
  `/schedule remove 2` deletes one, `/schedule off` stops them. They run only while DeskAgent is open; a time
  missed while the PC was off is not made up.
- No crash watchdog: you did not choose one, so nothing extra runs in the background.

## 4.2 Learning from earlier jobs

When a failed step is fixed by doing something specific, DeskAgent keeps that as a **lesson** (the last 60). The
next jobs on this PC are told those lessons for the tools they use, so the same problem is solved faster.

## 5.0 Voice notes and email

- **Voice notes**: send a voice note to the bot; DeskAgent writes out what you said (with Google Gemini, the AI
  service that understands sound; it must be your default or backup service), shows you `🎙 I heard: “…”` and
  starts the task. The sound is deleted from the PC straight after.
- **Email from Gmail** (`desktop.send_email`): DeskAgent first asks you, showing who it goes to, the subject and the
  start of the text. Only after your yes does it open Gmail's compose page in your browser (on screen) and send it.
  You must be signed in to Gmail in that browser. Plain text only, no attachments yet.

## Not built (and why)

- A crash watchdog (you did not choose it; it would run in the background).
- Outlook email (Gmail was chosen as the default; tell me if you use Outlook).
- Attachments in email, and installing an update in the middle of a long job.
- Nothing here has run on your PCs yet. The parts most likely to need a fix after the first real runs: the
  self-update and rollback, the group chat (Telegram privacy setting), the screen-lock check, the taskbar, deleting
  on screen, Gmail's compose page, and the Excel key tips (they assume English Excel).
