# Phase 2 Report — Desktop Dashboard and Settings

## Objective

A native Windows app (PySide6) where every control is wired to real data: you can see the agent's state and configure it. Settings must survive restarts, and there must be no buttons that do nothing.

## What was built

| Area | Files | What works |
|---|---|---|
| App shell | `deskagent/app/main.py`, `main_window.py` | Sidebar navigation and five pages. Pages that show live data refresh every 3 s. A status bar shows Credential Manager and the data folder. Opened with `python -m deskagent app` or `scripts\start.ps1`. |
| Themes | `deskagent/app/theme.py` | Dark-first theme plus a light theme, switched instantly from Settings → General and remembered. Status text pairs a symbol with its colour (● ▲ ■ ○), so it never depends on colour alone. |
| Dashboard | `pages/dashboard.py` | Task counts, default AI provider and key status, active speed profile, Telegram accounts and token, Credential Manager status, recent tasks. Parts not built yet are labelled with the phase they arrive in. |
| Task manager | `pages/tasks.py` | All tasks with a status filter; steps and full log for the selected task; cancelling a task that isn't finished (with confirmation and an audit entry). |
| Human-Speed | `pages/speed.py` | Profiles (Slow, Normal, Human-like 46/50/60, Fast, Custom). Three sliders: moving one switches to Custom, and Save stores it. Per-application overrides (process name, profile, typing mode, extra delay). |
| Telegram | `pages/telegram.py` | Saving, replacing and removing the bot token (format checked, stored in Credential Manager); adding and removing authorised Telegram IDs; recent message log. |
| Settings → AI providers | `pages/settings.py` | Presets for **OpenRouter** (`https://openrouter.ai/api/v1`) and **Ollama Cloud** (`https://ollama.com/v1`), both OpenAI-compatible, plus OpenAI, Anthropic, Gemini, Ollama and LM Studio. Name, type, base URL, model, enabled, default. The key goes to Credential Manager and is never shown again. HTTPS is required except for localhost. |
| Settings → Security | | The 7 always-ask approval rules (fixed, cannot be turned off), approval PIN (4–8 digits), audit log viewer. |
| Settings → Storage & logs | | Data/log folders with Open buttons, database size, retention values, "Delete old records now". |
| Settings → General | | Theme; "Start DeskAgent when I sign in" (a launcher in your own Startup folder, so no registry changes or admin rights); re-run the setup wizard. |
| First-run wizard | `wizard.py`, `setup_logic.py` | Provider (OpenRouter by default) + model + key; Telegram token + your ID; approval PIN. Each part can be skipped. Everything is checked **before** anything is saved, so a mistake never leaves a half-finished setup. |
| Data layer | `database/providers_repository.py`, `speed_repository.py`, `telegram_repository.py` | Reusable by the engine in later phases. |

## Tests

145 tests (100 from Phase 1, 22 data-layer tests, 24 window tests) run without a screen, so no windows pop up during testing. They cover: navigation; dashboard values matching the database; theme switching and persistence; profile selection; slider → Custom → saved → still there after a simulated restart; app overrides (including validation and the "No" answer); adding OpenRouter with a key (key stored, field cleared); provider validation; deleting a provider also deleting its key; keeping an existing key when the field is left blank; PIN validation; retention; the start-at-sign-in launcher; Telegram token and accounts; cancelling tasks and the status filter; the wizard saving everything, skipping everything, validating pages, and saving nothing when an input is bad.

Verification here: 144 passed, plus 1 Windows-only test skipped, with warnings treated as errors; lint clean; screenshots of every page checked. Two display problems found that way were fixed: primary buttons inside cards had lost their colour, and a tab label showed "Storage _logs".

## Not in Phase 2 (by plan)

AI chat and the "Test connection" button (Phase 3, with the AI layer), live desktop preview (Phase 4), the Telegram bot connection (Phase 8), and the work-session page (Phase 9). Their pages are not shown yet, so there are no dead controls.

## Next: Phase 3 — AI provider integration

Provider interface and adapters (OpenRouter first, via the OpenAI-compatible adapter), a real "Test connection" button, the planner that turns an instruction into a validated step-by-step plan, the tool registry, and the local API.
