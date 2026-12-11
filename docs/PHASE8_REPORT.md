# Phase 8 report: Telegram remote control

## Fixes from the Phase 7 calc run
In the real run, the agent wrote its test to `calc/test_main.py`, outside `tests/`, so pytest never ran it. The summary still reported "1 passed", but that was the template's greet test. Three fixes:
- **Test results list the tests that ran by name** (`-rA`), for example `PASSED tests/test_main.py::test_greet`. The planner is told to claim a test passed only if it appears in that list.
- **A test file written outside pytest's `testpaths` gets a warning**: "WARNING: pytest only looks in tests/ … will NOT run".
- **Replacing an existing file is refused until it has been read in the same task.** After `code.create_project` the planner looks at the starter files first.

There is a regression test that replays the exact calc mistakes.

## Telegram (`deskagent/telegram/`)
| Module | Job |
|---|---|
| `api.py` | Bot API client over httpx: getMe, getUpdates (long polling, 25 s), sendMessage (split at 4,000 characters), sendDocument (≤ 50 MB), getFile + download (≤ 20 MB, streamed, size-checked), deleteMessage. Errors never contain the token, and the token is registered with the redactor. 401 means a bad token, 409 means another program is polling the same bot, 429 and 5xx are retried. |
| `bot.py` | Polling thread plus a sender thread, commands, notifications. |
| `service.py` | Start, stop, restart and test for the app and the CLI. |

**Security**
- Private chats only; groups, channels and other bots are ignored.
- Only authorised accounts are served. Unknown senders get one reply per hour that shows their ID, and both the message and the refusal are logged.
- 20 messages per minute per account.
- Messages older than 10 minutes when the bot starts are skipped, so a backlog isn't replayed.
- `/resume_control` needs the approval PIN and an account with "can approve". The PIN message is deleted from the chat and never logged.
- Every message, in and out, is logged with secrets masked.

**Commands:** /start, /help, /status, /tasks, /task N, /files N, /cancel [N], /plan, /review, /pause, /resume, /stop (emergency stop), /resume_control PIN, /speed [profile]. Plain text becomes a task (source `telegram`, linked to the account).

**Files in:** saved to `Documents\DeskAgent\Telegram inbox\<date>\`. Names are made safe and never overwrite an existing file. If you add a caption, it becomes a task that names the saved file.

**Results out:** when a task you started from Telegram finishes, you get the summary or the problem. Office files and PDFs it created in the workspace are sent (up to 5); code files are listed, and `/files N` sends everything. Files outside the workspace are never sent.

**Agent events:** an emergency stop, a resume, or a pause caused by your own mouse or keyboard input is announced to the authorised accounts that have used the bot.

**App:** the Telegram page has a Connection card: live status, Start/Stop bot, Test token, and "Run the bot whenever DeskAgent is open". Saving a new token restarts the bot; removing the token stops it. **CLI:** `telegram test` and `telegram run`.

## Tests
498 passed and 8 skipped (they need a real Windows desktop) here. `test_telegram.py` (24 tests) runs against a fake Telegram server and covers:
- token handling and redaction
- refusing strangers, ignoring group chats and old messages, the rate limit, and removed accounts
- every command, and the PIN flow including deleting the PIN message
- file names, duplicates and size limits
- the polling thread starting and stopping
- **Demo 1:** a Telegram message "Analyse sales.xlsx … send me the report" goes through the real engine and `excel.create_report`. The reply contains the summary and the actual `Sales report.xlsx` file, and the outbound log reads text, text, document.

There is also a failure-path test (a failed task is reported and no files are sent), and tests for the GUI connection controls and the CLI.

A garbage-collection crash in the new page (an event-bus callback creating a cycle through a Qt object) was found during testing and fixed with a weak reference.

## Known limits
- Voice notes are answered with "not supported yet". Speech-to-text needs a separate service.
- There are no approval buttons in Telegram yet. Risky actions are still refused; approvals over Telegram come with the approval workflow in Phase 10.
- The bot runs only while DeskAgent (or `telegram run`) is open and the PC is online.
