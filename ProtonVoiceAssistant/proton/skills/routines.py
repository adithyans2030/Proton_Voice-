"""Creating, listing and deleting routines by voice (running them is proton.routines.RoutineRunner)."""
from __future__ import annotations

import re

from proton.reply import Reply, confirm
from proton.routines import Routines, next_run, parse_routine
from proton.skills.base import skill


def routines_of(s) -> Routines:
    return Routines(s.store("routines", {"routines": []}), s.scheduler, s.now)


def _describe_goal(goal: str) -> str:
    """The user's words read back from Proton's side: "tell me if I need ..." -> "tell you if you need ..."."""
    g = re.sub(r"\bi am\b", "you are", goal)
    g = re.sub(r"\bi'm\b|\bim\b", "you're", g)
    g = re.sub(r"\bi\b", "you", g)
    g = re.sub(r"\bmy\b", "your", g)
    g = re.sub(r"\bme\b", "you", g)
    return re.sub(r"^remind you (?:to )?", "remind you to ", g)


@skill("routine.add")
def add(s, intent):
    parsed = parse_routine(intent.slots["text"])
    if parsed is None:
        return Reply("I didn't catch the schedule or what to do. Try: every weekday at 9 am, check my email.")
    days, hour, minute, goal = parsed
    rs = routines_of(s)
    r = rs.add(goal, days, hour, minute)
    first = next_run(r, s.now())
    when_first = "today" if first.date() == s.now().date() else first.strftime("%A")
    return Reply(f"Okay. {r.when()[0].upper()}{r.when()[1:]}, I'll {_describe_goal(goal)}. "
                 f"The first time is {when_first}.")


@skill("routine.list")
def list_(s, intent):
    items = routines_of(s).all()
    if not items:
        return Reply("You don't have any routines. Try: every weekday at 9 am, check my email.")
    parts = [f"{r.when()}, {_describe_goal(r.goal)}" for r in items[:6]]
    return Reply(f"You have {len(items)} routine{'s' if len(items) > 1 else ''}: " + "; ".join(parts) + ".")


@skill("routine.delete")
def delete(s, intent):
    rs = routines_of(s)
    items = rs.all()
    if not items:
        return Reply("You don't have any routines.")
    words = set(re.findall(r"[a-z]+", (intent.slots.get("which") or "").lower())) - {
        "the", "my", "a", "routine", "routines", "one", "all", "every", "at"}
    if intent.slots.get("all") or (len(items) == 1 and not words):
        def do():
            for r in items:
                rs.delete(r.id)
            return Reply("Routine deleted." if len(items) == 1 else f"All {len(items)} routines deleted.")
        if len(items) == 1:
            return do()
        return confirm(f"Delete all {len(items)} routines?", do)
    best = max(items, key=lambda r: len(words & set(re.findall(r"[a-z]+", (r.goal + " " + r.when()).lower()))))
    if not words & set(re.findall(r"[a-z]+", (best.goal + " " + best.when()).lower())):
        return Reply("I couldn't tell which routine you meant. Say: what routines do I have, to hear them.")
    rs.delete(best.id)
    return Reply(f"Deleted the routine to {_describe_goal(best.goal)}.")
