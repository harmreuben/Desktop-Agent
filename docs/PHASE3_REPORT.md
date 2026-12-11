# Phase 3 Report — AI Provider Integration

## Objective

Connect DeskAgent to real AI models and give it a planning-and-execution loop. It must understand an instruction, plan tool calls, run them, check that each one worked, and report honestly. Nothing counts as complete without that check.

## What was built

| Area | Files | What works |
|---|---|---|
| Provider adapters | `deskagent/ai/base.py`, `adapters.py` | One interface for OpenAI-compatible APIs (**Ollama Cloud**, **OpenRouter**, OpenAI, Ollama/LM Studio on this PC), Anthropic and Gemini, calling each API directly with httpx. HTTP errors are classified: 401/403 → key rejected; 402 → out of credit; 404/400 → model or request problem; 429/5xx/timeouts → temporary, retried twice with back-off. Retries stop immediately on cancel. |
| Factory + connection test | `deskagent/ai/factory.py` | Builds the client from the saved default provider and its Credential Manager key. **Test connection** (Settings) and `python -m deskagent test-ai` send one tiny message and report the model, latency and reply. |
| Tools | `deskagent/tools/` | Registry where each tool has a **fixed** risk level and its own verifier. Tools so far: `agent.reply`, `system.info`, `files.list_dir`, `files.read_text` (text files ≤ 2 MB), `files.write_text` (new text files in the workspace only; never overwrites; never writes scripts; verified by SHA-256 read-back). Unknown arguments are rejected. |
| File access rules | `deskagent/security/file_access.py` | Read inside your user folder; write only in the workspace. `AppData` (browser profiles, saved passwords), `.ssh` and DeskAgent's own data are blocked. Paths are fully resolved, so `Documents\..\AppData` tricks are refused. |
| Planner | `deskagent/ai/planner.py` | Asks for a JSON plan as plain text, so it works with Ollama Cloud, which lacks structured output. It pulls the JSON out of code fences or surrounding prose, validates it with Pydantic and against the tool schemas, and sends the errors back for up to 2 repairs before giving up honestly. File and screen content is wrapped in `<untrusted_data>` and the AI is told never to follow instructions found there. |
| Engine | `deskagent/orchestration/engine.py` | Background worker: queued → planning → running → each step: run → **verify** → checkpoint → AI summary → completed. A failed check fails the task, and later steps never run. Steps whose risk needs approval are refused **before anything runs** until the approval workflow exists. Cancel stops at the next safe point, even mid-wait. One bad task never stops the engine. |
| Chat page | `deskagent/app/pages/chat.py` | Type an instruction (Ctrl+Enter); watch the planning, the plan, ✓/✗ per step and the final answer; a Stop button. Engine events are carried safely onto the UI thread. |
| Local API | `deskagent/api/server.py` | FastAPI on **127.0.0.1 only** (fixed). Bearer token in Credential Manager, compared in constant time; failed attempts are audited. `GET /health`, `POST /tasks`, `GET /tasks`, `GET /tasks/{id}`, `POST /tasks/{id}/cancel`. Off by default; switched on in Settings → General. |
| CLI | `deskagent/cli.py` | `test-ai`, `ask "instruction"`. |
| Other | | The dashboard shows whether the engine is running or idle and which task it's on; the task manager cancels through the engine; new setting `DESKAGENT_WORKSPACE_DIR`. |

## Tests

209 tests (1 of them runs only on Windows). New in this phase: adapter request/reply shapes for every provider type, using fake HTTP servers; error classification; retry and no-retry rules; tool behaviour and refusals; file-access escapes; JSON extraction; plan repair and give-up; full task runs (read → summarise, reply-only, write a file, a failed step, access refused, no provider, approval-level step refused before running, cancel mid-step, the background queue); the local API's authentication and endpoints; a real server bound to 127.0.0.1; the chat page; the Test connection button; the local-API switch and token; the engine status on the dashboard; and the CLI.

A test caught one real problem: tests were writing into the real `Documents\DeskAgent` folder. All tests now use temporary folders only.

**Verified here:** 208 passed and 1 Windows-only test skipped, with warnings treated as errors; lint clean; Chat and Settings pages checked visually. **Not verified here:** a live call to Ollama Cloud or OpenRouter, since this environment has no key or internet access to them. `python -m deskagent test-ai` on your PC is that check.

## Known limits (by plan)

- When a step fails, the task fails with the reason. Automatic re-planning and recovery arrive with Phase 10.
- No approval prompts yet. Instead, nothing that needs approval can run at all.
- Office files (xlsx/docx/pdf) can't be read yet (Phase 6); desktop control comes in Phase 4.

## Next: Phase 4 — Windows computer control

Opening and switching apps, window management, UI Automation, mouse and keyboard under the desktop lock, screenshots, OCR and checking for changes, with tests on Notepad and Explorer.

## Update 3.1–3.2 (after testing on Windows)

- **3.1:** a bare API key is required. Pasted commands, URLs, spaces and line breaks are refused when saving, and a bad key that is already saved gives a clear error instead of a confusing network error.
- **3.2 — Detect from key:** paste a key and click **Detect**. DeskAgent recognises the service from the key's prefix (`sk-or-` OpenRouter, `AIza` Gemini, `sk-ant-` Anthropic, `sk-` OpenAI), fills in the type and base URL, asks that service which models the key can use (only chat models are shown), and pre-selects a fast, stable one (e.g. `gemini-flash-latest`), which you can change from the list. Ollama Cloud keys have no recognisable prefix, so you choose the Ollama Cloud preset first and Detect then lists its models (`/v1/models`, falling back to `/api/tags`). The key is only ever sent to the service it belongs to. It's never tried against other services.
- The Base URL box is greyed out for services with fixed addresses (Gemini, Anthropic, OpenAI), and a saved key that isn't valid now shows in red.
- Tests: 235 (234 pass here, plus 1 Windows-only).
- **3.3 — Paste example code:** Settings → AI providers → **Paste example code…** accepts the curl example from Google AI Studio, OpenAI, OpenRouter, Anthropic or Ollama, written for bash, cmd or PowerShell. DeskAgent pulls out the key, model and address, saves the provider as the default (updating an existing one rather than duplicating it), and runs Test connection automatically. If the example has no model, it first looks up the available models. If it only has a placeholder such as `$GEMINI_API_KEY`, it asks for the key and saves nothing. A command pasted straight into the API key box is imported the same way. Parsing happens locally, and the text is never stored or logged.
- Newer Google keys starting with `AQ.` are recognised as Gemini and are masked in logs.
- A busy service (429/5xx) is now retried 4 times, waiting 3, 8 and 15 seconds, before the task fails.
- Tests: 256 (255 pass here, plus 1 Windows-only).
