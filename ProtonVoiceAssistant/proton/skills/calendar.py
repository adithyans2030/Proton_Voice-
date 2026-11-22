"""A simple local calendar (events in calendar.json), plus a spoken heads-up 10 minutes before each event."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from proton.nlu.parse import resolve_time, say_time
from proton.nlu.rules import Intent
from proton.reply import Reply, ask
from proton.skills.base import skill

HEADS_UP_MINUTES = 10


def _cal(s):
    return s.store("calendar", {"events": []})


@skill("calendar.add")
def add(s, intent):
    title, when_text = intent.slots.get("title"), intent.slots.get("when_text", "")
    now = s.now()
    if not title:
        return ask("What's the event called?", lambda raw, norm: add(
            s, Intent("calendar.add", {"title": norm, "when_text": when_text})))
    when = resolve_time(when_text, now)
    if when is None:
        def fill(raw, norm):
            text = norm if norm.startswith(("at ", "on ", "tomorrow", "today", "next ")) else "at " + norm
            return add(s, Intent("calendar.add", {"title": title, "when_text": when_text + " " + text}))
        return ask(f"When is {title}?", fill)
    _cal(s).update(lambda d: d["events"].append(
        {"id": uuid.uuid4().hex[:8], "title": title, "start": when.isoformat(timespec="minutes")}))
    heads_up = when - timedelta(minutes=HEADS_UP_MINUTES)
    if heads_up > now:
        s.scheduler.add("reminder", heads_up.timestamp(), f"{title} starts in {HEADS_UP_MINUTES} minutes")
    return Reply(f"Added {title} to your calendar, {say_time(when, now)}.")


@skill("calendar.list")
def list_(s, intent):
    rng = intent.slots.get("range", "today")
    now = s.now()
    start = datetime.combine(now.date() + timedelta(days=1 if rng == "tomorrow" else 0), datetime.min.time())
    end = start + timedelta(days=7 if rng == "week" else 1)
    if rng == "today":
        start = now - timedelta(hours=1)
    events = sorted((e for e in _cal(s).load()["events"] if start <= datetime.fromisoformat(e["start"]) < end),
                    key=lambda e: e["start"])
    label = {"today": "today", "tomorrow": "tomorrow", "week": "this week"}[rng]
    if not events:
        return Reply(f"Nothing on your calendar {label}.")
    parts = [f"{e['title']} {say_time(datetime.fromisoformat(e['start']), now)}" for e in events[:6]]
    return Reply(f"You have {len(events)} event{'s' if len(events) > 1 else ''} {label}: " + "; ".join(parts) + ".")
