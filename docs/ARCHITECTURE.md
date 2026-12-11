# DeskAgent — Technical Architecture

Universal AI Desktop Automation Agent for Windows 10/11.
Status: all 11 phases (plus 9B, browser, and Screen mode) delivered. Version 1.7.1. Update this document whenever a decision changes.

---

## 1. Guiding decisions

| Decision | Choice | Why |
|---|---|---|
| Runtime | One Windows process, Python 3.12 | Simplest to install, debug and package; no Docker. |
| Concurrency | Qt main thread for the UI + one dedicated **asyncio "engine" thread** for everything else | Qt and asyncio each need to own an event loop. Keeping them in separate threads avoids fragile loop-merging libraries. |
| UI ↔ engine | `asyncio.run_coroutine_threadsafe` (UI → engine) and Qt signals fed by the engine's event bus (engine → UI) | Thread-safe in both directions with no polling. |
| Blocking work (pywinauto, COM/Excel, OCR) | `asyncio.to_thread` with cancellation checks between steps | Keeps the engine loop responsive so pause/stop always work. |
| Local API | FastAPI served by uvicorn **inside the engine loop**, bound to `127.0.0.1` only, bearer-token protected | Lets scripts/tools talk to the agent without exposing the machine. |
| Remote control | Telegram Bot API, **long polling (outbound only)** | No open ports, no public IP, works behind NAT. |
| Storage | SQLite (stdlib `sqlite3`), WAL mode, numbered SQL migrations | Zero-install, transactional, inspectable. |
| Secrets | `keyring` → Windows Credential Manager (DPAPI-encrypted per Windows user) | OS-grade encryption; nothing secret in `.env`, logs or the DB. |
| AI | Provider-neutral interface; adapters for OpenAI, Anthropic, Gemini, and any OpenAI-compatible local server (Ollama, LM Studio) | Swap models without touching the planner or tools. |

## 2. Layered view

```
┌──────────────────────────── Interfaces ────────────────────────────┐
│ PySide6 desktop app │ Telegram gateway │ Local FastAPI │ CLI       │
└──────────────┬──────────────────┬────────────────┬─────────────────┘
               ▼                  ▼                ▼
┌──────────────────────── Orchestration engine ──────────────────────┐
│ Task queue · Task state machine · Planner · Executor loop          │
│ Cancellation tokens · Timeouts/retries · Desktop-control lock      │
│ Session manager (work/break schedule, Safe Break Mode)             │
│ Permission engine (risk → auto / approve / deny) · Event bus       │
└──────┬─────────────┬──────────────┬──────────────┬─────────────────┘
       ▼             ▼              ▼              ▼
┌──────────┐ ┌──────────────┐ ┌───────────┐ ┌────────────────┐
│ AI brain │ │ Tool registry│ │ Memory    │ │ Security/audit │
│ providers│ │ (all tools)  │ │ (working +│ │ secrets, audit │
│ planner  │ │              │ │ long-term)│ │ log, redaction │
└──────────┘ └──────┬───────┘ └───────────┘ └────────────────┘
                    ▼
 ┌─────────────┬──────────────┬─────────────┬────────────┬──────────┐
 │ Computer    │ Screen       │ Human-speed │ Excel &    │ Coding   │
 │ control     │ recognition  │ engine      │ documents  │ engine   │
 │ (UIA,mouse, │ (screenshot, │ (mouse,     │ (openpyxl, │ (fs, git,│
 │ keyboard,   │ OCR, change  │ typing,     │ pandas,    │ terminal,│
 │ windows)    │ detection)   │ timing)     │ xlwings…)  │ tests)   │
 └─────────────┴──────────────┴─────────────┴────────────┴──────────┘
                    ▼
            SQLite database  ·  log files  ·  Git checkpoints
```

**Rule:** every module talks to the rest of the system only through the orchestration engine (tools are registered with it; interfaces submit tasks to it). No module imports a sibling interface module. This is what prevents "disconnected tools" and circular imports.

## 3. How a task runs

