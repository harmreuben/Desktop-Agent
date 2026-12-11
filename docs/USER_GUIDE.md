# DeskAgent user guide

## First start
1. Open **DeskAgent**. The setup wizard asks for an AI provider. Paste your API key (for example Gemini); DeskAgent detects the provider and suggests a model. Keys are kept in Windows Credential Manager.
2. **Settings → Security**: set an **approval PIN**. You need it to approve payments and security changes from your phone.
3. Optional: on the **Telegram** page, add your bot token and your numeric Telegram ID, then click **Start bot**.

## Giving tasks
- **Chat** (or the **Start** page tiles): type what you want, for example "Analyse sales.xlsx in my Documents, total the sales, list unpaid invoices and make a report".
- **The mode box:**
  - **Do it** carries out the work.
  - **Plan only** proposes a plan and changes nothing.
  - **Review only** inspects and reports, for example a code review.
- **On your phone:** send the bot a message. You get the result, and any report or document it made is sent to you.

## When the agent asks first
Deleting (to the Recycle Bin), replacing an original file, sending, paying, submitting a form or running a risky command makes the task wait. The window jumps to **Approvals**, and Telegram shows **Approve** and **Reject** buttons.
- A yes covers that one action. No answer in 10 minutes means no.
- Payments and security changes need your PIN on Telegram: `/approve 12 1234`.

## Stopping
- **Emergency stop:** press **Ctrl+Alt+Shift+S**, click the red button, or send `/stop`. Resume with the button, or `/resume_control PIN`.
- **Pause:** click **Pause agent** or send `/pause`. If you move the mouse while the agent is working, it pauses by itself.
- **Take a break:** use **Work sessions → Take a break now**, or send `/break 20`.

## Work sessions
**Work sessions** give the agent a time budget for your queued tasks, for example 4 hours as 50-minute blocks with 10-minute breaks and no task longer than 30 minutes. During breaks it starts nothing new and leaves the PC to you. You get a report at the end.

## Memory
Tell it things to remember ("remember that my invoices are in Documents\Billing", or `/remember …`). See, edit and delete them on the **Memory** page. Secrets are refused.

## Coding
Projects live in `Documents\DeskAgent\projects`, plus folders you add under **Settings → Coding folders**. The agent:
- reads the project before changing it
- runs the tests
- saves a Git checkpoint after each verified change, so you can always go back

Pushing to GitHub and other risky Git commands ask you first.

## Web
Web tasks use Edge with DeskAgent's own profile, so it isn't signed in to your accounts. It reads, searches and downloads freely. Anything that sends, pays or submits asks first. It never types passwords, card numbers or PINs; you type those.

## Where things are
- **Your files and reports:** `Documents\DeskAgent`
- **Tasks, settings and logs:** `%LOCALAPPDATA%\DeskAgent`
- **Keys:** Windows Credential Manager (search for "DeskAgent")
- **Backups:** `deskagent-cli backup create`

## Help
- Start menu → **DeskAgent health check** (or `deskagent-cli doctor --browser`) checks everything.
- `docs/SECURITY.md` explains every protection and its limits.
