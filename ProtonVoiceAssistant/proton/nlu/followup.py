"""Follow-ups to the previous command, like on a smart speaker:

    "What's the weather?"  ->  "And tomorrow?" / "What about in Mumbai?"
    "Set a timer for 10 minutes"  ->  "Make it 15" / "Undo that"
    "Wake me up at 7"  ->  "Make it 7:30"
    "Tell me a joke"  ->  "Another one" / "Again"

resolve() only looks at the text and the previous command; the dialog carries the change out.
Returns (kind, value) with kind one of "redo", "undo", "modify", "intent" (value = a ready Intent), or None.
"""
from __future__ import annotations

import re
from datetime import datetime, time, timedelta

from proton.nlu.parse import parse_clock, parse_date, parse_duration, resolve_time
from proton.nlu.rules import Intent

FOLLOW_UP_SECONDS = 120          # a follow-up must come within this long of the command it refers to
UNDOABLE = {"timer.set", "alarm.set", "reminder.set", "todo.add", "note.add", "calendar.add"}
MODIFIABLE = {"timer.set", "alarm.set", "reminder.set"}

_REDO = re.compile(r"^(?:again|do (?:that|it) again|one more(?: time)?|another(?: one)?|same again|repeat that command)$")
_UNDO = re.compile(r"^(?:undo(?: that| it)?|cancel that|scratch that|delete that|remove that|take that back|"
                   r"never mind that|forget that one)$")
_MODIFY = re.compile(r"^(?:no |actually |sorry )?(?:make (?:it|that)|change (?:it|that) to|set (?:it|that) (?:to|for)|"
                     r"move (?:it|that) to)\s+(?P<v>.+)$")
_WHAT_ABOUT = re.compile(r"^(?:and|what about|how about|and what about|ok and|okay and)\s+(?P<rest>.+?)$")
_DAY = re.compile(r"^(?:for |on )?(?P<day>today|tomorrow|this week|next week|the weekend|this weekend)$")
_PLACE = re.compile(r"^(?:in|for|at)\s+(?P<place>[a-z][a-z ]{1,40})$")


def _new_time(v: str, now, reference):
    """The time meant by "make it 7:30": same morning/evening and day as the original (7 am -> 7:30 am),
    unless am/pm or a day is said explicitly."""
    phrase = v if v.startswith(("at ", "for ", "on ", "tomorrow")) else "at " + v
    clock = parse_clock(phrase)
    if reference is None or clock is None or clock[2] is not None or parse_date(phrase, now.date()) is not None:
        return resolve_time(phrase, now)
    hour, minute, _ = clock
    if reference.hour >= 12 and hour < 12:
        hour += 12
    when = datetime.combine(reference.date(), time(hour % 24, minute))
    return when if when > now else when + timedelta(days=1)


def modify_value(intent_name: str, value: str, now, reference=None) -> dict | None:
    """The new slots for "make it <value>", or None if the value doesn't fit that command.
    reference: when the thing being changed was due (keeps its morning/evening and day)."""
    v = value.strip()
    if intent_name == "timer.set":
        seconds = parse_duration(v) or (int(float(v)) * 60 if re.fullmatch(r"\d+(?:\.\d+)?", v) else None)
        return {"seconds": seconds} if seconds else None
    if intent_name == "alarm.set":
        when = _new_time(v, now, reference)
        return {"when": when} if when else None
    if intent_name == "reminder.set":
        if re.match(r"^in\b", v) and parse_duration(v):
            return {"in_seconds": parse_duration(v)}
        when = _new_time(v, now, reference)
        return {"when": when} if when else None
    return None


def resolve(text: str, last: Intent | None, now, reference=None) -> tuple[str, object] | None:
    if last is None:
        return None
    if _REDO.match(text):
        return "redo", None
    if _UNDO.match(text) and last.name in UNDOABLE:
        return "undo", None
    m = _MODIFY.match(text)
    if m and last.name in MODIFIABLE:
        new = modify_value(last.name, m.group("v"), now, reference)
        return ("modify", new) if new else None
    m = _WHAT_ABOUT.match(text) or (re.match(r"^(?P<rest>tomorrow|today)$", text))
    if not m:
        return None
    rest = m.group("rest").strip().rstrip("?")
    day, place = _DAY.match(rest), _PLACE.match(rest)
    if last.name == "weather.get":
        if day and day.group("day") in ("today", "tomorrow"):
            return "intent", Intent("weather.get", {**last.slots, "day": day.group("day")})
        if place:
            return "intent", Intent("weather.get", {**last.slots, "place": place.group("place")})
    if last.name == "calendar.list" and day:
        rng = {"today": "today", "tomorrow": "tomorrow"}.get(day.group("day"), "week")
        return "intent", Intent("calendar.list", {"range": rng})
    if last.name == "news.get" and not day:
        topic = re.sub(r"^(?:the )?(?:news )?(?:about |on |in )?", "", rest)
        return "intent", Intent("news.get", {"topic": topic or None})
    return None


def looks_like_follow_up(text: str) -> bool:
    """Phrases that only make sense after another command (not something "no, I meant" should replace)."""
    return bool(_REDO.match(text) or _UNDO.match(text) or _MODIFY.match(text) or _WHAT_ABOUT.match(text))
