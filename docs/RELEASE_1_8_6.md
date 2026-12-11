# DeskAgent 1.8.6 — fixes from the diagnostics of tasks #60–#64

Everything here comes from DeskAgent's own task log (tasks.json, log-tail.txt), not from guesses.

1. **A long prompt is one task, not several** (tasks #63 and #64 were created 0.3 seconds apart). Telegram cuts a message
   longer than 4,096 characters into parts. DeskAgent made a task out of each part, so #64 started in the middle of
   your 9-hour prompt without its rules, and #63 had no Phase 2. A message near Telegram's limit is now held for 3 seconds,
   and whatever follows is joined to it. The reply says "Your message came in 2 parts; they are joined as one task."
2. **The Save As box is found, and is waited for** (task #63: "The Save As box did not open in Excel"). After Ctrl+N,
   Excel shows a start screen titled just "Excel" that ignores F12. DeskAgent now waits for the real workbook window,
   waits 6 seconds for the box, then presses F12 once more and waits 10 seconds. A box that is already open is not
   opened again.
3. **The agent can see the box an app opened** (Save As, "Save changes?"). Windows does not list such a box as a window of
   its own, so `desktop.list_windows` never showed it and every later step said the Excel window "could not be brought
   to the front". The box in front is now listed, and a box an app opened counts as that app being in front, so typing
   and keys go into it and stay inside the app.
4. **Closing the apps it opened** (your request). When a task ends, finished or failed, DeskAgent closes, on screen with
   the cursor on each X, the windows the task itself opened: Excel (including Book2, Book3 made with Ctrl+N), VS Code,
   Notepad, File Explorer windows. Windows that were open before the task are never touched. An app that asks "Save
   changes?" is answered with Cancel: the window stays open, nothing is saved over or discarded, and the report says what
   was left. Turn it off with the setting `agent.close_opened_apps` = false. Not done after /stop, /cancel or while paused.
5. **Tests run on a PC without pytest** (task #64: "No module named pytest" ended a 76-minute job). `code.run_tests` now
   falls back to unittest (always installed) and says so. The planner is told to write tests with unittest.
6. **A long job is not killed by old failures** (task #64). Failures the agent has worked around used to be counted for
   the whole task; now two good steps earn one failure back, so only failures in a row stop a task.
7. **Excel checks no longer say "0 charts"** (tasks #61 and #62). openpyxl discards charts when it opens a workbook;
   charts are now counted in the saved file itself.
8. **VS Code gets the keyboard back once** if it just lost it (task #64: "make_csv.py - VS Code is not in front, so
   ctrl+1 was not pressed", right after a command ran in DeskAgent's terminal). One click on its title bar, then the key;
   if Windows still refuses, nothing is pressed.
9. **Typing-time guard** (from task #60: 30 minutes on a 15-minute job). A file that cannot be typed before the time you
   asked for is refused, with how much would fit, and the AI is told how slow typing is ("1,000 characters take about
   N minutes"). The VS Code settings step is skipped when there is no time for it.

## Still true after reading the diagnostics

- Your speed profile is still **slow** (about 85 characters a minute): 76 minutes of task #64 typed three files. Use Fast
  for long jobs (Settings → Speed).
- No backup AI service is set. Gemini failed 29 of 115 requests on 8 December (busy), which the wait-and-retry hid.
- Task #64's `products.csv` lost its first line when typed (cause not shown in the log). The check caught it, and the
  agent worked around it with a script. Not changed: one case is not enough to fix safely.
