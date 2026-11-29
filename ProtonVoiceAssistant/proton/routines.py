"""Routines: things Proton does on its own, on a schedule ("every weekday at 9 am check my email and tell me
anything urgent").

    routines.json  ──▶  Scheduler item (kind "routine")  ──▶  RoutineRunner.run()  ──▶  spoken + shown result
                                    ▲                                 │
                                    └───────── next occurrence ◀──────┘

How a routine's task is carried out, safest first:
  * "remind me to X"                  -> just announced ("Reminder: X")
  * a read-only command the rules know (briefing, weather, news, email, calendar...) -> that skill
  * anything else                     -> the agent, WITHOUT dangerous tools (nobody may be there to say yes)
"""
from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Callable

from proton.nlu.parse import normalize, parse_clock
from proton.store import JsonStore

log = logging.getLogger("proton.routines")

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_DAY_RE = "|".join(DAYS)
DEFAULT_TIMES = {"morning": (8, 0), "afternoon": (14, 0), "evening": (19, 0), "night": (21, 0)}
MISSED_RUN_WINDOW = 3 * 3600     # a routine missed (PC asleep) less than this long ago still runs at wake-up

# Read-only skills a routine may run directly (anything else goes to the agent with safe tools only).
ROUTINE_SKILLS = {"briefing", "weather.get", "news.get", "email.check", "email.read", "calendar.list", "todo.list",
                  "reminder.list", "system.status", "system.battery", "system.top", "time.now", "date.today",
                  "joke", "net.status", "note.read"}


@dataclass
class Routine:
    id: str
    goal: str                      # what to do, in the user's words
    days: list[int]                # 0 = Monday
    hour: int
    minute: int
    created: str = ""
    last_run: str = ""
    last_result: str = ""

    def when(self) -> str:
        t = datetime(2000, 1, 1, self.hour, self.minute).strftime("%I:%M %p").lstrip("0").replace(":00 ", " ")
        return f"{say_days(self.days)} at {t}"


def say_days(days: list[int]) -> str:
    d = sorted(set(days))
    if d == list(range(7)):
        return "every day"
    if d == [0, 1, 2, 3, 4]:
        return "every weekday"
    if d == [5, 6]:
        return "every weekend"
    names = [DAYS[i].capitalize() + "s" for i in d]
    return "on " + (names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1])


_SCHEDULE = re.compile(
    r"\b(?:every|each|on)\s+(?P<what>day|morning|afternoon|evening|night|week ?day|weekend|"
    r"(?:(?:" + _DAY_RE + r")s?(?:\s*(?:,|and)\s*)?)+)s?\b")
_TIME = re.compile(r"\bat\s+(?P<t>\d{1,2}(?::\d{2})?(?:\s+\d{2})?(?:\s*(?:am|pm|oclock))?|noon|midnight)\b")
_FILLER = re.compile(r"^(?:and|then|to|please|can you|could you|i want you to|,|\s)+|(?:\s|,)+(?:please)?$")


def parse_routine(text: str) -> tuple[list[int], int, int, str] | None:
    """(days, hour, minute, goal) from "every weekday at 9 am check my email ..." (already normalized), or None."""
    m = _SCHEDULE.search(text)
    if not m:
        return None
    what = m.group("what").replace(" ", "")
    if what == "weekday":
        days = [0, 1, 2, 3, 4]
    elif what == "weekend":
        days = [5, 6]
    elif what in ("day", "morning", "afternoon", "evening", "night"):
        days = list(range(7))
    else:
        days = sorted({DAYS.index(d) for d in re.findall(_DAY_RE, what)})
    rest = (text[:m.start()] + " " + text[m.end():]).strip()
    tm = _TIME.search(rest)
    if tm:
        clock = parse_clock("at " + tm.group("t") + (" pm" if what in ("evening", "night", "afternoon") and
                                                       not re.search(r"am|pm", tm.group("t")) else ""))
        if clock is None:
            return None
        hour, minute, mer = clock
        if mer == "pm" and hour < 12:
            hour += 12
        elif mer == "am" and hour == 12:
            hour = 0
        rest = (rest[:tm.start()] + " " + rest[tm.end():]).strip()
    else:
        hour, minute = DEFAULT_TIMES.get(what, (9, 0))
    rest = re.sub(r"\bin the (?:morning|afternoon|evening)\b", " ", rest)
    goal = _FILLER.sub("", re.sub(r"\s+", " ", rest)).strip()
    if len(goal) < 3:
        return None
    return days, hour, minute, goal


def next_run(r: Routine, after: datetime) -> datetime:
    for ahead in range(8):
        day = after.date() + timedelta(days=ahead)
        if day.weekday() in r.days:
            candidate = datetime.combine(day, datetime.min.time()).replace(hour=r.hour, minute=r.minute)
            if candidate > after:
                return candidate
    raise ValueError("routine has no days")


