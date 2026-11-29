"""Email: check the inbox and send to your saved contacts (always read back and confirmed first).

The password is kept in Windows Credential Manager (via keyring), never in a file. Set it with
``python -m proton set-email-password``. For Gmail this must be an App Password.
"""
from __future__ import annotations

import email
import email.header
import email.utils
import imaplib
import logging
import smtplib
from email.message import EmailMessage

from proton.nlu.rules import Intent
from proton.reply import Reply, ask, confirm
from proton.skills.base import skill

log = logging.getLogger("proton.email")
KEYRING_SERVICE = "ProtonVoiceAssistant-email"


def get_password(address: str) -> str | None:
    try:
        import keyring
        return keyring.get_password(KEYRING_SERVICE, address)
    except Exception:
        log.exception("keyring unavailable")
        return None


def set_password(address: str, password: str) -> None:
    import keyring
    keyring.set_password(KEYRING_SERVICE, address, password)


def _decode(value: str | None) -> str:
    if not value:
        return ""
    parts = []
    for text, enc in email.header.decode_header(value):
        parts.append(text.decode(enc or "utf-8", errors="replace") if isinstance(text, bytes) else text)
    return "".join(parts).strip()


def plain_body(msg) -> str:
    """The readable text of an email: its text/plain part (or HTML with tags removed), minus quoted replies."""
    import html
    import re
    part_text, html_text = None, None
    for part in msg.walk() if msg.is_multipart() else [msg]:
        if part.get_content_maintype() != "text" or part.get("Content-Disposition", "").startswith("attachment"):
            continue
        payload = part.get_payload(decode=True) or b""
        text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        if part.get_content_subtype() == "plain" and part_text is None:
            part_text = text
        elif part.get_content_subtype() == "html" and html_text is None:
            html_text = text
    if part_text is None and html_text:
        part_text = html.unescape(re.sub(r"<(script|style).*?</\1>|<[^>]+>", " ", html_text, flags=re.S | re.I))
    text = part_text or ""
    text = re.split(r"\n\s*On .{5,80} wrote:|\n-{2,}\s*Original Message|\n>", text)[0]
    return re.sub(r"\s+", " ", text).strip()


class Mail:
    def __init__(self, settings):
        self.s = settings

    def configured(self) -> bool:
        return bool(self.s.email_address and get_password(self.s.email_address))

    def unread(self, limit: int = 3) -> tuple[int, list[tuple[str, str]]]:
        """(number unread, [(sender name, subject)] for the newest few)."""
        with imaplib.IMAP4_SSL(self.s.imap_server, timeout=15) as imap:
            imap.login(self.s.email_address, get_password(self.s.email_address))
            imap.select("INBOX", readonly=True)
            _, data = imap.search(None, "UNSEEN")
            ids = data[0].split()
            newest = []
            for num in reversed(ids[-limit:]):
                _, msg = imap.fetch(num, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT)])")
                m = email.message_from_bytes(msg[0][1])
                name, addr = email.utils.parseaddr(_decode(m.get("From")))
                newest.append((name or addr.split("@")[0], _decode(m.get("Subject")) or "no subject"))
            return len(ids), newest

    def latest(self) -> tuple[str, str, str] | None:
        """(sender, subject, plain-text body) of the newest unread email (or newest email), without marking it read."""
        with imaplib.IMAP4_SSL(self.s.imap_server, timeout=15) as imap:
            imap.login(self.s.email_address, get_password(self.s.email_address))
            imap.select("INBOX", readonly=True)
            _, data = imap.search(None, "UNSEEN")
            ids = data[0].split()
            if not ids:
                _, data = imap.search(None, "ALL")
                ids = data[0].split()
            if not ids:
                return None
            _, msg = imap.fetch(ids[-1], "(BODY.PEEK[])")
            m = email.message_from_bytes(msg[0][1])
            name, addr = email.utils.parseaddr(_decode(m.get("From")))
            return name or addr, _decode(m.get("Subject")) or "no subject", plain_body(m)

    def send(self, to: str, subject: str, body: str, attachments=()) -> None:
        import mimetypes
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = self.s.email_address, to, subject
        msg.set_content(body)
        for path in attachments:
            ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
            main, sub = ctype.split("/", 1)
            msg.add_attachment(path.read_bytes(), maintype=main, subtype=sub, filename=path.name)
        with smtplib.SMTP(self.s.smtp_server, self.s.smtp_port, timeout=20) as smtp:
            smtp.starttls()
            smtp.login(self.s.email_address, get_password(self.s.email_address))
            smtp.send_message(msg)


NOT_SET_UP = ("Email isn't set up yet. Put your address in Proton's config file, then run "
              "python dash m proton set-email-password.")


@skill("email.check")
def check(s, intent):
    if not s.mail or not s.mail.configured():
        return Reply(NOT_SET_UP)
    try:
        count, newest = s.mail.unread()
    except Exception as exc:
        log.warning("email check failed: %s", exc)
        return Reply("I couldn't reach your mailbox. Check the internet connection and the app password.")
    if not count:
        return Reply("No new email.")
    lines = "; ".join(f"from {who}: {subj}" for who, subj in newest)
    return Reply(f"You have {count} unread email{'s' if count > 1 else ''}. The latest: {lines}.")


@skill("email.read")
def read(s, intent):
    if not s.mail or not s.mail.configured():
        return Reply(NOT_SET_UP)
    try:
        latest = s.mail.latest()
    except Exception as exc:
        log.warning("email read failed: %s", exc)
        return Reply("I couldn't reach your mailbox. Check the internet connection and the app password.")
    if latest is None:
        return Reply("Your inbox is empty.")
    sender, subject, body = latest
    head = f"From {sender}, subject: {subject}."
    if not body:
        return Reply(head + " It has no text.")
    if s.llm is not None and len(body) > 300:
        try:
            summary = s.llm.generate("Summarise this email in two short spoken sentences: what it is about and "
                                     "what, if anything, the reader needs to do. No markdown.", body[:4000],
                                     num_predict=120, timeout=60)
            return Reply(f"{head} {summary}")
        except Exception:
            pass
    short = body if len(body) <= 300 else body[:280].rsplit(" ", 1)[0] + "..."
    return Reply(f"{head} It says: {short}")


@skill("email.send")
def send(s, intent):
    if not s.mail or not s.mail.configured():
        return Reply(NOT_SET_UP)
    to, body = intent.slots.get("to"), intent.slots.get("body")
    contacts = s.settings.contacts
    if not contacts:
        return Reply("You don't have any email contacts saved yet. Add them under email contacts in the config file.")
    if not to:
        return ask("Who should I send it to?",
                   lambda raw, norm: send(s, Intent("email.send", {"to": norm.removeprefix("to ").strip(), "body": body})))
    address = contacts.get(to) or next((a for name, a in contacts.items() if to in name or name in to), None)
    if not address:
        return Reply(f"{to.capitalize()} isn't in your email contacts. Your contacts are {', '.join(contacts)}.")
    if not body:
        return ask("What should it say?",
                   lambda raw, norm: send(s, Intent("email.send", {"to": to, "body": raw.strip()})))
    subject = body if len(body) < 60 else body[:57].rsplit(" ", 1)[0] + "..."

    def do():
        try:
            s.mail.send(address, subject[:1].upper() + subject[1:], body[:1].upper() + body[1:])
        except Exception as exc:
            log.warning("email send failed: %s", exc)
            return Reply("Sending failed. Check the internet connection and the app password.")
        return Reply(f"Sent to {to}.")
    return confirm(f"Send this to {to}: {body}. Should I send it?", do, on_no="Okay, I didn't send it.")
