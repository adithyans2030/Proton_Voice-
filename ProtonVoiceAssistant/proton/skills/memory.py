"""Memory by voice: remember, recall past conversations, see what was learned, forget, pause.

Facts and history live in proton.memory.store.MemoryStore; the same facts reach chat and the agent.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from proton.reply import Reply, confirm
from proton.skills.base import skill


def _first_person(fact: str) -> str:
    """"my manager is priya" -> "your manager is priya", for reading facts back."""
    swaps = {"my": "your", "i": "you", "me": "you", "mine": "yours", "i'm": "you're", "im": "you're", "am": "are",
             "myself": "yourself", "i've": "you've", "i'd": "you'd"}
    return " ".join(swaps.get(w.lower(), w) for w in fact.split())


def _mem(s):
    if s.memory is None:
        raise RuntimeError("memory not configured")
    return s.memory


@skill("memory.add")
def add(s, intent):
    fact = intent.slots["fact"].strip()
    if not fact:
        return Reply("What should I remember?")
    _, new = _mem(s).add_fact(fact, "told")
    return Reply("I'll remember that." if new else "I already knew that.")


@skill("memory.list")
def list_(s, intent):
    facts = _mem(s).facts()
    if not facts:
        return Reply("I don't have anything saved about you yet. Say: remember that, and then the fact.")
    shown = [_first_person(r["text"]) for r in facts[:8]]
    more = f" And {len(facts) - 8} more." if len(facts) > 8 else ""
    return Reply("Here's what I remember: " + "; ".join(shown) + "." + more)


@skill("memory.recent")
def recent(s, intent):
    learner = s.learner
    if learner is not None and learner.recent:
        items = learner.recent[-5:]
    else:
        items = [r["text"] for r in _mem(s).facts(limit=5, source="learned")]
    if not items:
        return Reply("I haven't picked up anything new about you yet.")
    return Reply("Recently I learned: " + "; ".join(_first_person(t) for t in items) + ".")


@skill("memory.forget")
def forget(s, intent):
    mem = _mem(s)
    facts = mem.facts()
    if not facts:
        return Reply("I don't have anything saved to forget.")
    if intent.slots.get("all"):
        def do():
            mem.clear_facts()
            if s.learner is not None:
                s.learner.recent.clear()
            return Reply("Done. I've forgotten everything I knew about you.")
        return confirm(f"Forget all {len(facts)} things I remember about you?", do)
    what = intent.slots.get("fact", "")
    if re.fullmatch(r"(?:that|this|it|what you just learned|the last thing)", what.strip()) and s.learner and s.learner.recent:
        what = s.learner.recent[-1]
    hits = mem.similar_facts(what, k=1)
    if not hits or hits[0][2] < 0.34:
        return Reply("I couldn't find that in what I remember.")
    fid, text, _ = hits[0]
    mem.delete_fact(fid)
    if s.learner is not None and text in s.learner.recent:
        s.learner.recent.remove(text)
    return Reply(f"Forgotten: {_first_person(text)}.")


@skill("shortcut.list")
def shortcut_list(s, intent):
    rows = _mem(s).shortcuts()
    if not rows:
        return Reply("I haven't learned any shortcuts yet. Teach me one: when I say lights out, I mean lock the computer.")
    shown = [f"“{r['phrase']}” means {r['command']}" for r in rows[:6]]
    more = f" And {len(rows) - 6} more." if len(rows) > 6 else ""
    return Reply(f"I know {len(rows)} shortcut{'s' if len(rows) > 1 else ''}: " + "; ".join(shown) + "." + more)


@skill("shortcut.forget")
def shortcut_forget(s, intent):
    phrase = intent.slots.get("phrase", "")
    if not phrase:
        return Reply("Which shortcut should I forget?")
    gone = _mem(s).delete_shortcut(phrase)
    return Reply(f"Forgotten: “{gone}”." if gone else "I don't have a shortcut like that.")


@skill("memory.pause")
def pause(s, intent):
    _mem(s).set_paused(True)
    return Reply("Okay, I've stopped remembering. I won't save our conversations or learn anything until you say: "
                 "start remembering.")


@skill("memory.resume")
def resume(s, intent):
    _mem(s).set_paused(False)
    return Reply("I'm remembering again.")


def time_range(text: str, now: datetime) -> tuple[datetime | None, datetime | None]:
    today = datetime.combine(now.date(), datetime.min.time())
    if "yesterday" in text:
        return today - timedelta(days=1), today
    if re.search(r"\btoday\b|\bthis morning\b|\bearlier\b", text):
        return today, None
    if "last week" in text:
        return today - timedelta(days=today.weekday() + 7), today - timedelta(days=today.weekday())
    if "this week" in text:
        return today - timedelta(days=today.weekday()), None
    if "last month" in text:
        return today - timedelta(days=31), today
    m = re.search(r"\bon (monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", text)
    if m:
        target = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"].index(m.group(1))
        back = (today.weekday() - target) % 7 or 7
        start = today - timedelta(days=back)
        return start, start + timedelta(days=1)
    return None, None


def _topic(text: str) -> str:
    t = re.sub(r"\b(?:what|did|do|i|we|you|ask|asked|tell|told|say|said|talk|talked|discuss|discussed|about|"
               r"yesterday|today|earlier|last|this|week|month|on|monday|tuesday|wednesday|thursday|friday|"
               r"saturday|sunday|remember|was|were|the|that|when|suggest|suggested|recommend|recommended|"
               r"mention|mentioned|me|to|morning)\b", " ", text)
    return re.sub(r"\s+", " ", t).strip()


@skill("memory.recall")
def recall(s, intent):
    mem = _mem(s)
    text = intent.slots.get("query", "")
    since, until = time_range(text, s.now())
    topic = _topic(text)
    rows = mem.search_turns(topic, since, until, k=6) if topic else mem.turns(since, until, limit=6)
    rows = [r for r in rows if "memory.recall" not in r["kind"]]
    if not rows:
        when = "then" if since else "about that"
        return Reply(f"I don't have any conversations {when} in my memory.")
    rows = sorted(rows, key=lambda r: r["ts"])
    snippets = "\n".join(f"{r['ts'][:16]} user: {r['user']} | you: {r['reply'][:200]}" for r in rows)
    if s.llm is not None:
        try:
            answer = s.llm.generate(
                "You are a voice assistant answering a question about your past conversations with the user, "
                "using ONLY the snippets given. Answer in one to three short spoken sentences. Refer to the user as "
                "'you'. If the snippets don't answer it, say you don't remember.", f"Snippets:\n{snippets}\n\n"
                f"Question: {intent.slots.get('_raw') or text}", num_predict=150, timeout=60)
            return Reply(answer.strip())
        except Exception:
            pass
    first = rows[0]
    return Reply(f"On {datetime.fromisoformat(first['ts']).strftime('%A at %I:%M %p').replace(' 0', ' ')}, you asked: "
                 f"{first['user']}. I said: {first['reply'][:150]}")
