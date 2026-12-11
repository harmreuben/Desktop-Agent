# Phase 9 report: memory and work sessions (Safe Break Mode)

## Memory (`deskagent/memory/store.py`, `tools/memory.py`, Memory page)
- **Records** use the `memory_records` table, with four scopes: general, preference, project and task. Each has an importance from 1 to 5, and "last used" is tracked.
- **Getting memories into planning.** Before planning, the engine picks up to 8 memories that share words with the instruction. Preferences always come along, and project memories get a boost for their project. They go into the planner request marked "may be out of date; the instruction wins".
- **Tools.** `memory.remember` is a write tool, and the planner is told to use it only for what the user says, never for file, web or screen content. `memory.recall` is read-only.
- **Safety.** Text the redactor would mask (keys, tokens, passwords) is refused. Duplicates are merged. Memory is capped at 2,000 records.
- **Telegram:** `/remember`, `/memories`, `/forget N`.

## Work sessions (`deskagent/sessions/manager.py`, Work sessions page)
- **A session** has a total time, a work-block length, a break length, a task time limit, a break mode, a resume mode and optional daily working hours. Its blocks are stored in `break_schedules`.
- **Timer.** A timer checks the session every 10 seconds.
  - At a break it pauses the engine with "Safe break until HH:MM": the running task waits at its next step boundary, and no new tasks start.
  - With "finish_task" mode it only stops new tasks.
  - At the end of a break it resumes automatically, or, in "manual" mode, says it is waiting for you.
- **A break never resumes a pause it didn't make.** Your own pause and an emergency stop are left alone.
- **Task time limit.** A task running longer than the limit is cancelled and the reason is logged.
- **Session membership.** Tasks created during a session belong to it, and the report counts them by status.
- **Take a break now** works with or without a session (1 to 240 minutes).
- **Telegram:** `/session`, `/break [min]`, `/endbreak`. Break start and end and the session report are sent to the authorised accounts.

## Engine change
A paused engine, or one on a break, no longer picks up new tasks. Before this change, paused meant only that steps waited, and a new task could still start planning.

## Tests
530 passed and 8 skipped. The new tests:
- **memory:** search, update, delete, refusing secrets, injection into the planner, and the agent remembering
- **sessions** (with a fake clock): block layout, plan validation, scheduled breaks and resume, your pause respected, manual resume, finish_task mode, break now, the task time limit, one session at a time, the report, working hours, and the real engine holding tasks while paused
- the Telegram commands
- both pages
