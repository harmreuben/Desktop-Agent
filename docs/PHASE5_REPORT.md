# Phase 5 Report — Human-Speed Engine

## Objective

Make the three Human-Speed sliders drive how the agent actually moves and types: predictable, usable and natural-feeling, not built to evade bot detection. The agent should wait for apps to be ready, respect per-app settings, and step aside when you take over.

## What the sliders do now (`deskagent/humanspeed/params.py`)

| Slider | Controls | Human-like (46 / 50 / 60) |
|---|---|---|
| Mouse smoothness | How long a move takes (longer moves take longer, but not proportionally); how gently it speeds up and slows down (smoothstep → smootherstep); how much the path curves | ≈ 0.33 s for an 800 px move, gentle arc |
| Typing variation | How much the gap between keys varies, plus an occasional short beat after words and punctuation | ±35 % around the base pace |
| Pause intensity | Base typing pace, pause before a click, settling time after each action, patience waiting for apps to load | ≈ 65 ms per key, 0.56 s settle, ≈ 6 s load wait |

Slow, Normal, Human-like, Fast and Custom map through the same formulas; the Human-Speed page shows the resulting timings live as you move the sliders. Changes apply to the **next action**, with no restart.

## What was built

| Area | Files | What it does |
|---|---|---|
| Motion | `humanspeed/motion.py` | Curved, eased mouse paths at 60 steps a second that land exactly on target; key-by-key typing with varied rhythm; pasting for long or non-ASCII text (or per app). Every step checks for pause, cancel and emergency stop, so the agent stops mid-move, not after it. |
| Readiness | `humanspeed/motion.py` | After launching an app, waits until it isn't "(Not Responding)" and its window stops redrawing. After each action, settles, then waits briefly for the screen to stop changing. |
| Per-app settings | `humanspeed/params.py` | Overrides from the Human-Speed page now apply: a different profile, typing mode (paste always / type always / automatic) and extra delay for a given program, e.g. EXCEL.EXE. |
| Takeover detection | `humanspeed/activity.py` | DeskAgent records where it last put the mouse and when it last sent input. If the cursor isn't where it left it, or Windows reports input it didn't send, that was you: the agent **pauses** (if enabled). It detects this mid-movement too, and afterwards carries on from wherever you left the mouse. |
| Pause / resume | `orchestration/engine.py`, sidebar | Pausing parks tasks at their next safe point, between steps or between mouse steps or keys; nothing is cancelled. There's a **Pause agent / Resume agent** button in the sidebar with the reason ("Paused: you used the mouse"). An emergency stop while paused cancels and unpauses. In the terminal (`ask`), press Enter to resume. |
| Fail-safe corner | `computer/windows.py`, engine | Pushing the mouse into the top-left corner now triggers DeskAgent's full emergency stop, not just a pyautogui error. |
| Human-Speed page | `app/pages/speed.py` | Live "what this means" line, **Try it** (moves the mouse round a small square with the values shown, even before saving) and the auto-pause switch (on by default). |

## Tests

357 tests: 350 pass here, plus 1 Windows-only and 6 real desktop tests. New: timings ordered Slow > Human > Fast; distance scaling; typing rhythm controlled by the variation slider; paste rules; per-app overrides; paths landing exactly, moving forward, easing in and out, curving more when smoother; cancel stopping mid-movement; you grabbing the mouse mid-move → pause → resume → finishing from the new spot; the monitor ignoring the agent's own input and tiny drift; pause holding a task between steps; auto-pause switch on/off; emergency stop while paused; fail-safe corner → emergency stop; the Speed page controls; sidebar pause/resume.

The real desktop tests now also check **human-paced mouse movement** (takes a natural time, lands exactly) and **key-by-key typing in Notepad** with real key codes. They need your PC: `.\scripts\run_tests.ps1 -Desktop`.

## Limits

- Takeover detection compares mouse positions and Windows' "last input" time. It can't tell *which* key you pressed, only that one was pressed while the agent was waiting, which is enough to pause.
- Text over 24 characters is pasted in "automatic" mode, because pasting is reliable in every app. Set an app to "Type each key" if you want every character typed there.
