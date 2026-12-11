"""A Playwright browser session with DeskAgent's safety rules.

* Uses the browser already installed: Microsoft Edge on Windows (then Chrome). No download needed.
* Uses its OWN profile folder (in DeskAgent's data folder), so it is not signed in to your accounts
  unless you sign in there yourself.
* Only http(s) pages. file:, javascript:, data: and browser-internal pages are refused.
* Reading, searching and navigating are allowed. Anything that sends or changes something on a
  website needs your approval: submitting a POST form, buttons like Pay / Send / Delete / Order /
  Confirm / Post, pressing Enter in such a form.
* It never types into password, card, CVV, PIN or one-time-code fields.
"""

from __future__ import annotations

import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from deskagent.core.errors import ApprovalRequired, EnvironmentProblem, PermissionDenied

DEFAULT_TIMEOUT_MS = 20_000
MAX_TEXT = 8_000
DANGER_WORDS = re.compile(
    r"\b(pay|payment|buy|purchase|checkout|check out|place order|order now|confirm|submit|send|delete|remove|"
    r"transfer|withdraw|donate|subscribe|unsubscribe|publish|post|tweet|sign up|register|book now|reserve|"
    r"apply|accept|agree|authori[sz]e|approve|deactivate|close account|cancel subscription)\b", re.IGNORECASE)
SENSITIVE_FIELD = re.compile(
    r"(pass(word)?|passwd|pwd|card|cc-?(num|number|csc|exp)|cvv|cvc|security.?code|iban|account.?number|"
    r"routing|swift|pin\b|otp|one.?time|2fa|mfa|verification.?code|ssn|national.?id|id.?number|kra.?pin|"
    r"mpesa|m-pesa)", re.IGNORECASE)
# Where approvals are answered: the agent's browser must never open these.
BLOCKED_HOSTS = ("web.telegram.org", "webk.telegram.org", "webz.telegram.org", "t.me", "telegram.me")
BLOCKED_SCHEMES = {"file", "javascript", "data", "chrome", "edge", "about", "view-source", "blob", "ftp"}

INSPECT_JS = """
() => {
  const vis = el => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const label = el => (el.getAttribute('aria-label') || (el.labels && el.labels[0] && el.labels[0].innerText) ||
    el.getAttribute('placeholder') || el.getAttribute('title') || el.getAttribute('name') ||
    el.innerText || el.value || '').trim().replace(/\\s+/g, ' ').slice(0, 80);
  const out = {links: [], buttons: [], fields: []};
  for (const el of document.querySelectorAll('a[href]')) if (vis(el) && out.links.length < 40)
    out.links.push({text: label(el), href: el.href});
  for (const el of document.querySelectorAll('button, input[type=submit], input[type=button], [role=button]'))
    if (vis(el) && out.buttons.length < 30) out.buttons.push({text: label(el)});
  for (const el of document.querySelectorAll('input:not([type=hidden]):not([type=submit]):not([type=button]), select, textarea'))
    if (vis(el) && out.fields.length < 40) out.fields.push({label: label(el), type: el.type || el.tagName.toLowerCase(),
      value: el.type === 'password' ? '' : (el.value || '').slice(0, 60)});
  return out;
}
"""

ELEMENT_JS = """
el => {
  const form = el.form || el.closest('form');
  const t = (el.getAttribute('type') || '').toLowerCase();
  const tag = el.tagName.toLowerCase();
  return {tag, type: t, text: (el.innerText || el.value || el.getAttribute('aria-label') || '').trim().slice(0, 120),
          name: el.getAttribute('name') || '', id: el.id || '', autocomplete: el.getAttribute('autocomplete') || '',
          placeholder: el.getAttribute('placeholder') || '', label: (el.labels && el.labels[0] ? el.labels[0].innerText : ''),
          href: el.href || '', inForm: !!form,
          formMethod: form ? (form.getAttribute('method') || 'get').toLowerCase() : '',
          formHasPassword: form ? !!form.querySelector('input[type=password]') : false,
          submits: !!form && ((tag === 'button' && (t === '' || t === 'submit')) || (tag === 'input' && (t === 'submit' || t === 'image')))};
}
"""


