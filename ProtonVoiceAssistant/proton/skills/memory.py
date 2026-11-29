"""Long-term memory you can manage by voice. The same facts reach the agent and the chat, so
"remember that Priya is my manager" lets "email my manager" work later."""
from __future__ import annotations

import difflib
import re

from proton.reply import Reply, confirm
from proton.skills.base import skill

MAX_FACTS = 50


def facts_store(s):
    return s.store("memory", {"facts": []})


def _first_person(fact: str) -> str:
    """"my manager is priya" -> "your manager is priya", for reading facts back."""
    swaps = {"my": "your", "i": "you", "me": "you", "mine": "yours", "i'm": "you're", "im": "you're", "am": "are"}
    return " ".join(swaps.get(w, w) for w in fact.split())


@skill("memory.add")
def add(s, intent):
    fact = intent.slots["fact"].strip().rstrip(".")
    if not fact:
        return Reply("What should I remember?")
    def put(d):
        if fact.lower() in (f.lower() for f in d["facts"]):
            return False
        d["facts"].append(fact)
        d["facts"] = d["facts"][-MAX_FACTS:]
        return True
    added = facts_store(s).update(put)
    return Reply("I'll remember that." if added else "I already knew that.")


@skill("memory.list")
def list_(s, intent):
    facts = facts_store(s).load()["facts"]
    if not facts:
        return Reply("I don't have anything saved about you yet. Say: remember that, and then the fact.")
    shown = [_first_person(f) for f in facts[-8:]]
    more = f" And {len(facts) - 8} older things." if len(facts) > 8 else ""
    return Reply("Here's what I remember: " + "; ".join(shown) + "." + more)


@skill("memory.forget")
def forget(s, intent):
    store = facts_store(s)
    facts = store.load()["facts"]
    if not facts:
        return Reply("I don't have anything saved to forget.")
    if intent.slots.get("all"):
        def do():
            store.save({"facts": []})
            return Reply("Done. I've forgotten everything you told me to remember.")
        return confirm(f"Forget all {len(facts)} things I remember about you?", do)
    what = intent.slots.get("fact", "").lower()
    words = set(re.findall(r"[a-z0-9]+", what)) - {"that", "the", "my", "about", "i", "a"}
    scored = [(len(words & set(re.findall(r"[a-z0-9]+", f.lower()))), f) for f in facts]
    score, best = max(scored)
    if score == 0:
        close = difflib.get_close_matches(what, facts, n=1, cutoff=0.5)
        if not close:
            return Reply("I couldn't find that in what I remember.")
        best = close[0]
    store.update(lambda d: d.__setitem__("facts", [f for f in d["facts"] if f != best]))
    return Reply(f"Forgotten: {_first_person(best)}.")
