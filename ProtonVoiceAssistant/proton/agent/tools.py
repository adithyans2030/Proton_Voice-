"""The agent's toolbox: what the model may do, described so it can choose, with a risk level for each.

risk "read"   - only looks things up; runs freely
risk "write"  - creates something small and reversible (a note, a reminder, a document); runs freely
risk "danger" - affects other people or can't be undone (sending email); runs only after a spoken "yes"

Not in the toolbox on purpose: shutting down, deleting, running code or shell commands, typing.
Tool results are plain text for the model; anything read from files, email or the web is untrusted.
"""
from __future__ import annotations

import re
import urllib.parse
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

import requests

from proton.nlu.rules import Intent
from proton.skills.base import REGISTRY

MAX_RESULT = 4000           # characters of any tool result passed back to the model
READABLE = {".txt", ".md", ".csv", ".json", ".py", ".js", ".html", ".htm", ".log", ".pdf", ".docx", ".xml", ".ini"}


@dataclass
class Tool:
    name: str
    description: str
    params: dict                       # {name: (json type, description, required)}
    risk: str                          # read | write | danger
    run: Callable[[object, dict], str]  # (skills, args) -> result text
    progress: str = ""                 # spoken while it runs, e.g. "Searching your files."
    describe: Callable[[dict], str] | None = None   # danger tools: what exactly will happen, for the confirmation

    def schema(self) -> dict:
        return {"type": "function", "function": {
            "name": self.name, "description": self.description,
            "parameters": {"type": "object",
                           "properties": {k: {"type": t, "description": d} for k, (t, d, _) in self.params.items()},
                           "required": [k for k, (_, _, req) in self.params.items() if req]}}}

    def validate(self, args: dict) -> str | None:
        """An error message for the model, or None if the arguments are usable."""
        if not isinstance(args, dict):
            return "arguments must be an object"
        for k, (t, _, req) in self.params.items():
            if req and (k not in args or args[k] in (None, "")):
                return f"missing required argument '{k}'"
            if k in args and t == "string" and not isinstance(args[k], str):
                args[k] = str(args[k])
        unknown = set(args) - set(self.params)
        for k in unknown:
            args.pop(k)
        return None


def _skill(s, name: str, slots: dict) -> str:
    reply = REGISTRY[name](s, Intent(name, dict(slots)))
    if reply.pending is not None:      # the skill wanted to ask something: tell the model what was missing
        return f"Could not complete: {reply.text}"
    return reply.text or "Done."


def _clip(text: str, limit: int = MAX_RESULT) -> str:
    return text if len(text) <= limit else text[:limit] + f"\n[... cut, {len(text) - limit} more characters]"


# ── read tools ───────────────────────────────────────────────────────────────

def _time(s, a):
    return s.now().strftime("It is %A %d %B %Y, %I:%M %p.")


def _weather(s, a):
    return _skill(s, "weather.get", {"place": a.get("place") or None, "day": a.get("day") or "today"})


DOC_EXT = {".pdf", ".docx", ".doc", ".txt", ".md", ".pptx", ".xlsx", ".csv", ".odt", ".rtf"}


def _search_files(s, a):
    hits = s.pc.find_files(a["query"], a.get("kind") or "file", limit=12)
    if not a.get("kind"):    # documents before code and other files: "the report" means report.pdf, not report.py
        hits = sorted(hits, key=lambda p: p.suffix.lower() not in DOC_EXT)
    hits = hits[:8]
    s.state["agent_files"] = hits
    if not hits:
        return "No matching files found in Documents, Desktop, Downloads, Pictures, Music or Videos."
    lines = []
    for p in hits:
        try:
            when = datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        except OSError:
            when = "?"
        lines.append(f"{p}  (modified {when})")
    return "\n".join(lines)


