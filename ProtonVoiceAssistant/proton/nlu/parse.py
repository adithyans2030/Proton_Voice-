"""Turning transcribed speech into values: numbers, durations, clock times and dates.

All functions are pure (``now`` is passed in), so every case is unit-tested.
"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta

# ── Normalisation ────────────────────────────────────────────────────────────

_FILLERS = [
    r"^(?:hey|hi|ok|okay|hello) (?:omi|omie|omee|ommy|oumi|omy)\b", r"^(?:omi|omie|omee|ommy|oumi)\b",
    r"^(?:(?:hey|hi|ok|okay|hello) )?(?:n[ae][bv]+y?[uoa]+l+(?:[ae]+|ah)r?|nebulae?)\b",
    r"^(?:hey|hi|ok|okay|hello|yo) (?:budd?(?:y|ie|ey)|bud+|fr?ed+)\b", r"^(?:buddy|bud)\b(?= \w)",
    r"\bhey jarvis\b", r"\bok(?:ay)? jarvis\b", r"\bjarvis\b",
    r"^(?:um+|uh+|so|okay|ok|hey|well)\b",
    r"\b(?:can|could|would|will) you(?: please)?\b", r"\bplease\b", r"\bkindly\b",
    r"\bi (?:want|need|would like|'d like|d like) you to\b", r"\bdo me a favou?r and\b",
    r"\bfor me\b$",
]


def normalize(text: str) -> str:
    """Lower-case, unify a.m./p.m. and percentages, drop punctuation, fillers and politeness."""
    t = text.lower().strip()
    t = t.replace("’", "'")
    t = re.sub(r",\s*(?:nebula|buddy|bud)\W*$", "", t)                  # "what time is it, buddy?"
    t = re.sub(r"\ba\.?\s?m\b\.?", "am", t)
    t = re.sub(r"\bp\.?\s?m\b\.?", "pm", t)
    t = re.sub(r"(\d)\s*%", r"\1 percent", t)
    # maths symbols that Whisper writes for spoken sums ("5 + 3", "12 × 4", "2^8") become words
    t = re.sub(r"(?<=[\d)])\s*\+\s*(?=[\d(])", " plus ", t)
    t = re.sub(r"(?<=[\d)])\s*[×*]\s*(?=[\d(])", " times ", t)
    t = re.sub(r"(?<=[\d)])\s*[÷/]\s*(?=[\d(])", " divided by ", t)
    t = re.sub(r"(?<=[\d)])\s*\^\s*(?=[\d(])", " to the power of ", t)
    t = re.sub(r"(?<=\d)\s+[-−–]\s+(?=\d)", " minus ", t)
    t = re.sub(r"(?<=\d)\s*=\s*$", "", t)
    t = re.sub(r"\b(\d{1,2})\.(\d{2})\s*(am|pm)\b", r"\1:\2 \3", t)   # whisper writes 7.30 pm
    t = re.sub(r"(\d)(am|pm)\b", r"\1 \2", t)
    t = re.sub(r"\bo'?\s?clock\b", "oclock", t)
    t = t.replace("to-do", "to do").replace("todo", "to do")
    t = re.sub(r"(?<=[a-z])-(?=[a-z])", " ", t)                        # twenty-five -> twenty five
    t = re.sub(r"[^\w\s:'.@]", " ", t)                                  # keep 7:30, it's, 2.5, a@b
    t = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", t)                           # drop full stops, keep 2.5
    t = re.sub(r"'(?!(?:s|re|ll|d|m|t|ve)\b)", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    for f in _FILLERS:
        t = re.sub(f, " ", t).strip()
        t = re.sub(r"\s+", " ", t)
    return words_to_numbers(t)


# ── Numbers ──────────────────────────────────────────────────────────────────

_UNITS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * i for i, w in enumerate("_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()) if w != "_"}


_AFTER_NUMBER = {"second", "seconds", "sec", "secs", "minute", "minutes", "min", "mins", "hour", "hours", "hr", "hrs",
                 "day", "days", "percent", "am", "pm", "oclock", "hundred", "thirty", "fifteen", "and", "point"}


def words_to_numbers(text: str) -> str:
    """'set a timer for twenty five minutes' -> 'set a timer for 25 minutes'. Leaves 'a'/'an' alone,
    and a lone 'one' stays a word ('the tea one', 'next one') unless a unit follows ('one hour')."""
    out, cur, have = [], 0, False
    toks = text.split()
    for idx, tok in enumerate(toks):
        nxt = toks[idx + 1] if idx + 1 < len(toks) else ""
        if tok == "one" and not have and nxt not in _AFTER_NUMBER and not (nxt in _UNITS or nxt in _TENS):
            out.append(tok)
        elif tok in _UNITS:
            cur += _UNITS[tok]
            have = True
        elif tok in _TENS:
            cur += _TENS[tok]
            have = True
        elif tok == "hundred" and have:
            cur *= 100
        else:
            if have:
                out.append(str(cur))
                cur, have = 0, False
            out.append(tok)
    if have:
        out.append(str(cur))
    return " ".join(out)


# ── Durations ────────────────────────────────────────────────────────────────

_UNIT_RE = r"(seconds?|secs?|minutes?|mins?|hours?|hrs?|days?)"


def _unit(word: str) -> int:
    return {"s": 1, "m": 60, "h": 3600, "d": 86400}[word[0]]


# A whole spoken duration such as "1 hour and 30 minutes", for cutting it out of a sentence.
DURATION_SPAN = re.compile(
    r"(?:(?:\d+(?:\.\d+)?|an?|half an?)\s+(?:and a half\s+)?" + _UNIT_RE + r"\b(?:\s+and a half)?"
    r"(?:\s+and(?=\s+(?:\d|an?\b)))?\s*)+"
)


def parse_duration(text: str) -> int | None:
    """Seconds in phrases like '10 minutes', 'an hour and a half', '1 hour 30 minutes', 'half an hour'."""
    total, found = 0.0, False
    for m in re.finditer(r"\b(\d+(?:\.\d+)?|half an?|an?)\s+(and a half\s+)?" + _UNIT_RE + r"\b(\s+and a half)?", text):
        qty, half_before, unit, half_after = m.groups()
        n = 0.5 if qty.startswith("half") else 1.0 if qty in ("a", "an") else float(qty)
        if half_before or half_after:
            n += 0.5
        total += n * _unit(unit)
        found = True
    return int(round(total)) if found and total > 0 else None


def say_duration(seconds: int) -> str:
    """3725 -> '1 hour, 2 minutes and 5 seconds'."""
    seconds = int(round(seconds))
    parts = []
    for name, size in (("hour", 3600), ("minute", 60), ("second", 1)):
        n, seconds = divmod(seconds, size)
        if n:
            parts.append(f"{n} {name}{'s' if n != 1 else ''}")
    if not parts:
        return "0 seconds"
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


# ── Clock times and dates ────────────────────────────────────────────────────

_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september",
           "october", "november", "december"]


def parse_clock(text: str) -> tuple[int, int, str | None] | None:
    """(hour, minute, meridiem) from '7', '7:30 pm', '7 30 am', 'noon', 'half past 6', 'quarter to 8'."""
    if re.search(r"\bnoon\b|\bmidday\b", text):
        return 12, 0, "pm"
    if re.search(r"\bmidnight\b", text):
        return 0, 0, "am"
    m = re.search(r"\b(half|quarter) (past|to) (\d{1,2})\b(?:\s*(am|pm))?", text)
    if m:
        kind, rel, h, mer = m.groups()
        h, mm = int(h), (30 if kind == "half" else 15)
        if rel == "to":
            h, mm = (h - 1 if h > 1 else 12), 60 - mm
    else:
        not_amount = r"(?!\s*(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|percent|times?)\b)"
        patterns = [
            r"\b(\d{1,2}):(\d{2})\s*(am|pm)?",                     # 7:30, 7:30 pm
            r"\b(\d{1,2})\s+(\d{2})\s*(am|pm)\b",                  # 7 30 pm
            r"\b(\d{1,2})()\s*(am|pm|oclock)\b",                   # 7 pm, 7 oclock
            r"\b(?:at|for|by|until)\s+(\d{1,2})\s+(\d{2})()\b" + not_amount,   # at 7 30
            r"\b(?:at|for|by|until)\s+(\d{1,2})()()\b" + not_amount,           # at 7
        ]
        for p in patterns:
            m = re.search(p, text)
            if m:
                break
        else:
            return None
        h, mm, mer = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or None)
        if mer == "oclock":
            mer = None
    if h > 23 or mm > 59:
        return None
    if re.search(r"\b(?:tonight|evening|afternoon|night)\b", text) and mer is None and h < 12:
        mer = "pm"
    if re.search(r"\bin the morning\b|\bthis morning\b", text) and mer is None:
        mer = "am"
    return h, mm, mer


def parse_date(text: str, today: date) -> date | None:
    """today / tomorrow / (next) monday / the 25th / 25th december / december 25 / day after tomorrow."""
    if "day after tomorrow" in text:
        return today + timedelta(days=2)
    if re.search(r"\btomorrow\b", text):
        return today + timedelta(days=1)
    if re.search(r"\btoday\b|\btonight\b|\bthis (?:morning|afternoon|evening)\b", text):
        return today
    m = re.search(r"\b(next |this |on )?(" + "|".join(_WEEKDAYS) + r")\b", text)
    if m:
        ahead = (_WEEKDAYS.index(m.group(2)) - today.weekday()) % 7
        if ahead == 0 and m.group(1) == "next ":
            ahead = 7
        return today + timedelta(days=ahead)
    month_re = "|".join(_MONTHS)
    m = re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?(?: of)? ({month_re})\b", text) or \
        re.search(rf"\b({month_re}) (?:the )?(\d{{1,2}})(?:st|nd|rd|th)?\b", text)
    if m:
        a, b = m.groups()
        day, month = (int(a), _MONTHS.index(b) + 1) if a.isdigit() else (int(b), _MONTHS.index(a) + 1)
        try:
            d = date(today.year, month, day)
        except ValueError:
            return None
        return d if d >= today else date(today.year + 1, month, day)
    m = re.search(r"\bthe (\d{1,2})(?:st|nd|rd|th)\b", text)
    if m:
        day = int(m.group(1))
        y, mo = today.year, today.month
        for _ in range(2):
            try:
                d = date(y, mo, day)
                if d >= today:
                    return d
            except ValueError:
                pass
            y, mo = (y + 1, 1) if mo == 12 else (y, mo + 1)
    return None


def resolve_time(text: str, now: datetime) -> datetime | None:
    """The next moment matching a spoken time (and optional date), never in the past."""
    clock = parse_clock(text)
    day = parse_date(text, now.date())
    if clock is None:
        return None
    h, mm, mer = clock
    if mer == "pm" and h < 12:
        h += 12
    elif mer == "am" and h == 12:
        h = 0
    candidates = [h] if (mer or h == 0 or h >= 13) else [h, (h + 12) % 24]
    base = day or now.date()
    options = []
    for offset in (0, 1):
        for hh in candidates:
            dt = datetime.combine(base + timedelta(days=offset), time(hh, mm))
            if dt > now or (day is not None and offset == 0 and day > now.date()):
                options.append(dt)
        if options:
            break
    return min(options) if options else None


def say_time(dt: datetime, now: datetime) -> str:
    """'7:30 PM', 'tomorrow at 7 AM', 'on Monday at 9 AM'."""
    clock = dt.strftime("%I:%M %p").lstrip("0").replace(":00 ", " ")
    if dt.date() == now.date():
        return clock
    if dt.date() == now.date() + timedelta(days=1):
        return f"tomorrow at {clock}"
    if (dt.date() - now.date()).days < 7:
        return f"on {dt.strftime('%A')} at {clock}"
    return f"on {dt.strftime('%A, %B')} {dt.day} at {clock}"
