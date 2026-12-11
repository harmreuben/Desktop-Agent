# DeskAgent 1.6.0: Milestones 3–4 (desktop control and task control)

The user's rule: everything is visible and on screen, and nothing continues in the background.

## Changed
| Area | Change | Files |
|---|---|---|
| Next parts of big jobs | Each next part needs the user's yes. Default limit lowered from 10 to 3. Declining finishes the task cleanly (before this fix it could get stuck in "waiting for approval"). | orchestration/engine.py |
| Per-task limits | Time limit (default 120 min) and step limit (default 300); at either one the task stops and reports it. Editable in Settings → Limits. | engine.py, core/errors.py (TaskLimitReached), app/pages/settings.py |
| Held keys/buttons | `release_all()` lets go of every mouse button and Shift/Ctrl/Alt/Win: on Emergency Stop, when a task pauses, and when every task ends. | computer/windows.py, backend.py, engine.py |
| Pause recorded on the task | The task's own thread records PAUSED when it actually stops, and RUNNING when it goes on, so the status is never out of step with what it is doing. | core/cancellation.py (PauseGate.on_park), engine.py |
| Several monitors | `desktop.look` captures the monitor that the active window is on and lists every monitor. | tools/screen.py |
| Wrong-window clicks | In Screen mode `click_at` must name its app; the click is refused if the spot is outside that app's window or covered by another app. | tools/desktop.py |
| Cursor accuracy (work by another session, kept and finished) | The cursor's real position is read after each move, small misses are corrected, larger ones are reported (CursorMissed); clicks check which app is under the cursor; `scripts/cursor_accuracy.py` measures the error on a real PC. | humanspeed/motion.py, tools/desktop.py |

## Tests
644 automated tests pass. New tests cover: pause shown on the task, step and time limits, release on stop and on task end, declining a next part, look on the right monitor, screen clicks having to name their app.

## Must be run on the user's Windows PC (not possible here)
- `scripts\run_tests.ps1 -Desktop`: real mouse and keyboard.
- `python scripts\cursor_accuracy.py`: measured cursor error on every monitor at the real display scaling.
- Multi-monitor and 125%/150% scaling checks with real apps.

## Remaining risks
- Nothing yet notices a change of resolution or scaling while a task is running; each look reads the monitors again.
- Clicks found by control name report whether the cursor landed, but not yet whether the screen changed.
- The extra states PAUSING / RESUMING / CANCELLING are not separate database states; PAUSED and RUNNING are recorded at the moment they actually happen.

## 1.6.1: opening things like a person

Opening apps and files in Screen mode no longer goes through Windows directly (where a window just appears):
- **Apps:** the Windows key, the name typed into Start, Enter. File Explorer opens with Windows+E.
- **Folders:** File Explorer, Ctrl+L, the path typed into the address bar, Enter.
- **Files:** go to the file's folder in File Explorer, then double-click it with the cursor. If the file isn't visible in the list, its full path is typed into the address bar instead.
- **A file in a chosen app:** open the app from Start, then its Open box (Ctrl+O; Ctrl+F12 in Office; Ctrl+K Ctrl+O and "Select Folder" for a folder in VS Code), type the path, Enter.
- **Web pages:** the browser that's already open (new tab with Ctrl+T) or Edge from Start; Ctrl+L, the address typed, Enter.
- Notepad for typed files and File Explorer for new folders are opened the same way.

New module: tools/visible_open.py. The test fake `HumanWindows` simulates Start, Explorer, the Open boxes and double-clicks. 647 tests pass.

## 1.6.2: a pace you can watch, and a backup AI service

- **Pacing.** At the default "Human-like" values (46/50/60), a move across the screen took about 0.3 s and typing ran at about 15 keys a second, so the cursor seemed to jump. Now:
  - a long move takes about 0.75 s
  - the cursor rests about 0.3 s on its target before clicking
  - typing runs at about 7 keys a second

  The user's profile values are unchanged; only the formulas behind them changed. Slow, Normal, Human and Fast keep their order.
- **Backup provider.** Settings → AI providers → "Use as backup provider" sets a second service (e.g. Groq or OpenRouter) with its own key. It answers only when the default service is busy (rate limit), down or has retired its model. /status shows it. This is one key per service, not several keys for one service to get round its limits.

## 1.6.3: typing at 1 to 3 keys a second

- The user asked for 1 to 3 keys a second. Every key's delay is now kept between 0.34 s and 1.0 s, for every profile.
- Averages: Slow about 1.6, Normal about 2.4, Human-like about 1.9, Fast about 2.9 keys a second.
- At this pace a 1,000-character file takes about 8 to 9 minutes to type. The task time limit (Settings → Limits, default 120 minutes) still applies.
- Tests run the same steps without the waiting; a test marked `real_pace` keeps the real timing.
