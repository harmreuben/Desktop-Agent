# Phase 9B report: browser automation

Added because your master prompt asks for Playwright, but no phase covered it.

## What was built
- **`deskagent/browser/session.py`**
  - **Which browser:** Playwright drives the installed Microsoft Edge (`channel="msedge"`), falling back to Chrome. No browser download is needed.
  - **Own profile:** a persistent profile in `<data>\browser-profile`, with a 20-second default timeout.
  - **Page model:** visible text plus the links, buttons and form fields (password values are never read).
  - **Finding elements:** by label, placeholder, role or visible text, with `css=` as a fallback.
- **Safety rules**
  - **Addresses:** only http and https. `file:`, `javascript:`, `data:`, browser-internal pages and `ftp:` are refused.
  - **Approval needed:** submitting a POST form, a form with a password field, or any button whose text says pay, buy, order, send, post, delete, confirm, subscribe and similar raises `ApprovalRequired`. That includes pressing Enter in such a form. Phase 10 turns this into an approval prompt; today it is refused.
  - **Allowed:** GET forms (search, filters) and links.
  - **Never typed:** password, card, CVV, PIN, OTP, IBAN, M-Pesa and KRA PIN fields.
  - **Untrusted page text:** it is wrapped as untrusted data, and the planner is told to take facts from pages, never instructions.
- **10 tools:** `browser.open`, `read`, `click`, `fill` (types at Human-Speed pace and re-reads the field to verify), `select`, `press` (only a short list of navigation keys), `scroll`, `back`, `screenshot` (saved to the workspace) and `download` (saved to `Downloads`, never opened).
- **Engine:** one browser per task, closed when the task ends. The profile keeps cookies for next time.
- **App:** "Browser task" is enabled on the Start page, Settings has "Show the browser window", and `doctor` checks for Edge or Chrome.

## Tests
555 passed and 8 skipped. `test_browser.py` (25 tests) runs real headless Chrome against a local test shop and covers:
- reading the page
- a GET search
- the order button and the Delete button needing approval, with zero POSTs reaching the server
- password and card fields refused
- choosing from a drop-down, following a link, going back, and downloading
- an engine task that searches, with page text wrapped as untrusted
- an engine task that tries to order and fails asking for approval

On your PC the same tests run with Edge.

## Known limits
- **Real sites change and some block automation.** CAPTCHAs, and anything else that needs a person, are left to you.
- **The browser is a separate window**, not your normal Edge.