def read_text(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        return "\n".join((page.extract_text() or "") for page in reader.pages[:30])
    if ext == ".docx":
        import docx
        return "\n".join(p.text for p in docx.Document(str(path)).paragraphs)
    return path.read_text(encoding="utf-8", errors="replace")


def resolve_user_file(s, raw_path: str, readable: bool = True) -> tuple[Path | None, str | None]:
    """(path, None) for an existing file inside the user's folder, else (None, reason for the model).
    Accepts a search-result line with its date, or just a file name from the last search."""
    raw = re.sub(r"\s+\(modified [^)]*\)\s*$", "", raw_path.strip()).strip().strip('"')   # date pasted along
    path = Path(raw)
    if not path.is_absolute() or not path.exists():   # just a name: take it from the last search
        for hit in s.state.get("agent_files", []):
            if hit.name.lower() == path.name.lower() or hit.stem.lower() == path.stem.lower():
                path = hit
                break
    home = Path.home().resolve()
    try:
        real = path.resolve()
    except OSError:
        return None, "That path is not valid."
    if home not in real.parents and real != home:
        return None, "I can only use files inside your user folder."
    if not real.is_file():
        return None, "That file does not exist. Use search_files to find the exact path."
    if readable and real.suffix.lower() not in READABLE:
        return None, f"I can't read {real.suffix} files. I can read text, PDF and Word files."
    return real, None


def _file_text(s, raw_path: str) -> tuple[str | None, str | None]:
    path, error = resolve_user_file(s, raw_path)
    if error:
        return None, error
    try:
        text = re.sub(r"[ \t]+", " ", read_text(path)).strip()
    except Exception as exc:
        return None, f"Could not read the file: {exc}"
    return (text, None) if text else (None, "The file has no readable text (it may be scanned images).")


def _read_file(s, a):
    text, error = _file_text(s, a["path"])
    if error:
        return error
    start = max(0, int(float(a.get("start") or 0)))
    part = text[start:start + MAX_RESULT]
    if not part:
        return f"The file is only {len(text)} characters long."
    end = start + len(part)
    more = (f"\n[characters {start}-{end} of {len(text)}. Call read_file again with start={end} for more, "
            f"or use summarize_file for the whole document.]") if end < len(text) else ""
    return part + more


SUMMARY_CHUNK = 3500        # characters per part
SUMMARY_MAX_PARTS = 12      # longer documents are sampled evenly (keeps it to about a minute on a 3B model)


def _summarize_file(s, a):
    if s.llm is None:
        return "The language model isn't available."
    text, error = _file_text(s, a["path"])
    if error:
        return error
    focus = (a.get("focus") or "").strip()
    chunks = [text[i:i + SUMMARY_CHUNK] for i in range(0, len(text), SUMMARY_CHUNK)]
    if len(chunks) > SUMMARY_MAX_PARTS:
        step = len(chunks) / SUMMARY_MAX_PARTS
        chunks = [chunks[int(i * step)] for i in range(SUMMARY_MAX_PARTS)]
    want = f" Pay special attention to: {focus}." if focus else ""
    if len(chunks) == 1:
        return s.llm.generate("Summarise documents accurately in a few plain sentences. Use only what the text says."
                              + want, chunks[0], num_predict=250, timeout=120)
    notes = []
    for n, chunk in enumerate(chunks, 1):
        notes.append(s.llm.generate(
            "You are reading one part of a longer document. Write 2-3 short factual bullet notes about this part "
            "only. Use only what the text says." + want, chunk, num_predict=150, timeout=90))
    combined = "\n".join(f"Part {i}: {note}" for i, note in enumerate(notes, 1))
    summary = s.llm.generate("Combine these notes about the parts of one document into a short, accurate summary "
                             "(4-6 plain sentences). Do not add anything that is not in the notes." + want,
                             combined, num_predict=300, timeout=120)
    sampled = " (long document: sampled evenly)" if len(text) > SUMMARY_CHUNK * SUMMARY_MAX_PARTS else ""
    return f"Summary of the whole document{sampled}:\n{summary}"


def _read_screen(s, a):
    try:
        seen = s.pc.read_screen()
    except Exception as exc:
        return f"Could not read the screen: {exc}"
    if seen is None:
        return "There is no window to look at."
    from proton.screen import MAX_TEXT
    return _clip(f"Window: {seen.title} ({seen.app})\nText read from it (OCR, may contain errors):\n"
                 f"{seen.text[:MAX_TEXT]}") if seen.text.strip() else f"The window '{seen.title}' shows no readable text."


def _page_text(page) -> str:
    title, url, elements, text = page
    names = ", ".join(dict.fromkeys(f"{e.role} '{e.name[:80]}'" for e in elements if e.name))
    return f"Page: {title} ({url})\nCan be clicked or typed in: {names[:1200]}\nText:\n{text[:2400]}"


def _browser_open(s, a):
    from proton.browser import BrowserError, is_local
    from proton.skills.browse import browser_of
    url = a["url"].strip()
    url = url if "://" in url else "https://" + url
    if is_local(url):
        return "Addresses on this PC or the home network can't be opened."
    try:
        return _clip(_page_text(browser_of(s).open(url)))
    except BrowserError as exc:
        return str(exc)


def _browser_click(s, a):
    from proton.browser import BrowserError
    from proton.skills.browse import browser_of
    try:
        clicked = browser_of(s).click(a["name"], exact=True)
        return _clip(f"Clicked '{clicked}'.\n{_page_text(browser_of(s).page())}")
    except BrowserError as exc:
        return str(exc)


def _browser_type(s, a):
    from proton.browser import BrowserError
    from proton.skills.browse import browser_of
    try:
        field = browser_of(s).type(a["text"], a["field"], str(a.get("submit", "")).lower() == "true", exact=True)
        return _clip(f"Typed into '{field}'.\n{_page_text(browser_of(s).page())}")
    except BrowserError as exc:
        return str(exc)


def _web_search(s, a):
    from proton.skills.web import search
    try:
        results = search(s.net, a["query"])
    except requests.RequestException:
        return "No internet connection."
    if not results:
        return "No results."
    return "\n\n".join(f"{r['title']}\n{r['url']}\n{r['snippet']}" for r in results[:4])


def _read_web_page(s, a):
    url = a["url"].strip()
    if urllib.parse.urlparse(url).scheme not in ("http", "https"):
        return "Only http and https addresses can be read."
    try:
        html = s.net.get_text(url, browser=True)
    except requests.RequestException as exc:
        return f"Could not load the page: {exc}"
    text = re.sub(r"(?is)<(script|style|nav|footer|header|noscript).*?</\1>", " ", html)
    text = re.sub(r"<[^>]+>", " ", text)
    import html as html_mod
    text = re.sub(r"\s+", " ", html_mod.unescape(text)).strip()
    return _clip(text)


def _check_email(s, a):
    return _skill(s, "email.check", {})


def _read_latest_email(s, a):
    if not s.mail or not s.mail.configured():
        return "Email is not set up."
    try:
        latest = s.mail.latest()
    except Exception as exc:
        return f"Could not reach the mailbox: {exc}"
    if latest is None:
        return "The inbox is empty."
    sender, subject, body = latest
    return _clip(f"From: {sender}\nSubject: {subject}\n\n{body}")


def _calendar(s, a):
    return _skill(s, "calendar.list", {"range": a.get("range") or "today"})


def _todos(s, a):
    return _skill(s, "todo.list", {})


def _reminders(s, a):
    return _skill(s, "reminder.list", {})


def _calculate(s, a):
    from proton.nlu.maths import evaluate, say_number, to_expression
    from proton.nlu.parse import normalize
    expr = a["expression"]
    candidate = to_expression(normalize(expr)) or expr
    try:
        return say_number(evaluate(candidate.replace("^", "**")))
    except Exception as exc:
        return f"Could not calculate: {exc}"


# ── write tools ──────────────────────────────────────────────────────────────

def _remember(s, a):
    if s.memory is None:
        return "Memory is not available."
    _, new = s.memory.add_fact(a["fact"], source="agent")
    return "Saved to memory." if new else "Already in memory."


def known_facts(s, about: str = "") -> list[str]:
    """Facts relevant to this task (plus the newest few), from long-term memory."""
    if s.memory is None:
        return []
    return s.memory.relevant_facts(about) if about else [r["text"] for r in s.memory.facts(limit=20)]


def _add_todo(s, a):
    return _skill(s, "todo.add", {"item": a["item"]})


def _take_note(s, a):
    return _skill(s, "note.add", {"text": a["text"]})


def _when_slots(when: str) -> dict:
    from proton.nlu.parse import normalize, parse_duration
    w = normalize(when)
    if re.match(r"^(?:in|after)\b", w) and parse_duration(w):
        return {"in_seconds": parse_duration(w)}
    return {"when_text": w if re.match(r"^(?:at|on|tomorrow|today|tonight|next)\b", w) else "at " + w}


def _set_reminder(s, a):
    return _skill(s, "reminder.set", {"text": a["text"], **_when_slots(a["when"])})


def _add_event(s, a):
    slots = _when_slots(a["when"])
    return _skill(s, "calendar.add", {"title": a["title"], "when_text": slots.get("when_text") or a["when"]})


def _create_document(s, a):
    from proton.skills.writing import _folder, _slug, _unique
    path = _unique(_folder(s, "Writing"), _slug(a["title"], "document"), ".txt")
    path.write_text(a["content"].strip() + "\n", encoding="utf-8")
    s.pc.open_in_notepad(path)
    return f"Saved and opened in Notepad: {path}"


def _open_app(s, a):
    opened = s.pc.open_app(a["name"].lower())
    return f"Opened {opened}." if opened else f"No app or website called {a['name']} was found."


# ── danger tools ─────────────────────────────────────────────────────────────

def _resolve_contact(s, to: str) -> str | None:
    to = to.strip().lower()
    if re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", to):
        return to if to in s.settings.contacts.values() else None   # only addresses you saved as contacts
    contacts = s.settings.contacts
    return contacts.get(to) or next((addr for name, addr in contacts.items() if to in name or name in to), None)


MAX_ATTACHMENT = 20 * 1024 * 1024     # Gmail's limit is 25 MB including encoding overhead


def check_attachment(s, raw_path: str) -> tuple[Path | None, str | None]:
    path, error = resolve_user_file(s, raw_path, readable=False)
    if error:
        return None, error
    if path.stat().st_size > MAX_ATTACHMENT:
        return None, f"{path.name} is larger than 20 MB, too big to email."
    return path, None


def _send_email(s, a):
    if not s.mail or not s.mail.configured():
        return "Email is not set up, so nothing was sent."
    address = _resolve_contact(s, a["to"])
    if not address:
        names = ", ".join(s.settings.contacts) or "none saved"
        return f"'{a['to']}' is not one of the saved email contacts ({names}). Nothing was sent."
    attachments = []
    if a.get("attach"):
        path, error = check_attachment(s, a["attach"])
        if error:
            return f"{error} Nothing was sent."
        attachments.append(path)
    try:
        s.mail.send(address, a["subject"], a["body"], attachments=attachments)
    except Exception as exc:
        return f"Sending failed: {exc}"
    return f"Email sent to {a['to']}" + (f" with {attachments[0].name} attached." if attachments else ".")


def _describe_email(a: dict) -> str:
    body = a.get("body", "")
    short = body if len(body) <= 160 else body[:150].rsplit(" ", 1)[0] + "..."
    attached = f", with {Path(re.sub(r'\s+\(modified [^)]*\)$', '', a['attach'].strip())).name} attached" \
        if a.get("attach") else ""
    return f"I'm about to email {a.get('to')} with the subject {a.get('subject')}{attached}. It says: {short}"


S, B, N = "string", "boolean", "number"

TOOLS: list[Tool] = [
    Tool("get_time", "Current date and time.", {}, "read", _time),
    Tool("get_weather", "Weather now or tomorrow.", {"place": (S, "city; empty for the user's city", False),
                                                    "day": (S, "'today' or 'tomorrow'", False)}, "read", _weather,
         "Checking the weather."),
    Tool("search_files", "Find files on this PC by words in their name. Returns full paths with modified dates, newest first.",
         {"query": (S, "words from the file name", True),
          "kind": (S, "file, document, pdf, presentation, spreadsheet, word file, image, video, song or folder", False)},
         "read", _search_files, "Searching your files."),
    Tool("read_file", "Read the text of a file (txt, pdf, docx, md, csv, code), 4000 characters at a time. "
         "Call search_files first and pass one of the exact paths it returned.",
         {"path": (S, "full path", True), "start": (N, "character to start from (for the next part)", False)},
         "read", _read_file, "Reading it."),
    Tool("summarize_file", "Summarise a whole document, however long (reads every part). Use this, not read_file, "
         "when the user wants a summary of a file.",
         {"path": (S, "full path from search_files", True), "focus": (S, "what to pay attention to", False)},
         "read", _summarize_file, "Reading the whole document. This can take a minute."),
    Tool("read_screen", "Read the text in the window the user is looking at right now (an error, an email, a page).",
         {}, "read", _read_screen, "Looking at your screen."),
    Tool("web_search", "Search the web. Returns titles, links and snippets.", {"query": (S, "search words", True)},
         "read", _web_search, "Searching the web."),
    Tool("read_web_page", "Read the text of a web page.", {"url": (S, "http or https address", True)}, "read",
         _read_web_page, "Reading the page."),
    Tool("browser_open", "Open a page in a real browser window. Use it when the user wants to browse, click or fill in "
         "something, or when read_web_page returns nothing useful.", {"url": (S, "web address", True)}, "read",
         _browser_open, "Opening the page."),
    Tool("browser_click", "Click a link or button on the open browser page. The user is asked to confirm first.",
         {"name": (S, "its name, as listed by browser_open", True)}, "danger", _browser_click,
         describe=lambda a: f"I'm about to click {a.get('name')} on the page."),
    Tool("browser_type", "Type into a box on the open browser page. The user is asked to confirm first.",
         {"text": (S, "what to type", True), "field": (S, "the box's name, as listed by browser_open", True),
          "submit": (B, "press Enter afterwards", False)}, "danger", _browser_type,
         describe=lambda a: f"I'm about to type {a.get('text')} into {a.get('field')}"
                            + (" and press Enter." if str(a.get("submit", "")).lower() == "true" else ".")),
    Tool("check_email", "How many unread emails and who they are from.", {}, "read", _check_email, "Checking your email."),
    Tool("read_latest_email", "Full text of the newest unread email.", {}, "read", _read_latest_email,
         "Reading your latest email."),
    Tool("list_calendar", "Calendar events.", {"range": (S, "'today', 'tomorrow' or 'week'", False)}, "read", _calendar),
    Tool("list_todos", "The to-do list.", {}, "read", _todos),
    Tool("list_reminders", "Upcoming reminders.", {}, "read", _reminders),
    Tool("calculate", "Exact arithmetic, e.g. '18% of 2400' or '(3+4)*2'.", {"expression": (S, "the calculation", True)},
         "read", _calculate),
    Tool("remember", "Save a lasting fact about the user (a name, a preference) for future conversations.",
         {"fact": (S, "one short sentence", True)}, "write", _remember),
    Tool("add_todo", "Add an item to the to-do list.", {"item": (S, "the task", True)}, "write", _add_todo),
    Tool("take_note", "Save a short note.", {"text": (S, "the note", True)}, "write", _take_note),
    Tool("set_reminder", "Remind the user at a time. Use this whenever the user says remind me.", {"text": (S, "what to remind about", True),
                                                       "when": (S, "'in 20 minutes' or 'at 5 pm tomorrow'", True)},
         "write", _set_reminder),
    Tool("add_calendar_event", "Add an event to the calendar. Only when the user asks for the calendar; for 'remind me' use set_reminder.", {"title": (S, "event name", True),
                                                        "when": (S, "'on Monday at 10 am', 'tomorrow at 3 pm'", True)},
         "write", _add_event),
    Tool("create_document", "Save text as a document and open it in Notepad (letters, summaries, lists).",
         {"title": (S, "short title", True), "content": (S, "the full text", True)}, "write", _create_document,
         "Writing the document."),
    Tool("open_app", "Open an app or website by name.", {"name": (S, "app or site name", True)}, "write", _open_app),
    Tool("send_email", "Send an email to one of the user's saved contacts, optionally attaching one file. When asked "
         "for a summary, write the actual summary in the body. The user is asked to confirm first.",
         {"to": (S, "contact name", True), "subject": (S, "subject line", True), "body": (S, "the email text", True),
          "attach": (S, "optional: exact path of one file to attach, from search_files", False)},
         "danger", _send_email, describe=_describe_email),
]
BY_NAME = {t.name: t for t in TOOLS}
