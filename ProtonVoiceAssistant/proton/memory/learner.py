"""Learning as you talk: after a conversation, pick out lasting facts about you and save them.

Runs in the background after Proton has answered, so it never slows a reply. It only looks at turns where
you said something about yourself (first person), skips anything secret-looking, merges with what it
already knows (an updated fact replaces the old one), and tells you in the speech bubble what it learned.
"""
from __future__ import annotations

import logging
import re
import threading
from typing import Callable

log = logging.getLogger("proton.learner")

FIRST_PERSON = re.compile(r"\b(?:i|i'm|im|i've|i'd|my|me|mine|we|our|us)\b", re.I)
SECRET = re.compile(r"\b(?:password|passcode|pass code|pin|otp|one time|cvv|card number|credit card|debit card|"
                    r"account number|bank account|ifsc|aadhaa?r|pan (?:card|number)|ssn|social security|login|"
                    r"username|secret|api key|token)\b|\b\d{6,}\b", re.I)

SYSTEM = """You maintain a personal assistant's long-term memory about its user.
From the USER'S MESSAGE ONLY, list every lasting fact worth remembering for future conversations: facts about
the user, the people in their life, their preferences, routines, work, studies, plans and important dates.
A message can hold several facts; give each separately. Write each in the user's own voice, first person, one
short sentence. Example: from "my friend Rohan's wedding is on 12 May and he lives in Pune" you would list
"My friend Rohan's wedding is on 12 May" and "My friend Rohan lives in Pune".
Dates (birthdays, anniversaries, exams, deadlines) are especially important: never leave them out.
Do NOT include: advice or suggestions, general knowledge, things only true right now ("I'm hungry", "I'm tired"),
or secrets (passwords, codes, card or account numbers).
Set "replaces" to a KNOWN fact's id ONLY when the new fact is a newer version of that same fact (same subject,
changed value, e.g. a new job replacing the old job); otherwise 0.
If there is nothing worth remembering, return an empty list. Most messages have nothing."""
SAME_SUBJECT = 0.6      # an "update" must be at least this close in meaning to the fact it replaces

SCHEMA = {"type": "object", "properties": {"facts": {"type": "array", "items": {
    "type": "object", "properties": {"text": {"type": "string"}, "replaces": {"type": "integer"}},
    "required": ["text", "replaces"]}}}, "required": ["facts"]}


# Starts as a question. ("My sister's birthday is on 3 March, can you help me plan?" still has a fact in it.)
QUESTION = re.compile(r"^(?:what|why|how|who|whom|whose|when|where|which|is|are|was|were|do|does|did|can|"
                      r"could|should|would|will|shall)\b", re.I)


def worth_checking(user_text: str) -> bool:
    """Only statements about yourself: "My sister's birthday is ...", not "What should I get my sister?"."""
    text = user_text.strip()
    words = text.split()
    return len(words) >= 4 and bool(FIRST_PERSON.search(text)) and not QUESTION.search(text)


def clean_fact(text: str) -> str | None:
    text = re.sub(r"\s+", " ", str(text)).strip().strip('"').rstrip(".")
    if not (8 <= len(text) <= 200) or text.endswith("?") or SECRET.search(text):
        return None
    return text


class Learner:
    def __init__(self, store, llm, model: str, notify: Callable[[str], None] = lambda t: None, enabled: bool = True):
        self.store, self.llm, self.model, self.notify, self.enabled = store, llm, model, notify, enabled
        self.recent: list[str] = []          # facts learned this session, newest last
        self._lock = threading.Lock()

    def observe(self, user_text: str, reply: str, background: bool = True) -> None:
        if not self.enabled or self.llm is None or self.store.paused or not worth_checking(user_text):
            return
        if background:
            threading.Thread(target=self.learn, args=(user_text, reply), name="learn", daemon=True).start()
        else:
            self.learn(user_text, reply)

    def learn(self, user_text: str, reply: str) -> list[str]:
        with self._lock:                     # one at a time: keeps the model and memory consistent
            try:
                known = self.store.similar_facts(user_text, k=5)
                known_text = "\n".join(f"[{i}] {t}" for i, t, _ in known) or "(none)"
                # the assistant's reply is deliberately NOT shown: facts must come from the user, not from advice
                prompt = f"KNOWN facts:\n{known_text}\n\nUSER'S MESSAGE: {user_text}"
                found = self.llm.structured(SYSTEM, prompt, SCHEMA, model=self.model).get("facts", [])
            except Exception as exc:
                log.warning("learning skipped: %s", exc)
                return []
            known_ids = {i for i, _, _ in known}
            learned = []
            for item in found[:3]:
                text = clean_fact(item.get("text", ""))
                if not text:
                    continue
                replaces = item.get("replaces") or 0
                if replaces in known_ids:
                    old = next(t for i, t, _ in known if i == replaces)
                    if old.lower() == text.lower():
                        continue
                    if self.store.closeness(old, text) >= SAME_SUBJECT:   # really the same fact, newer version
                        self.store.update_fact(replaces, text)
                        learned.append(f"Updated: {text}.")
                        continue
                    log.info("not replacing %r with unrelated %r; keeping both", old, text)
                _, new = self.store.add_fact(text, source="learned")
                if new:
                    learned.append(f"Remembered: {text}.")
            for line in learned:
                log.info("learned %s", line)
                self.recent.append(line.split(": ", 1)[1].rstrip("."))
            self.recent = self.recent[-20:]
            if learned:
                self.notify(" ".join(learned))
            return learned
