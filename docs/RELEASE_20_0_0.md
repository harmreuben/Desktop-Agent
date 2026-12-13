# DeskAgent 20.0.0: one complete update, from 5.0.1 to 20.0 (Windows)

This release contains everything from 5.0.2 to 20.0: the fixes from task #82 (see `RELEASE_6_0_0.md`) and every Windows item on the roadmap. Each version's item is here in a first, working form. Each was tested on its own, but none has run on your PCs yet. macOS and Linux (14.0) are left out because you asked for Windows only.

Anything that runs on its own stays **off** until you switch it on:
- scheduled jobs;
- projects (only after you approve each one);
- the team folder;
- spoken reports;
- `/watch`.

Every approval and safety rule from earlier versions still applies to everything below.

## What each version brings

| Version | Roadmap item | What you get |
|---|---|---|
| 5.0.2 | Fixes from task #82 | No stopping hours early. Failing tests are one problem, and a rerun with nothing changed is refused. Code files go to VS Code. Replacing a file is checked on disk. The final report must be honest. Folder names like `DeskAgent\x` are found. |
| 6.0 | Reliability | Every key checks that the window still has the keyboard. Typing carries on after a notification. `/selftest` and **Run the self-test** check Notepad, VS Code, the terminal and Excel one by one. |
| 7.0 | Sees like a person | `desktop.click_described` clicks what a person would describe. `desktop.handle_popup` closes tips and offers gently, but never answers questions about saving, deleting, installing, signing in, paying or sending. Excel in another language: actions that need English ribbon letters say so and point to click by description. |
| 8.0 | Web and business work | WhatsApp Web (`desktop.send_whatsapp`). Outlook on the web as well as Gmail (`service: outlook` or `outlook-work`). Invoices typed into Excel with formulas and checked (`desktop.make_invoice`). Google Sheets through `sheets.new`. Sending always asks first. |
| 9.0 | All your PCs in one place | The team folder: each PC's status, shared lessons, `/team` from your phone, and the control panel (below). |
| 10.0 | Projects over days | `/project new NAME \| goal \| days \| HH:MM \| hours`. The AI drafts one part per day, and nothing runs until `/project approve`. Each day the next part starts at its time with what earlier days did. Each day's report goes to your chat. A day that didn't finish is tried again the next day. |
| 11.0 | Talk to it | `/tell <text>` changes the running job's course: it reads your words before its next step. Voice notes saying "stop", "pause", "resume", "cancel" or "tell it …" work as commands. `/speak pc\|phone\|both` reads results aloud with the Windows voice and/or sends them as sound. |
| 12.0 | Teach it by showing | `/teach start NAME`, then do the job yourself. It notes the windows you use and a few small pictures, but never your keys or clicks. `/teach stop` writes the steps as a recipe, and `/teach save` keeps it. |
| 13.0 | Recipes from others | `/recipe export NAME` makes a file. A recipe file you receive is shown in full and added only with `/recipe install NAME`. `/recipe starters` offers ready-made recipes: M-Pesa summary, weekly sales, monthly bookkeeping, payroll draft, school report, tidy Downloads. |
| 15.0 | A product for others | The control panel: Settings → Local API → **Open the control panel**. In your browser on this PC, it shows all your PCs, the current job with its fix-later list, recent tasks (with cancel), projects, and recipes (with Run). You can also start a task from it. Several Telegram accounts with approve rights already worked. |
| 16.0 | Your phone too | `/watch 5` sends a screen picture every 30 seconds for 5 minutes. Telegram stays the phone app. |
| 17.0 | A team of agents | `/handoff pc2 <job>` gives a job to the other PC through the team folder. It runs there with all its approvals, and the result comes back to your chat. Lessons learned on one PC reach the other. |
| 18.0 | Business processes | Business recipes: bookkeeping, payroll draft (only the rates in your sheet, never guessed, and never paid or sent), monthly reports. Run them on a schedule (`/schedule`) or as projects. `/audit` shows the latest actions on record. |
| 19.0 | Improves itself | `/selfreview` reads its recent failures and reports what keeps going wrong. It proposes lessons, which are added only with `/selfreview apply`. |
| 20.0 | Your operations hub | Projects keep every day's report (`/project history`). The panel and `/team` show all PCs, jobs, projects and recipes in one place. |

## Not included, and why

- **macOS and Linux (14.0)** are left out because you asked for Windows only.
- **A separate phone app and DeskAgent running on the phone** are not built: Telegram is the phone app. Building, signing and publishing a store app is outside a Windows release.
- **Licences for selling DeskAgent to others** are not built: they need a licensing server, which you don't have.
- **Writing and shipping its own code** is not built. `/selfreview` proposes, and you approve, but DeskAgent never changes its own program. A program that rewrites itself unattended on two PCs is a risk to both.
- **The control panel is reachable only from the PC it runs on.** It is never opened to the network. Your other PCs appear in it through the team folder.

## Setting up the new parts

1. **Each PC needs a name:** send `/pcname pc1` to one PC and `/pcname pc2` to the other.
2. **Team folder:**
   1. On PC1, open Settings → Team folder. Choose a OneDrive folder, click **Make a new code**, then **Save and turn on**.
   2. On PC2, choose the same OneDrive folder (its path on that PC) and type the same code. The code never goes through chat.
   3. Send `/team` to see both PCs.
3. **Control panel:** turn on Settings → Local API, restart DeskAgent, then click **Open the control panel**.
4. **Run `/selftest` on both PCs** before any long job.
