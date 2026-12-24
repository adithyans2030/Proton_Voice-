"""Browser skills: open a page in Nebula's own browser, click and type in it by voice."""
from __future__ import annotations

import re
import urllib.parse

from proton.browser import Browser, BrowserError
from proton.reply import Reply
from proton.skills.base import skill

DOMAIN = re.compile(r"(?:https?://)?(?:[a-z0-9-]+\.)+[a-z]{2,}(?::\d+)?(?:/\S*)?", re.I)


def browser_of(s) -> Browser:
    if s.browser is None:
        s.browser = Browser(s.settings.home / "browser")
    return s.browser


def address_of(site: str, raw: str) -> str:
    """The address you said, a site known by name, or else a web search."""
    from proton.windows import WEBSITES
    m = DOMAIN.search(raw)                       # your own words still have the dots
    if m:
        url = m.group(0).rstrip(".,!?")
        return url if "://" in url else "https://" + url
    return WEBSITES.get(site) or "https://duckduckgo.com/?q=" + urllib.parse.quote_plus(site)


@skill("browser.open")
def open_(s, intent):
    try:
        title = browser_of(s).open(address_of(intent.slots["site"], intent.slots.get("_raw", "")))[0]
    except BrowserError as exc:
        return Reply(str(exc))
    return Reply(f"{title or 'The page'} is open.")


@skill("browser.click")
def click(s, intent):
    try:
        return Reply(f"Clicked {browser_of(s).click(intent.slots['target'])}.")
    except BrowserError as exc:
        return Reply(str(exc))


@skill("browser.type")
def type_(s, intent):
    raw = intent.slots.get("_raw", "")
    m = re.search(r"\b(?:type|enter|write)\s+(.+?)\s+(?:in|into|in to)\s+(?:the\s+)?[\w ]+?\s+(?:box|field|bar)\b", raw, re.I)
    text = m.group(1).strip("\"'") if m else intent.slots["text"]          # with your capitals and punctuation
    try:
        field = browser_of(s).type(text, intent.slots["field"], intent.slots["submit"])
    except BrowserError as exc:
        return Reply(str(exc))
    return Reply(f"Typed it into {field}" + (" and pressed Enter." if intent.slots["submit"] else "."))


@skill("browser.close")
def close(s, intent):
    if s.browser is None or not s.browser.running:
        return Reply("I don't have a browser open.")
    s.browser.close()
    return Reply("Closed my browser.")
