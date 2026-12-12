"""desktop.send_email (5.0): send an email from Gmail in your browser, on screen, after you say yes.

The approval request names the recipients, the subject and the start of the text. Only after your yes is Gmail's
compose page opened (its address typed into your browser, so you see it) and sent with Ctrl+Enter. You must be
signed in to Gmail in that browser. Attachments are not supported yet: send the file from Telegram (/files N) or
attach it yourself.
"""

from __future__ import annotations

import re
from urllib.parse import quote

from pydantic import Field

from deskagent.core.errors import ApprovalRequired, EnvironmentProblem, PermissionDenied
from deskagent.tools.base import Tool, ToolArgs, ToolContext, ToolResult
from deskagent.tools.desktop import _control, _desktop, _human

ADDRESS = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
MAX_BODY = 1500
COMPOSE = "https://mail.google.com/mail/?view=cm&fs=1"


class SendEmailArgs(ToolArgs):
    to: list[str] = Field(min_length=1, max_length=10, description="Recipients' email addresses")
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=MAX_BODY, description="Plain text, up to 1,500 characters")
    cc: list[str] = Field(default_factory=list, max_length=10)


def compose_url(args: SendEmailArgs) -> str:
    parts = [COMPOSE, f"to={quote(','.join(args.to), safe='@,')}", f"su={quote(args.subject, safe='')}",
             f"body={quote(args.body, safe='')}"]
    if args.cc:
        parts.append(f"cc={quote(','.join(args.cc), safe='@,')}")
    return "&".join(parts)


class SendEmail(Tool):
    name = "desktop.send_email"
    risk = "write"  # it asks for your yes itself, showing who it goes to and what it says, before anything happens
    description = ("Send an email from Gmail in the user's browser (signed in already), on screen, after the user "
                   "approves. Plain text only, no attachments.")
    Args = SendEmailArgs

    def run(self, args: SendEmailArgs, ctx: ToolContext) -> ToolResult:
        bad = [a for a in [*args.to, *args.cc] if not ADDRESS.match(a.strip())]
        if bad:
            raise PermissionDenied(f"Not an email address: {', '.join(bad)}")
        if not ctx.approved:
            raise ApprovalRequired(
                f"Sending an email to {', '.join(args.to)} needs your approval.", action_type="external",
                summary=f"Send an email from Gmail to {', '.join(args.to)}"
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
            if "sign in" in window.title.lower() or "accounts.google" in window.title.lower():
                raise EnvironmentProblem("Gmail asked to sign in. Sign in to Gmail in this browser once, then ask "
                                         "again. Nothing was sent.")
            press_into(ctx, window, ["ctrl", "enter"])  # Gmail's Send
            ctx.token.sleep(4.0)
        after = next((w for w in _desktop(ctx).list_windows() if w.handle == browser.handle), browser)
        still_composing = "compose" in after.title.lower()
        text = (f"Pressed Send in Gmail for “{args.subject}” to {', '.join(args.to)}. "
                + ("The compose page is still open: look at the screen (it may need a click on Send)."
                   if still_composing else "Gmail moved on from the compose page (sent). Check the Sent folder "
                                           "with desktop.look if needed."))
        return ToolResult(not still_composing, text, {"handle": browser.handle, "to": args.to})
