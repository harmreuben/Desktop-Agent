# Phase 11 report: packaging (version 1.0.0)

## What was built
- **`packaging/deskagent.spec`** (PyInstaller) builds one folder, `dist\DeskAgent\`, with **DeskAgent.exe** (the app, no console) and **deskagent-cli.exe** (commands). They share one copy of Python and the libraries. It collects:
  - the SQL migrations
  - Playwright's driver
  - the OCR models and ONNX runtime
  - python-docx/pptx templates
  - pywinauto/comtypes and pywin32
- **`packaging/deskagent.iss`** (Inno Setup) builds **DeskAgent-Setup-1.0.0.exe**:
  - a per-user install with no admin rights
  - Start menu entries for the app, a health check and Uninstall
  - an optional desktop shortcut and an optional "start when I sign in"
  - it closes a running DeskAgent before updating, and replaces old files cleanly
  - the uninstaller keeps your data and says where it is
- **`scripts/build_release.ps1`**:
  1. runs the tests
  2. builds the folder
  3. smoke-tests the built `deskagent-cli.exe` (version, database set-up, `doctor --browser`) with a temporary data folder and a test credential name, so your real data and keys aren't touched
  4. makes a portable zip
  5. makes the Setup.exe, installing Inno Setup with winget if needed
- **App changes for the installed version**
  - The startup shortcut runs `DeskAgent.exe`, and the installer's own shortcut is recognised.
  - Coding tasks use the PC's Python (the `py` launcher first, skipping the Microsoft Store placeholder), with a clear message if there is none.
  - `deskagent.exe` and `deskagent-cli.exe` are protected from the agent's own clicks.
  - There is a new `doctor --browser` check.
- **Docs:** a README install section, `docs/USER_GUIDE.md`, and version 1.0.0.

## How it was checked
My sandbox can't make Windows .exe files, so I built a **Linux bundle from the same build file** and ran it. That found two real problems before you saw them:
1. **The bundle couldn't find the database migrations,** so the first start would have failed. They're loaded by name, which the bundler can't see. The fix includes them explicitly, and the build now stops if it can't list DeskAgent's modules.
2. **`doctor --browser` crashed** with a name clash. Fixed, and there's now a test for it.

After the fixes, the bundle created its database, passed `doctor`, started the real browser through the bundled Playwright driver, made a backup, and opened the app window.

586 tests pass and 8 are skipped. The new packaging tests cover the startup shortcut in the installed app, the PC's Python being used, the protected process names and the build files.

## Still to confirm on your PC
Run `scripts\build_release.ps1` and send me the output. The Windows-only parts (pywinauto, the comtypes cache, xlwings and Edge inside the built .exe) can only be proven there. Then install the Setup.exe and run the health check from the Start menu.