def check_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        raise PermissionDenied("Give a web address.")
    if "://" not in url and url.split(":", 1)[0].lower() not in BLOCKED_SCHEMES:
        local = url.startswith(("localhost", "127.0.0.1"))
        url = ("http://" if local else "https://") + url
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    if scheme in BLOCKED_SCHEMES or scheme not in ("http", "https"):
        raise PermissionDenied(f"Only http and https web pages can be opened (not {scheme}:).")
    host = (parsed.hostname or "").lower()
    if any(host == h or host.endswith("." + h) for h in BLOCKED_HOSTS):
        raise PermissionDenied("DeskAgent's browser does not open Telegram, where you answer its approval "
                               "requests.")
    port = parsed.port
    if host in ("127.0.0.1", "localhost", "::1") and port == 8765:
        raise PermissionDenied("DeskAgent's browser does not open DeskAgent's own local API.")
    return url


def is_sensitive(info: dict) -> bool:
    if info.get("type") == "password":
        return True
    text = " ".join(str(info.get(k, "")) for k in ("name", "id", "autocomplete", "placeholder", "label"))
    return bool(SENSITIVE_FIELD.search(text)) or info.get("autocomplete", "").startswith("cc-")


def needs_approval(info: dict) -> str | None:
    """Why clicking this element needs approval, or None when it is safe.

    Links only navigate, so they are allowed (the form behind them is checked when it is submitted).
    A form that only fetches a page (method GET, e.g. a search box) may be submitted.
    """
    label = info.get("text") or info.get("name") or "this button"
    words = DANGER_WORDS.search(f"{info.get('text', '')} {info.get('name', '')}")
    if info.get("submits"):
        if info.get("formMethod") == "post" or info.get("formHasPassword"):
            return "it submits a form that sends information to the website"
        return f"the button says “{label}”" if words else None
    if info.get("tag") == "a":
        return None
    return f"it says “{label}”" if words else None


@dataclass
class BrowserOptions:
    profile_dir: Path
    downloads_dir: Path
    headless: bool = False
    channel: str | None = None          # msedge | chrome | None (automatic)
    executable: str | None = None
    timeout_ms: int = DEFAULT_TIMEOUT_MS


