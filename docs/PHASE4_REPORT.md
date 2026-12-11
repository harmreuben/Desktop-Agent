# Phase 4 Report — Windows Computer Control

## Objective

Let the agent operate Windows desktop apps safely: open and switch apps, manage windows, use UI controls, type, click, scroll, take screenshots and read the screen, checking every action's result. Only one task may control the mouse and keyboard at a time, and an emergency stop takes control away instantly.

## What was built

| Area | Files | What it does |
|---|---|---|
| Desktop interface | `deskagent/computer/backend.py` | One interface for windows, UI controls, input and screen; tools only use this. |
| Windows backend | `deskagent/computer/windows.py` | UI Automation via pywinauto (controls by name, invoke, read field text through the Value/Text patterns); real mouse and keyboard via pyautogui and SendInput (eased movement, literal typing of `+ ^ % ~ ( ) { } [ ]`); multi-monitor screenshots via mss; per-monitor DPI awareness so coordinates are exact. Each thread sets up COM in Qt-compatible mode. Every pywinauto call was checked against the 0.6.9 source. |
| Screen reading | `deskagent/computer/ocr.py` | OCR with RapidOCR, entirely on this PC; keeps reading order. |
| Change detection | `deskagent/computer/screen.py` | Before/after comparison that ignores rendering noise. |
| Safety rules | `deskagent/computer/protection.py` | Never controls terminals (cmd, PowerShell, Windows Terminal, WSL), system tools (Settings, Registry, Task Manager, Control Panel, security), password managers, the Run box or DeskAgent itself. Refuses buttons that delete, send, pay, submit, discard or uninstall, and keys like Delete, Shift+Delete, Alt+F4, Win+R, until the approval workflow exists. |
| Desktop tools | `deskagent/tools/desktop.py` | `list_windows`, `screenshot`, `read_screen`, `list_controls` (read); `open_app`, `focus_window`, `window_state`, `click_control`, `type_text`, `press_keys`, `click_at`, `scroll` (write, holding the desktop lock). Each checks its result: a new window appears; the window really comes to the front; the window state changed; typed text can be read back from the field, or else the screen visibly changed; a coordinate click only counts if something changed. |
| Engine | `orchestration/engine.py` | Registers the desktop tools when Windows control is available; each task gets its own lock owner (`task:N`); the lock is always released when a task ends. `emergency_stop()` takes control away, cancels every running task and records it in the audit log; `resume_control()` hands control back. |
| Emergency stop | `deskagent/computer/hotkey.py`, sidebar | **Ctrl+Alt+Shift+S** works in any window (Windows RegisterHotKey: no admin rights, no keyboard hook). There's a red **Emergency stop** button always in the sidebar; it becomes **Resume control**. PyAutoGUI's corner fail-safe also stays on: slam the mouse into the top-left corner. |
| Live desktop page | `app/pages/live_desktop.py` | Who controls the mouse and keyboard, the active window, a screen preview (on demand or every few seconds); captures aren't saved. |
| Planner | `ai/planner.py` | Guidance: find controls by name and click them by name, use coordinates only as a last resort, check results with `read_screen`, and stay away from protected apps. |
| CLI | `cli.py` | `ask` can now use the desktop (with the hotkey active); `doctor` checks desktop control and OCR on Windows. |

## Also in this package (from testing Phase 3)

- Detect lists and suggests the **newest** models first (e.g. `gemini-3.5-flash` before `2.5`).
- When a provider says "model no longer available, use X", Test connection offers a **Use X instead** button.
- An old test result clears as soon as you change the model.
- **Backup model** (database migration 0002): if the main model is busy or retired, the backup answers automatically. A rejected key is never retried on another model.
- Checkboxes and radio buttons are now visible when unticked (they used to look like plain text).

## Tests

324 tests. On any computer: 317 pass here, covering the safety rules, change detection, OCR on rendered text, every desktop tool against a pretend desktop (including refusal before any input, typing that doesn't land, the lock timing out, emergency stop blocking input), the engine running desktop steps, emergency stop cancelling a task mid-action and releasing control, the Live desktop page and the stop button.

On your PC: 1 Credential Manager test (runs in setup) and 6 **real desktop tests**, which run only on request (`.\scripts\run_tests.ps1 -Desktop`). They cover the screen and monitors, mouse movement, hotkey registration, Notepad (open → new tab → type → read back → OCR → maximise/restore → screenshot), refusing a terminal window, and File Explorer opening a test folder and finding a file by name. **These have not run yet.** They are the proof for Phase 4.

## Known limits

- Mouse and typing speed are fixed, sensible values for now; the Human-Speed sliders take effect in Phase 5.
- If you move the mouse while the agent is working, both of you are moving it. Phase 5 adds automatic pause when you take over.
- When the screen is locked or the PC is asleep, Windows blocks input; tasks fail with a clear error rather than guessing.
- Apps that don't support UI Automation (some games and custom-drawn apps) can only be used through `click_at` and `read_screen`.

## Update 4.1 (after the first real desktop test run)

On Windows 11 the real tests passed for the screen and monitors, mouse movement, the emergency hotkey and File Explorer. Notepad typing worked, but the check that reads the text back came up empty. 4.1 makes that check robust:
- it reads the focused element through **both** accessibility interfaces (Text, then Value), skipping empty answers;
- it also reads the window's editor and edit boxes directly (Notepad's text lives in its Document control);
- it waits up to 2 seconds for the app to catch up;
- it then falls back to reading the screen (OCR, allowing small misreads);
- when the text still isn't found, the result says what the field actually shows, so a failure explains itself.

The Notepad test now presses Ctrl+N through the agent's own key tool, which brings Notepad to the front first. Two harmless warnings are gone: mss 10's renamed class, and pywinauto's COM-mode notice.

## Update 4.2

The improved check in 4.1 found the real cause: typed text arrived **scrambled** in Windows 11 Notepad. "DeskAgent test" plus 6 random characters became "DeskAgent dddddd43633". pywinauto sends each character as a Unicode key event (VK_PACKET), and Notepad drops and reorders those when they arrive quickly.
- Text longer than 3 characters is now **pasted**: put on the clipboard, Ctrl+V, then your previous clipboard text is restored. It's reliable in Notepad, Excel and Word. `method: "type"` still presses each key, for fields that refuse pasting.
- Key-by-key typing now uses real key codes (`vk_packet=False`) at a slightly slower pace, and any non-ASCII text is pasted.
