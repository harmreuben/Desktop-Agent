"""desktop.send_email (5.0): send an email from Gmail in your browser, on screen, after you say yes.

The approval request names the recipients, the subject and the start of the text. Only after your yes is Gmail's
compose page opened (its address typed into your browser, so you see it) and sent with Ctrl+Enter. You must be
signed in to Gmail in that browser. Attachments are not supported yet: send the file from Telegram (/files N) or
attach it yourself.
"""

from __future__ import annotations

import re
from typing import Literal
from urllib.parse import quote

from pydantic import Field

from deskagent.core.errors import ApprovalRequired, EnvironmentProblem, PermissionDenied
from deskagent.tools.base import Tool, ToolArgs, ToolContext, ToolResult
from deskagent.tools.desktop import _control, _desktop, _human

MAIL_NAMES = {"gmail": "Gmail", "outlook": "Outlook", "outlook-work": "Outlook (work)"}
ADDRESS = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
MAX_BODY = 1500
COMPOSE = "https://mail.google.com/mail/?view=cm&fs=1"


class SendEmailArgs(ToolArgs):
    to: list[str] = Field(min_length=1, max_length=10, description="Recipients' email addresses")
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=MAX_BODY, description="Plain text, up to 1,500 characters")
    cc: list[str] = Field(default_factory=list, max_length=10)
    service: Literal["gmail", "outlook", "outlook-work"] = Field(
        "gmail", description="gmail (default), outlook (outlook.com / hotmail) or outlook-work (Microsoft 365)")


OUTLOOK = {"outlook": "https://outlook.live.com/mail/0/deeplink/compose",
           "outlook-work": "https://outlook.office.com/mail/deeplink/compose"}


def compose_url(args: SendEmailArgs) -> str:
    if args.service in OUTLOOK:  # 8.0: Outlook on the web takes the same kind of address
        parts = [f"{OUTLOOK[args.service]}?to={quote(','.join(args.to), safe='@,')}",
                 f"subject={quote(args.subject, safe='')}", f"body={quote(args.body, safe='')}"]
        if args.cc:
            parts.append(f"cc={quote(','.join(args.cc), safe='@,')}")
        return "&".join(parts)
    parts = [COMPOSE, f"to={quote(','.join(args.to), safe='@,')}", f"su={quote(args.subject, safe='')}",
             f"body={quote(args.body, safe='')}"]
    if args.cc:
        parts.append(f"cc={quote(','.join(args.cc), safe='@,')}")
    return "&".join(parts)


class SendEmail(Tool):
    name = "desktop.send_email"
    risk = "write"  # it asks for your yes itself, showing who it goes to and what it says, before anything happens
    description = ("Send an email from Gmail or Outlook on the web in the user's browser (signed in already), on "
                   "screen, after the user approves. Plain text only, no attachments.")
    Args = SendEmailArgs

    def run(self, args: SendEmailArgs, ctx: ToolContext) -> ToolResult:
        bad = [a for a in [*args.to, *args.cc] if not ADDRESS.match(a.strip())]
        if bad:
            raise PermissionDenied(f"Not an email address: {', '.join(bad)}")
        if not ctx.approved:
            raise ApprovalRequired(
                f"Sending an email to {', '.join(args.to)} needs your approval.", action_type="external",
                summary=f"Send an email from {MAIL_NAMES[args.service]} to {', '.join(args.to)}"
                        + (f" (cc {', '.join(args.cc)})" if args.cc else "")
                        + f" — subject “{args.subject}”: {args.body[:300]}",
                details={"to": args.to, "cc": args.cc, "subject": args.subject, "body": args.body[:1500]})
        if not ctx.visible_pointer or ctx.desktop is None:
            raise EnvironmentProblem("Email is sent on screen, in Gmail in your browser; Screen mode is needed.")
        from deskagent.tools.visible_open import open_web_page, press_into

        browser = open_web_page(ctx, compose_url(args))
        with _control(ctx):
            human = _human(ctx, browser.process)
            ctx.token.sleep(4.0)  # Gmail builds the compose page
            human.settle(browser.rect)
            window = next((w for w in _desktop(ctx).list_windows() if w.handle == browser.handle), browser)
            if "sign in" in window.title.lower() or "accounts.google" in window.title.lower() \
                    or "login.live" in window.title.lower():
                raise EnvironmentProblem(f"{MAIL_NAMES[args.service]} asked to sign in. Sign in once in this browser, "
                                         "then ask again. Nothing was sent.")
            press_into(ctx, window, ["ctrl", "enter"])  # Send, in Gmail and in Outlook on the web
            ctx.token.sleep(4.0)
        after = next((w for w in _desktop(ctx).list_windows() if w.handle == browser.handle), browser)
        if args.service != "gmail":
            return ToolResult(True, f"Pressed Send in {MAIL_NAMES[args.service]} for “{args.subject}” to "
                                    f"{', '.join(args.to)}. Check the Sent folder with desktop.look if needed.",
                              {"handle": browser.handle, "to": args.to})
        still_composing = "compose" in after.title.lower()
        text = (f"Pressed Send in Gmail for “{args.subject}” to {', '.join(args.to)}. "
                + ("The compose page is still open: look at the screen (it may need a click on Send)."
                   if still_composing else "Gmail moved on from the compose page (sent). Check the Sent folder "
                                           "with desktop.look if needed."))
        return ToolResult(not still_composing, text, {"handle": browser.handle, "to": args.to})


