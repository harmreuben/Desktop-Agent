# Phase 10 report: approvals, security and integration

## Approval workflow
- **`deskagent/approvals/service.py`**
  - **Lifecycle:** a request is stored in `approval_requests`, then waits for an answer, expires (10 minutes by default), or ends when the task is cancelled. Every step is audited and published on the event bus.
  - **Trust rule:** decisions count only when made inside DeskAgent's own process. If the database is changed directly, the request counts as rejected and the attempt is audited as `approval.tampered`.
  - **Start-up:** requests left from a previous run expire.
  - **PIN:** payments and security changes approved from Telegram need the PIN.
- **Engine**
  - **Risky by nature:** before running a tool whose risk is destructive, external, financial or security, the task moves to `waiting_for_approval` and asks.
  - **Discovered while running:** a tool can raise `ApprovalRequired` mid-step (a browser "Pay now" button, a "Send" button in an app, `git push`). The engine then asks and retries that step once, approved.
  - **Scope:** a yes covers that one step. A no or no answer fails the task with a clear "not done" message.
- **New actions that are possible only with approval**
  - `files.delete` moves one file to the Recycle Bin.
  - `files.replace_original` backs up the original first, then verifies the copy by checksum.
  - Git push, pull, fetch, clone, reset, clean, restore, rm, rebase, merge, revert, tag and remote, plus unsafe forms of branch, checkout, switch, stash and commit.
  - Send, Pay and Delete buttons in desktop apps.
  - POST forms and danger buttons in the browser.
- **The app:** an **Approvals** page with requests waiting for you and a history. The window comes to the front with a count on the sidebar, and payments, deletes and security changes ask "Are you sure?".
- **Telegram:**
  - Approve and Reject buttons are sent to accounts that can approve.
  - `/approvals`, `/approve N [PIN]` and `/reject N`.
  - A button press by an account that isn't authorised is refused.
  - For payments and security changes, only Reject is offered as a button, plus the PIN instruction.

## Security review fixes
1. **Check before click.** `desktop.click_control` now checks the control's real name **before** clicking. Before, a partial name like "Se" could press "Send" before the check ran.
2. **The agent can't answer its own approvals.** Telegram Desktop (and Ayugram and Kotatogram) is off-limits to desktop control. Telegram Web, t.me and DeskAgent's own API are off-limits to the browser.
3. **Database tampering doesn't approve anything** (see the trust rule above).
4. `docs/SECURITY.md` describes the protections and their limits.

## Tests
580 passed and 8 skipped. The new tests:
- **the service:** answering from another thread, expiry, cancellation, expiry at restart, masking secrets, the PIN for money
- **the engine:** the waiting status then a yes, a no that keeps the file, replace-original with backup, files from outside the workspace refused, the desktop Send button with yes and with no (including a partial name)
- **git push and the browser:** git push rejected; a browser order is posted only after a yes
- **Telegram:** buttons, strangers, the PIN, rejecting, and the full flow where a task waits and a Telegram tap completes it
- **security fixes:** database tampering, and blocked Telegram and API targets
- **GUI:** the page, the confirm box for money, and the window coming forward

**Both demos:**
- **Demo 1** (Telegram → Excel report → the file sent back) is covered by `test_demo1_telegram_excel_report_file_returned`.
- **Demo 2** (coding: a bug is found, fixed, proven and checkpointed) is covered by `test_agent_fixes_a_bug_end_to_end`.

Both still need confirming on your PC with the real AI and Telegram.
