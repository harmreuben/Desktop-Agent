# DeskAgent security overview

## What it protects
Your files, accounts, money and PC from mistakes by the AI, from instructions hidden in content it reads (files, web pages, the screen), and from other people on Telegram.

## Layers
| Layer | Protection |
|---|---|
| Secrets | API keys, the bot token and the PIN live only in Windows Credential Manager. They never go in files, logs, backups, memory or the AI prompt. The redactor masks known secrets and key-shaped text everywhere. |
| AI input | File, page, screen and tool text is wrapped as untrusted data, and the planner is told never to follow instructions found there. Plans are checked against the tool list and its argument rules. |
| Files | Reading is allowed under your home folder, except AppData, .ssh, .gnupg and DeskAgent's data. Writing new files is allowed only in the workspace (`Documents\DeskAgent`). Deleting (to the Recycle Bin) and replacing originals need approval, and originals are backed up first. |
| Desktop control | Terminals, system and security tools, password managers, DeskAgent and Telegram are never controlled. Dangerous keys (Delete, Alt+F4, Win+R…) are blocked. Buttons like Send, Pay or Delete need approval, and the real control name is checked before the click. There is an emergency stop (Ctrl+Alt+Shift+S, the red button, or /stop), and the agent pauses when you take over the mouse or keyboard. |
| Browser | It uses its own profile, so it isn't signed in to your accounts unless you sign in there. Only http and https; Telegram and DeskAgent's API are blocked. POST forms and Pay/Send/Delete/Order buttons need approval. Password, card, PIN, OTP and M-Pesa fields are never typed into. Downloads are never opened. |
| Coding | Projects only in your approved coding folders. Commands are lists of words with no shell and only allowlisted programs. pip installs go only into the project's .venv. Risky git commands need approval. There are time limits, the whole process tree is killed when one runs out, secret files are never read, output is redacted, and each change can be a Git checkpoint. |
| Approvals | Each approval covers one action. No answer within 10 minutes means no. Telegram approvals need an account with "can approve", plus the PIN for payments and security changes. Only answers given inside DeskAgent's own process are trusted, never the database alone. Requests left from a previous run expire at start-up. |
| Telegram | Private chats with authorised accounts only. 20 messages a minute. Messages from before the bot started are not replayed. PIN messages are deleted. Everything is logged with secrets masked. |
| Records | An audit log of every task, approval, setting change and refusal, plus task logs and checkpoints. Retention limits are applied to logs and messages. |

## What it cannot protect against
- **Code you let it run in a project runs with your Windows permissions,** like code you run yourself. Only add coding folders you trust. This is the reason approvals are trusted only inside DeskAgent's own process.
- **Anyone who can use your Windows account,** or who has your Telegram account and PIN, can control DeskAgent.
- **Websites can show misleading content.** The agent treats page text as information only, but double-check anything that matters before approving.