class Routines:
    """The stored routines plus their scheduler entries."""

    def __init__(self, store: JsonStore, scheduler, now: Callable[[], datetime] = datetime.now):
        self.store, self.scheduler, self.now = store, scheduler, now

    def all(self) -> list[Routine]:
        return [Routine(**r) for r in self.store.load()["routines"]]

    def get(self, rid: str) -> Routine | None:
        return next((r for r in self.all() if r.id == rid), None)

    def save(self, routine: Routine) -> None:
        def put(d):
            d["routines"] = [x for x in d["routines"] if x["id"] != routine.id] + [asdict(routine)]
        self.store.update(put)

    def add(self, goal: str, days: list[int], hour: int, minute: int) -> Routine:
        r = Routine(id=uuid.uuid4().hex[:8], goal=goal, days=days, hour=hour, minute=minute,
                    created=self.now().isoformat(timespec="minutes"))
        self.save(r)
        self.schedule(r)
        return r

    def schedule(self, r: Routine) -> None:
        self.unschedule(r.id)
        # +61 s: a routine that just ran at 9:00:00 must not be scheduled for 9:00 again
        self.scheduler.add("routine", next_run(r, self.now() + timedelta(seconds=61)).timestamp(), r.id)

    def unschedule(self, rid: str) -> None:
        self.scheduler.remove([i.id for i in self.scheduler.list("routine") if i.label == rid])

    def delete(self, rid: str) -> None:
        self.unschedule(rid)
        self.store.update(lambda d: d.__setitem__("routines", [x for x in d["routines"] if x["id"] != rid]))

    def sync(self) -> None:
        """Every routine has exactly one upcoming scheduler entry (after restarts, edits, or a missed run)."""
        scheduled = {i.label for i in self.scheduler.list("routine")}
        for r in self.all():
            if r.id not in scheduled:
                self.schedule(r)
        live = {r.id for r in self.all()}
        orphans = [i.id for i in self.scheduler.list("routine") if i.label not in live]
        if orphans:
            self.scheduler.remove(orphans)


class RoutineRunner:
    """Carries out a routine when its time comes and announces the result."""

    def __init__(self, routines: Routines, skills, agent_factory: Callable[[], object] | None,
                 announce: Callable[[str], None]):
        self.routines, self.skills, self.agent_factory, self.announce = routines, skills, agent_factory, announce
        self._lock = threading.Lock()          # one routine at a time (the model and RAM are shared)

    def on_due(self, item) -> None:
        threading.Thread(target=self.run, args=(item.label,), name="routine", daemon=True).start()

    def on_missed(self, item) -> None:
        if time.time() - item.due < MISSED_RUN_WINDOW:
            self.on_due(item)                   # e.g. the PC woke up at 9:40 for a 9:00 routine
        else:
            r = self.routines.get(item.label)
            if r:
                self.routines.schedule(r)

    def run(self, rid: str) -> str | None:
        r = self.routines.get(rid)
        if r is None:
            return None                          # deleted since it was scheduled
        with self._lock:
            try:
                result = self.execute(r.goal)
            except Exception:
                log.exception("routine %s failed", rid)
                result = "Something went wrong, so I couldn't finish it."
            r.last_run, r.last_result = self.routines.now().isoformat(timespec="minutes"), result[:500]
            self.routines.save(r)
            self.routines.schedule(r)
        text = f"Your {r.when().split(' at ')[1]} routine. {result}"
        log.info("routine %s: %s", rid, text)
        self.announce(text)
        return text

    def execute(self, goal: str) -> str:
        from proton.nlu import rules
        from proton.skills.base import REGISTRY
        g = normalize(goal)
        m = re.match(r"^(?:remind me|tell me|let me know)(?: to| that| about)?\s+(?P<what>.+)$", g)
        if m and not re.search(r"\b(?:weather|news|email|mail|calendar|urgent|anything)\b", g):
            return f"Reminder: {m.group('what')}."
        intent = rules.parse(g)
        if intent is not None and intent.name == "alarm.set":     # "every weekday at 7 wake me up"
            self.skills.scheduler.add("alarm", time.time() + 1, "")
            return "Time to get up."
        if intent is not None and intent.name in ROUTINE_SKILLS:
            return REGISTRY[intent.name](self.skills, intent).text or "Done."
        if self.agent_factory is None:
            return "I'd need my language model for that routine, and it isn't available."
        agent = self.agent_factory()
        if not agent.ready():
            return "I'd need my language model for that routine, and it isn't available."
        sentences = list(agent.start(goal).sentences or [])
        progress = {t.progress for t in agent.tools.values() if t.progress}
        answer = [s for s in sentences if s not in progress]
        return " ".join(answer) or "Done."