1. **Intake** — a message arrives (desktop chat, Telegram, API). It becomes a `tasks` row with status `queued`, source and requester recorded, and an audit entry.
2. **Planning** (`planning`) — the AI brain receives the instruction, relevant memory, the tool catalogue and the user's speed/session settings, and returns a structured plan (JSON validated by Pydantic): steps, tool per step, expected outcome, and how each step will be verified.
3. **Permission check** — each planned step's tool declares a risk level (`read`, `write`, `destructive`, `external`, `financial`, `security`). The permission engine decides `allow`, `require_approval` or `deny`. Approval requests go to the desktop app and Telegram (`waiting_for_approval`).
4. **Execution** (`running`) — the executor runs steps in order. Steps that touch mouse/keyboard must hold the **desktop-control lock**. After each step the tool returns an *observation*; the executor runs the step's *verifier* (e.g. "file exists and has sheet X", "window title contains Y", OCR finds text). A failed verifier is an error, not a success.
5. **Recovery** (`recovering`) — errors are classified (transient / environment / logic / permission / fatal). Transient errors retry with back-off up to a limit; logic errors go back to the planner with the observation; permission and fatal errors stop the task.
6. **Checkpoints** — after each verified step a `task_checkpoints` row stores the completed steps, remaining steps and context; code projects also get a Git commit.
7. **Completion** — `completed` only when every step's verifier passed. Results (text + generated files) are reported to whichever interface started the task.

**Rounds (Phase 7).** A plan can end with `continue_after: true`. The engine then runs those steps, gives the results back to the planner (wrapped as untrusted data), and the planner adds the next steps. There are at most 8 rounds; the last round is told it is the last. All steps from all rounds belong to one task and one checkpoint sequence. **Modes:** `auto` does the work, while `plan` and `review` only get the read-only tools (the registry is filtered, so this does not depend on the AI obeying).

Pause, stop and emergency stop work at any point through **cancellation tokens** that every long operation checks.

## 4. Module responsibilities

| Package | Responsibility |
|---|---|
| `deskagent/app` | PySide6 desktop app: dashboard, chat, live desktop, task manager, speed, sessions, Telegram, settings, first-run wizard. |
| `deskagent/core` | Domain types: task states + transition rules, errors and classification, cancellation tokens, event bus, desktop-control lock. No I/O. |
| `deskagent/orchestration` | Task service, queue, planner/executor loop, retries, timeouts, resource monitoring. |
| `deskagent/ai` | Provider interface and adapters (OpenAI, Anthropic, Gemini, local OpenAI-compatible), prompt templates, structured-output parsing. |
| `deskagent/tools` | Tool registry, tool base class (name, schema, risk level, verifier). |
| `deskagent/computer` | Windows control: pywinauto UIA backend, window/process management, file explorer operations, DPI-aware multi-monitor coordinates. |
| `deskagent/vision` | Screenshots (mss), OCR (RapidOCR), UI element detection, before/after change detection. |
| `deskagent/humanspeed` | Mouse engine (eased, distance-aware paths), typing engine (variable intervals, clipboard insertion), timing engine (readiness waits), profiles and per-app overrides. |
| `deskagent/office` | Excel engine (openpyxl/pandas for files, xlwings for live Excel), Word (python-docx), PowerPoint (python-pptx), PDF (pypdf). Originals are never overwritten without approval. |
| `deskagent/coding` | Project inspection, file edits with backups, sandboxed terminal runner with command validation, test runner, Git checkpoints. |
| `deskagent/telegram` | Bot gateway, command router, user allow-list, file validation, voice transcription. |
| `deskagent/sessions` | Work-session scheduler and Safe Break Mode. |
| `deskagent/memory` | Working memory (per task) and long-term project memory (`memory_records`). |
| `deskagent/security` | Secret store, log redaction, audit log, permission engine, command validation, file-access rules. |
| `deskagent/database` | Connection management, migrations, repositories, retention. |
| `deskagent/config` | Typed settings (env + `.env` + DB-stored preferences), app paths. |
| `deskagent/observability` | Structured logging with secret redaction, rotating files. |
| `deskagent/api` | Local FastAPI service. |
| `tests/` | `unit` (run anywhere), `integration` (real SQLite/files), `windows` (need a real desktop session — marked and skipped elsewhere). |

## 5. Dependency choices

Added **per phase** so each `requirements.txt` only contains what is actually used and tested.

