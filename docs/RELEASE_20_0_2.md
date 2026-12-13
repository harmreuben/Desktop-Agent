# DeskAgent 20.0.2: a more premium look

The whole app has a new look. Nothing about what DeskAgent does, or its safety rules, has changed. This release also contains the 20.0.1 fixes from self-test #83 (Excel's start screen, old unsaved VS Code files, the terminal check).

## What's new

- **Theme.** The dark theme uses graphite surfaces, thin borders and one indigo-to-violet accent. Text uses Windows 11's own Segoe UI Variable (Segoe UI on Windows 10). Corners are rounder, spacing is calmer, tables have no grid lines, and scroll bars are thin. The light and midnight themes match.
- **Sidebar.**
  - The DeskAgent mark and the version sit at the top.
  - Pages are grouped (Workspace, Work, Setup), each with a line icon.
  - A live status sits above the controls: Ready, Working on task #N, Paused or Stopped.
- **Start.** The console menu is replaced by:
  - a greeting;
  - a command bar: type the job in your own words and press Enter (it opens in Chat ready to send), or type 1–9 to pick a starting point;
  - nine starting-point cards, each with an icon and a line explaining it;
  - a "This session" panel (pace, AI, connection check);
  - three short safety reminders.
- **Dashboard.**
  - Four numbers on top: completed today, in the queue, waiting for your yes, did not finish in the last 7 days.
  - The current job as the main card: progress bar, latest steps in colour, the fix-later list. When nothing is running, it shows **New task** and **Run the self-test** instead of an empty box.
  - AI, Human-Speed, Telegram and Computer in four compact cards.
  - Recent tasks with coloured status and local times.
- Every page was checked at 1366×768, so nothing is cut off on a laptop screen.

## 20.0.1 fixes included

See `RELEASE_20_0_1.md`.
