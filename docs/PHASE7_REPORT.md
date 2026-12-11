# Phase 7 report: coding engine

## What was built

**Planning in rounds.** The planner can now look at results before it decides the next step (`continue_after`). The engine runs a round, passes the results back as untrusted data and plans again, up to 8 rounds per task. This is what lets the agent debug: run the tests, read the failure, fix the code, run the tests again.

**Task modes** (migration `0003_task_mode`). The modes are `auto` (do the work), `plan` (look around and propose a numbered plan) and `review` (inspect and report findings). Plan and review modes receive only read-only tools, so nothing can change even if the AI tries. You can pick the mode in Chat (the mode box above Send), with the CLI (`ask --mode review`) and through the local API (`"mode"` field).

**Coding engine** (`deskagent/coding/`):

| Module | Job |
|---|---|
| `roots.py` | Coding folders. The default is `Documents\DeskAgent\projects`, and you can add your own in Settings. Drive roots, your home folder, system/AppData folders and DeskAgent's data folder are refused. Secret files (`.env`, keys, `credentials.json`…) are never read or written. Files inside `.git`, `.venv` and `node_modules` are never edited. |
| `runner.py` | Safe commands. A command is a list of words, never run through a shell. Allowed: python, pip (project `.venv` only, normal index), pytest, node, npm (no global/publish), npx (allowlisted packages), and git (status, log, diff, add, commit, init, show, branch, `checkout -b`, `switch -c`, `stash list`). Refused: `python -c`, `node -e`, paths outside the project, and arguments with cmd.exe metacharacters for `.cmd` programs. Every command has a time limit (120 s default, 900 s max), and the whole process tree is killed on timeout or cancel. Output is shortened and redacted, and DESKAGENT_* variables are removed from the environment. |
| `project.py` | Inspect, list, read with line numbers, search, write, and edit (exact unique match, CRLF-aware). Every change is backed up first, and writes are atomic. |
| `templates.py` | Starter projects (`python`, `fastapi`, `static`, `node`, `empty`). Each comes with a passing test and a `.gitignore`. |
| `git.py` | Checkpoints: `git add -A` that always excludes secret files and tool folders, then a commit "DeskAgent: …" with no AI attribution. If you have no Git identity set, the commit is signed `DeskAgent <deskagent@localhost>`. The commit hash is stored in the task checkpoint. |
| `testing.py` | Runs pytest (the project's `.venv` if it has one) or `npm test`, and counts passed/failed/errors. |
| `servers.py` | Dev servers that keep running (`python -m http.server`, `npm run dev`…), at most 5, each with its own log. Checks only ever contact localhost. All servers stop when DeskAgent closes. |

**18 tools** (`code.*`): list_projects, inspect, list_files, read_file, search, create_project, write_file, edit_file, run, create_venv, run_tests (`require_pass` for final proof), start_server, stop_server, http_check, git_status, git_diff, git_log, checkpoint. Each tool checks its own result: files are re-read, commits are looked up, tests are counted.

**Fixes from the Phase 6 run**
- The planner must cover every part of the instruction. Requests to "list" or "identify" rows become report filters, for example unpaid invoices.
- If any part of the instruction was not done, the summary now starts with "Not done:", and it never adds currency symbols or units that aren't in the data.
- Excel COM shutdown now drops references and runs garbage collection before quitting. pytest runs with `-p no:faulthandler`, so the harmless 0x800706ba notices no longer appear.

**Start page and Midnight theme.** These were requested during the phase.
- The new first page has quick-start tiles, a console-style numbered menu (`> Select an option`), session controls (pace, AI connection check, settings), and the session ID and AI model in the header.
- Every option opens Chat with a starting instruction for you to finish. "Browser task" is shown as disabled until browser tools exist.
- There is a new **Midnight** theme (navy/blue), next to Dark and Light.

**Settings:** a "Coding folders" card where you add and remove folders. **doctor:** Git and Node.js checks.

## Tests

458 passed and 8 skipped (Windows-desktop-only) here. New tests:
- `test_coding_runner.py`: 24 refused commands, timeouts, cancel, redaction, environment
- `test_coding_roots.py`: folder rules, secrets, backups, CRLF edits
- `test_coding.py`: templates start green (Python, FastAPI, Node); checkpoint skips `.env` and `.venv` and has no attribution; dev server starts, answers and stops; localhost-only checks; review mode has no write tools
- `test_rounds_and_modes.py`
- `tests/gui/test_start_and_coding_ui.py`

**Demo 2** (`test_agent_fixes_a_bug_end_to_end`) goes through the real engine:
1. Round 1 creates the project, writes a buggy `add()` and its test, and runs the tests.
2. Round 2 sees "1 failed … assert -1 == 5" and reads the code.
3. Round 3 fixes the bug, proves every test passes (`require_pass`), and makes a checkpoint.

The test asserts that the fix is on disk, the tests are green, the commit exists, the task checkpoint holds that commit hash, and the backup of the buggy file exists.

## Known limits
- Code the agent runs (your project's own scripts and tests) runs with your Windows permissions, just like code you run yourself.
- There is no browser automation yet, and no approval prompts. Anything risky is refused instead of asked about; approvals come in Phase 10.