| Package | Phase | Purpose / notes |
|---|---|---|
| pydantic, pydantic-settings | 1 | Typed config and validated data (plans, tool arguments). |
| keyring | 1 | Windows Credential Manager access. |
| platformdirs | 1 | Correct per-user data/log folders (`%LOCALAPPDATA%\DeskAgent`). |
| pytest | 1 (dev) | Tests. |
| PySide6 | 2 | Native UI (LGPL — fine for personal and commercial use when dynamically linked, which PyInstaller does). |
| httpx | 3 | AI providers. **Decision in Phase 3:** all adapters call the provider HTTP APIs directly with httpx instead of the openai/anthropic/google-genai SDKs. That means one dependency, identical error handling, timeouts and retries for every provider, and simple fake-server tests. OpenRouter, Ollama Cloud, OpenAI and local servers share the OpenAI-compatible adapter. |
| fastapi, uvicorn | 3 | Local API. |
| pywinauto, pywin32, psutil | 4 | UI Automation, Windows APIs, processes. |
| pyautogui, pyperclip | 4/5 | Mouse/keyboard fallback, clipboard. |
| mss, Pillow, rapidocr-onnxruntime, opencv-python-headless | 4 | Fast screenshots, OCR without a separate Tesseract install, image diffing. |
| openpyxl, pandas, xlwings, python-docx, python-pptx, pypdf | 6 | Office automation. xlwings needs Microsoft Excel installed; openpyxl does not. |
| GitPython (or git CLI) | 7 | Checkpoints. Git for Windows must be installed. |
| playwright | 7/later | Browser automation (needs `playwright install chromium`). |
| python-telegram-bot (v21+, async) | 8 | Official Bot API wrapper. |
| PyInstaller + Inno Setup | 11 | Windows build and installer. |

## 6. Data model (SQLite)

All 17 required tables exist from Phase 1 (`deskagent/database/migrations/0001_initial.sql`), with foreign keys, `CHECK` constraints for statuses and indexes on the columns used for lookups and dashboards. Highlights:

- `tasks` → `task_steps`, `task_logs`, `task_checkpoints`, `approval_requests` (`ON DELETE CASCADE` from the task). `file_records` uses `ON DELETE SET NULL`, because generated files outlive task rows.
- `tasks.status` is constrained to the 9 required states; **legal transitions are enforced in code** (`core/task_state.py`) and every transition is logged.
- `audit_logs` is append-only from the application's side (no update/delete API).
- `agent_settings` is a typed key/value store for user preferences that must persist across restarts (speed sliders, theme, etc.).
- `speed_profiles` is seeded with Slow, Normal, Human-like (46 / 50 / 60 defaults), Fast and Custom.
- Retention: task logs and Telegram messages are purged after a configurable number of days; audit logs are kept separately and longer.

## 7. Security model

- **Secrets** (API keys, Telegram token, local API token) live only in Windows Credential Manager. `.env` holds non-secret settings.
- **Redaction** — a logging filter removes registered secret values and common key patterns (`sk-…`, bot tokens, `Bearer …`) from every log line.
- **Least privilege** — the agent runs as the normal user, never elevated. It never automates UAC prompts (Windows shows them on the secure desktop by design), login screens, or access controls.
- **Untrusted content** — text from web pages, documents, screenshots and downloaded files is passed to the AI as *data*, wrapped and labelled. Only the user (desktop, allow-listed Telegram ID, authenticated API) can create tasks or approve risky steps.
- **Approvals required** for: permanent deletion, overwriting originals, destructive terminal commands, external communications, purchases/financial actions, sensitive form submission, security-setting changes.
- **Telegram** — numeric user-ID allow-list, optional approval PIN, file type/size limits, uploads stored in a quarantine folder.
- **Audit log** for every task, approval, permission decision, setting change and remote command.
- **Emergency stop** — global hotkey, desktop button and `/stop`; cancels all tokens, releases the desktop lock and stops input immediately. PyAutoGUI's corner fail-safe stays enabled.

## 8. Project structure (target)