class BrowserSession:
    def __init__(self, options: BrowserOptions) -> None:
        self.options = options
        self._pw = None
        self._context = None
        self._page = None
        self.description = ""

    # ── life cycle ──
    def _launch_candidates(self) -> list[dict]:
        if self.options.executable:
            return [{"executable_path": self.options.executable}]
        if self.options.channel:
            return [{"channel": self.options.channel}]
        if sys.platform == "win32":
            return [{"channel": "msedge"}, {"channel": "chrome"}]
        found = [p for p in (shutil.which("google-chrome"), shutil.which("chromium"), shutil.which("chromium-browser"),
                             shutil.which("microsoft-edge")) if p]
        return [{"executable_path": p} for p in found] + [{"channel": "chrome"}]

    def start(self) -> None:
        if self._page is not None:
            return
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise EnvironmentProblem("Browser automation needs the 'playwright' package. Run setup again.") from None
        self.options.profile_dir.mkdir(parents=True, exist_ok=True)
        self._pw = sync_playwright().start()
        problems = []
        for launch in self._launch_candidates():
            try:
                self._context = self._pw.chromium.launch_persistent_context(
                    str(self.options.profile_dir), headless=self.options.headless, accept_downloads=True,
                    viewport={"width": 1280, "height": 820}, **launch)
                self.description = launch.get("channel") or Path(launch.get("executable_path", "")).name
                break
            except Exception as exc:  # noqa: BLE001  - try the next browser
                problems.append(f"{launch}: {str(exc).splitlines()[0][:160]}")
        if self._context is None:
            self._pw.stop()
            self._pw = None
            raise EnvironmentProblem("No browser could be started (Microsoft Edge or Google Chrome is needed). "
                                     + "; ".join(problems))
        self._context.set_default_timeout(self.options.timeout_ms)
        self._page = self._context.pages[0] if self._context.pages else self._context.new_page()

    @property
    def page(self):
        self.start()
        return self._page

    def close(self) -> None:
        try:
            if self._context is not None:
                self._context.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            if self._pw is not None:
                self._pw.stop()
        except Exception:  # noqa: BLE001
            pass
        self._pw = self._context = self._page = None

    @property
    def open(self) -> bool:
        return self._page is not None

    # ── reading ──
    def goto(self, url: str) -> str:
        url = check_url(url)
        response = self.page.goto(url, wait_until="domcontentloaded")
        status = response.status if response is not None else 0
        return f"Opened {self.page.url} (HTTP {status}). Title: {self.page.title()}"

    def read(self, max_chars: int = MAX_TEXT) -> dict:
        page = self.page
        try:
            text = page.inner_text("body", timeout=5000)
        except Exception:  # noqa: BLE001
            text = ""
        text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
        elements = page.evaluate(INSPECT_JS)
        return {"url": page.url, "title": page.title(), "text": text[:max_chars],
                "truncated": len(text) > max_chars, **elements}

    # ── finding elements ──
    def locate(self, target: str, role: str | None = None, nth: int | None = None):
        page = self.page
        target = (target or "").strip()
        if not target:
            raise PermissionDenied("Say which element: its visible text, label or placeholder.")
        if target.startswith("css="):
            candidates = [page.locator(target[4:])]
        elif role:
            candidates = [page.get_by_role(role, name=target)]
        else:
            candidates = [page.get_by_label(target), page.get_by_placeholder(target),
                          page.get_by_role("button", name=target), page.get_by_role("link", name=target),
                          page.get_by_role("textbox", name=target), page.get_by_text(target, exact=True),
                          page.get_by_text(target)]
        for locator in candidates:
            try:
                count = locator.count()
            except Exception:  # noqa: BLE001
                continue
            if count == 0:
                continue
            visible = [i for i in range(count) if locator.nth(i).is_visible()]
            if not visible:
                continue
            if nth is not None:
                if nth >= len(visible):
                    raise PermissionDenied(f"There are only {len(visible)} matches for “{target}”.")
                return locator.nth(visible[nth]), len(visible)
            return locator.nth(visible[0]), len(visible)
        raise PermissionDenied(f"Nothing visible matches “{target}” on this page. Read the page again and use the "
                               "exact text of a link, button or field.")

    def info(self, locator) -> dict:
        return locator.evaluate(ELEMENT_JS)

    # ── acting ──
    def click(self, target: str, role: str | None = None, nth: int | None = None, *, approved: bool = False) -> str:
        locator, matches = self.locate(target, role, nth)
        info = self.info(locator)
        reason = needs_approval(info)
        if reason and not approved:
            raise ApprovalRequired(f"Clicking “{info.get('text') or target}” needs your approval because {reason}.",
                                   action_type="financial" if re.search(r"pay|buy|purchase|order|checkout|transfer|"
                                                                        r"donate|withdraw", info.get("text", ""), re.I)
                                   else "external",
                                   summary=f"Click “{info.get('text') or target}” on {self.page.url}",
                                   details={"url": self.page.url, "element": info})
        before = self.page.url
        locator.click()
        try:
            self.page.wait_for_load_state("domcontentloaded", timeout=5000)
        except Exception:  # noqa: BLE001
            pass
        moved = f" Now at {self.page.url}." if self.page.url != before else ""
        many = f" ({matches} matches; used the first)" if matches > 1 and nth is None else ""
        return f"Clicked “{info.get('text') or target}”{many}.{moved}"

    def fill(self, target: str, text: str, nth: int | None = None, delay_ms: int = 0) -> str:
        locator, _ = self.locate(target, None, nth)
        info = self.info(locator)
        if is_sensitive(info):
            raise PermissionDenied(f"“{info.get('label') or info.get('name') or target}” looks like a password, "
                                   "card, PIN or code field. DeskAgent never types those; fill it in yourself.")
        if info.get("tag") not in ("input", "textarea") and not locator.evaluate("e => e.isContentEditable"):
            raise PermissionDenied(f"“{target}” is not a text field.")
        locator.fill("")
        if delay_ms:
            locator.press_sequentially(text, delay=delay_ms)
        else:
            locator.fill(text)
        return f"Typed into “{info.get('label') or info.get('placeholder') or info.get('name') or target}”."

    def select(self, target: str, option: str) -> str:
        locator, _ = self.locate(target)
        info = self.info(locator)
        if info.get("tag") != "select":
            raise PermissionDenied(f"“{target}” is not a drop-down list.")
        chosen = locator.select_option(label=option) if option else []
        return f"Selected “{option}” in “{info.get('label') or info.get('name') or target}” ({chosen})."

    def press(self, key: str, target: str | None = None, *, approved: bool = False) -> str:
        allowed = {"Enter", "Tab", "Escape", "ArrowDown", "ArrowUp", "ArrowLeft", "ArrowRight", "PageDown",
                   "PageUp", "Home", "End", "Space"}
        if key not in allowed:
            raise PermissionDenied(f"Only these keys are allowed in the browser: {', '.join(sorted(allowed))}.")
        if target:
            locator, _ = self.locate(target)
            info = self.info(locator)
            if key == "Enter" and info.get("inForm") and not approved and (
                    info.get("formMethod") == "post" or info.get("formHasPassword")):
                raise ApprovalRequired("Pressing Enter here submits a form that sends information to the website; "
                                       "that needs your approval.", summary=f"Submit a form on {self.page.url}",
                                       details={"url": self.page.url, "element": info})
            locator.press(key)
        else:
            if key == "Enter" and not approved:
                focused = self.page.evaluate("() => { const e = document.activeElement; return e && (e.form || "
                                             "e.closest && e.closest('form')) ? ((e.form || e.closest('form'))"
                                             ".getAttribute('method') || 'get').toLowerCase() : ''; }")
                if focused == "post":
                    raise ApprovalRequired("Pressing Enter here submits a form; that needs your approval.",
                                           summary=f"Submit a form on {self.page.url}")
            self.page.keyboard.press(key)
        try:
            self.page.wait_for_load_state("domcontentloaded", timeout=5000)
        except Exception:  # noqa: BLE001
            pass
        return f"Pressed {key}. Now at {self.page.url}."

    def scroll(self, direction: str = "down") -> str:
        amount = {"down": 700, "up": -700}.get(direction, 700)
        self.page.mouse.wheel(0, amount)
        return f"Scrolled {direction}."

    def back(self) -> str:
        self.page.go_back(wait_until="domcontentloaded")
        return f"Went back to {self.page.url}."

    def screenshot(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.page.screenshot(path=str(path), full_page=False)
        return path

    def download(self, target: str, folder: Path) -> Path:
        locator, _ = self.locate(target)
        with self.page.expect_download(timeout=60_000) as waiting:
            locator.click()
        download = waiting.value
        folder.mkdir(parents=True, exist_ok=True)
        name = re.sub(r"[^\w.\- ()]+", "_", download.suggested_filename or "download").strip(" .") or "download"
        dest = folder / name
        n = 1
        while dest.exists():
            dest = folder / f"{Path(name).stem} ({n}){Path(name).suffix}"
            n += 1
        download.save_as(str(dest))
        return dest


class BrowserManager:
    """One browser per task, opened when the first browser tool runs and closed when the task ends.

    Playwright must be used from the thread that opened it; the engine runs a whole task on one thread.
    """

    HEADLESS_KEY = "browser.headless"
    CHANNEL_KEY = "browser.channel"

    def __init__(self, ctx, *, options: BrowserOptions | None = None) -> None:
        self.ctx = ctx
        self._options = options
        self._session: BrowserSession | None = None

    def options(self) -> BrowserOptions:
        if self._options is not None:
            return self._options
        data = self.ctx.settings.resolved_data_dir
        prefs = self.ctx.preferences
        return BrowserOptions(profile_dir=data / "browser-profile",
                              downloads_dir=self.ctx.settings.resolved_workspace_dir / "Downloads",
                              headless=bool(prefs.get(self.HEADLESS_KEY, False)),
                              channel=prefs.get(self.CHANNEL_KEY, None) or None)

    def get(self) -> BrowserSession:
        if self._session is None:
            self._session = BrowserSession(self.options())
        self._session.start()
        return self._session

    @property
    def active(self) -> BrowserSession | None:
        return self._session if self._session is not None and self._session.open else None

    def close(self) -> None:
        if self._session is not None:
            self._session.close()
            self._session = None