# ───────────── WhatsApp (8.0) ─────────────
PHONE = re.compile(r"^\+?\d{9,15}$")
WHATSAPP_SEND = "https://web.whatsapp.com/send"


class SendWhatsAppArgs(ToolArgs):
    phone: str = Field(description="The person's number in international form, e.g. +254712345678")
    text: str = Field(min_length=1, max_length=MAX_BODY, description="The message, plain text")


def whatsapp_url(args: SendWhatsAppArgs) -> str:
    digits = re.sub(r"\D", "", args.phone)
    return f"{WHATSAPP_SEND}?phone={digits}&text={quote(args.text, safe='')}"


class SendWhatsApp(Tool):
    name = "desktop.send_whatsapp"
    risk = "write"  # it asks for your yes itself, showing the number and the message, before anything happens
    description = ("Send a WhatsApp message from WhatsApp Web in the user's browser (linked already), on screen, "
                   "after the user approves. One person, plain text, no files.")
    Args = SendWhatsAppArgs

    def run(self, args: SendWhatsAppArgs, ctx: ToolContext) -> ToolResult:
        number = args.phone.replace(" ", "").replace("-", "")
        if not PHONE.match(number):
            raise PermissionDenied(f"Not a phone number in international form (e.g. +254712345678): {args.phone}")
        if not ctx.approved:
            raise ApprovalRequired(
                f"Sending a WhatsApp message to {args.phone} needs your approval.", action_type="external",
                summary=f"Send a WhatsApp message to {args.phone}: {args.text[:300]}",
                details={"phone": args.phone, "text": args.text[:1500]})
        if not ctx.visible_pointer or ctx.desktop is None:
            raise EnvironmentProblem("WhatsApp messages are sent on screen, in WhatsApp Web; Screen mode is needed.")
        from deskagent.tools.visible_open import open_web_page, press_into

        browser = open_web_page(ctx, whatsapp_url(args))
        with _control(ctx):
            human = _human(ctx, browser.process)
            ctx.token.sleep(10.0)  # WhatsApp Web loads the chat and puts the text in the message box
            human.settle(browser.rect)
            window = next((w for w in _desktop(ctx).list_windows() if w.handle == browser.handle), browser)
            if "whatsapp" not in window.title.lower():
                raise EnvironmentProblem("WhatsApp Web did not open in the browser. Nothing was sent.")
            from deskagent.computer.ocr import read_lines

            try:
                words = " ".join(line.text for line in read_lines(_desktop(ctx).screenshot(window.rect))).lower()
            except Exception:  # noqa: BLE001 - reading the screen is a check, not a requirement
                words = ""
            if "use whatsapp on your computer" in words or "scan" in words and "qr" in words:
                raise EnvironmentProblem("WhatsApp Web is not linked in this browser (it shows the QR code). Link "
                                         "it once from your phone, then ask again. Nothing was sent.")
            if "invalid" in words and "phone" in words:
                raise EnvironmentProblem(f"WhatsApp says {args.phone} is not on WhatsApp. Nothing was sent.")
            press_into(ctx, window, ["enter"])  # Send
            ctx.token.sleep(3.0)
        return ToolResult(True, f"Pressed Send in WhatsApp Web for the message to {args.phone}. Check the chat with "
                                "desktop.look if needed.", {"handle": browser.handle, "phone": args.phone})