```
ai-desktop-agent/
├─ deskagent/
│  ├─ __main__.py            # CLI entry: python -m deskagent ...
│  ├─ config/  core/  database/  observability/  security/   ← Phase 1
│  ├─ orchestration/                                          ← Phase 1 (task service), grows later
│  ├─ app/  (pages/, theme, wizard, startup)                  ← Phase 2
│  ├─ ai/  api/  tools/                                       ← Phase 3
│  ├─ computer/  vision/                                      ← Phase 4
│  ├─ humanspeed/                                             ← Phase 5
│  ├─ office/                                                 ← Phase 6
│  ├─ coding/                                                 ← Phase 7
│  ├─ telegram/                                               ← Phase 8
│  ├─ memory/  sessions/                                      ← Phase 9
├─ tests/  (unit, integration, windows)
├─ scripts/  (setup.ps1, run_tests.ps1, start.ps1)
├─ docs/  (ARCHITECTURE.md, PHASE reports, user manual later)
├─ requirements.txt  requirements-dev.txt  pyproject.toml  .env.example
```

Folders for later phases are created when that phase is built, not before — no empty placeholder modules.

## 9. Roadmap

| Phase | Deliverable | Done when |
|---|---|---|
| 1 Foundation | Config, logging + redaction, secret store, DB + migrations (17 tables), task state machine, task service, cancellation, desktop lock, event bus, audit log, CLI, setup script | All unit/integration tests pass on Windows; `python -m deskagent doctor` is green. |
| 2 Desktop app | PySide6 shell, dark/light themes, all pages wired to real settings/DB, first-run wizard | Settings persist across restarts; no dead controls. |
| 3 AI providers | Provider interface + 4 adapters, planner with validated JSON plans, tool registry, local API | Live call to at least one provider; plan validation tests. |
| 4 Computer control | Windows/process mgmt, UIA control, mouse/keyboard, screenshots, OCR, change detection | Windows-marked tests pass on a real desktop (Notepad/Explorer). |
| 5 Human-speed | Profiles, sliders → parameters, per-app overrides | Timing tests within tolerance; settings persist. |
| 6 Excel & docs | Workbook create/read/format/formulas/charts/pivots (where supported), Word/PPT/PDF | Formula results verified against Excel recalculation. |
| 7 Coding engine | Project scaffold/inspect, edits with backups, terminal with validation, tests, Git checkpoints | Demo 2 (create project → fix intentional bug) passes. |
| 8 Telegram | Commands, chat instructions, files, voice, notifications, security | Demo 1 (Telegram → Excel report → file returned) passes. |
| 9 Memory & sessions | Long-term memory, work/break scheduler, Safe Break Mode, resume from checkpoint | Simulated break mid-task saves and resumes correctly. |
| 10 Security & integration | Permission engine everywhere, auth, full test suite, emergency-stop drills | All 18 required test areas pass. |
| 11 Packaging | PyInstaller build, installer, startup scripts, user manual, troubleshooting | Clean install on a fresh Windows user account. |

## 10. Technical risks and mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| UI automation brittleness (apps change layouts, custom-drawn controls without UIA support) | Steps fail | Prefer UIA/COM/file APIs; vision fallback; every step verified; retries + re-planning. |
| DPI scaling and multiple monitors | Clicks land in the wrong place | Process set to per-monitor DPI aware; all coordinates in virtual-screen physical pixels; tests on 100% and 150% scaling. |
| Locked screen / sleep / minimised RDP session | Mouse/keyboard automation cannot work | Detect locked workstation and pause with a Telegram notice; recommend power settings in the manual. File-level tasks (openpyxl, coding) can still run. |
| User moving the mouse during automation | Conflicting input | Desktop lock + detection of user input → auto-pause. |
| LLM mistakes / hallucinated success | Wrong work reported as done | Structured plans, verifiers per step, "completed" only after verification. |
| Prompt injection from web/docs/screens | Agent tricked into harmful actions | Untrusted-data labelling, risk-based approvals, no new tasks from content. |
| Telegram account compromise | Remote control of the PC | ID allow-list, approval PIN for risky actions, audit log, `/stop`, ability to disable remote control from the desktop. |
| Excel COM hangs / zombie EXCEL.EXE | Stuck tasks | Timeouts, process cleanup, openpyxl path for file-only work. |
| openpyxl does not calculate formulas | Unverified numbers | Recalculate via Excel (xlwings) when installed; otherwise recompute in pandas and compare. |
| Antivirus flags PyInstaller/automation builds | Install friction | Signed build if possible, onedir build, documented exclusions. |
| AI API cost and rate limits | Surprise bills / failures | Per-task token budget, provider fallback, usage logging. |
| GUI tests cannot run headless | Gaps in CI | Tests split by marker; Windows tests run on the real machine via `scripts/run_tests.ps1 -Windows`. |
