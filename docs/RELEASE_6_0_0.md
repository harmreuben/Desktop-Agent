# DeskAgent 6.0.0

This release fixes what task #82 showed. Task #82 was Nyumba Rentals: 10 hours were asked for, and it stopped after 2½ hours with 15 problems left. The release also adds the 6.0 reliability work and the Windows features from the 7–16 roadmap that could be built and tested.

It is called 6.0.0 because that is what it contains. It is **not** 20.0: the list at the end says which later roadmap items are not in it.

## Fixes from task #82

| What happened in #82 | Cause | Fix |
|---|---|---|
| The job said "done" after 153 of 600 minutes | A timed job could finish whenever the AI said so | A timed job that says "done" with more than 20 minutes left is sent back up to 3 times. Each time it must check every stage of the request against what really exists (files, tests, workbook), then fix what is missing. After the third check it may finish, with its report. |
| Tests run 6 ways with nothing changed (`python`/`py`, `discover`, `-t .`) | Each spelling became its own problem, and nothing stopped a rerun | Every run of a project's tests is now **one** problem. If no file has changed since the tests failed, a rerun is refused. The AI is told to read the error, open the file it names, fix it, and only then run the tests again. |
| A passing `allow_failure` run of one test file marked the failing suite "fixed" | Problems were matched on the project, and any success counted | Only a full test run that is required to pass marks test problems fixed. Other commands are now told apart by the command itself. |
| "Failed to import test module: test_cli" (`nyumba/main.py` instead of `__main__.py`) | — | A planner rule: `python -m <package>` needs `<package>/__main__.py`. The refusal message also points at it. |
| `DeskAgent\nyumba-rentals` was looked for in `…\DeskAgent\projects\DeskAgent\nyumba-rentals` | The workspace name was not taken off | A project written as `DeskAgent\<folder>` is found inside the DeskAgent workspace. |
| `setUp` became `setup` and `__init__.py` got another file's text | Code was typed into Windows 11 Notepad, which autocorrects and restores old tabs | Code and Markdown files always go to VS Code, even when the AI asks for Notepad. |
| README and USAGE kept their **old** text after a "replace" | Alt+Y went to the Save As box, not to the "replace it?" question. Waiting for "the file exists" was always true for an existing file. | Notepad now opens an existing file and types over it, then presses Ctrl+S. Save As over a file answers only the real "replace it?" box, then checks that the file on disk changed. If it did not, the open boxes are closed with Escape and the step says the old file is unchanged. |
| The final report said "all modules tested" with tests failing | The summary was not told what was still open | The report now gets the list of unsolved problems. It may not say "completed" or "tests pass" while any remain. |
| "Explorer" and "A1" could not be clicked | They have no name Windows can click by | Two planner hints: Ctrl+G goes to an Excel cell, and Ctrl+Shift+E opens VS Code's Explorer. There is also the new click by description (below). |

## 6.0 reliability

- **Every key is checked.** Before each key, DeskAgent checks that the window still has the keyboard. If another window comes in front, typing stops before that key, so DeskAgent knows exactly where it stopped and nothing goes into the other window.
- **Typing carries on after a passing interruption.** Some windows only take the keyboard for a moment: a Windows notification, Start or search, DeskAgent's own window, or a pop-up of the same app (but never a Save, Replace or Delete question). After one of these, the cursor clicks the window's title bar and typing continues from the exact character, up to 3 times per piece of typing. Another app you opened is never fought over. The error now names the window that came in front, so the next diagnostics say what took focus.
- **`/selftest`** (Telegram) and **Run the self-test** (Live Desktop page). This takes about 5 minutes and uses no AI. It checks each of these on this PC, one by one:
  - Notepad: type a note and save it;
  - Notepad: replace that note;
  - VS Code: type a small Python file;
  - the terminal: run that file;
  - Excel: open it, type a table, save the workbook and close it.

  A failed check is reported, and the next check still runs. Run it on both PCs after installing.

## From the later roadmap (Windows)

- **7.0: click by description.** `desktop.click_described` takes what a person would call the thing, such as "the Explorer icon in the left bar". It photographs the window with the coordinate grid and asks your AI service where that thing is. Before clicking, it checks that the place is inside that window and not covered by another app. Then it clicks with the visible cursor. This needs an AI service that can see pictures (`/ai test`).
- **8.0: WhatsApp.** `desktop.send_whatsapp` sends one plain-text message from WhatsApp Web in your browser. It always asks first, showing the number and the message. It refuses if WhatsApp Web is not linked, and it never presses Send before your yes.
- **13.0: recipes.** These are jobs you repeat, saved under a name:
  - `/recipe save rent-report <what to do>` saves one;
  - `/recipe rent-report` runs it;
  - `/recipe rent-report December only` runs it with extra words for this run only;
  - `/recipes` lists them;
  - `/recipe remove rent-report` removes one.
- **16.0: watching from your phone.** `/watch 5` sends a picture of the screen every 30 seconds for 5 minutes (at most 30), then stops. `/watch off` stops it early. Only accounts that can approve can use it, and it runs only because you asked.

## Not in this release

These roadmap items are not built. They need things that cannot be made or tested from here, and they are not faked:

- spoken reports;
- a phone app;
- a hosted web panel;
- licensing;
- several agents working together;
- macOS and Linux;
- DeskAgent writing and shipping its own code.

## After installing

1. Run `/selftest` on each PC.
2. Switch the speed to **fast** on long jobs if you want more done per hour (both PCs used "slow").
3. Add a backup AI (`/ai backup NAME`). On 12 December, Gemini answered "busy" to 132 of 246 requests.
4. For self-update: recreate the GitHub repository as SHA-1 (the current one is SHA-256), push, and tag `v6.0.0`.
