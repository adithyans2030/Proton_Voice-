"""Dialog manager: one utterance in, one Reply out.

Order of understanding:
  1. If Proton asked something (a yes/no or a missing detail), the utterance answers that.
  2. The rules (instant, exact).
  3. Questions, or a follow-up to a chat answer, go straight to the LLM chat.
  4. Otherwise the LLM rewrites the request into a standard command and the rules parse that;
     if that still fails, the LLM answers it as chat.
"""
from __future__ import annotations

import logging
import re
import time

from proton.nlu import rules
from proton.nlu.parse import normalize
from proton.reply import Pending, Reply, confirm
from proton.skills.base import Skills

log = logging.getLogger("proton.dialog")
CHAT_MEMORY_TURNS = 6
PENDING_SECONDS = 30         # a question Proton asked expires after this long
CHAT_CONTEXT_SECONDS = 120   # a follow-up within this long after a chat answer continues the chat
FOLLOW_UP = re.compile(r"^(?:and|but|so|what about|how about|tell me more|more|go on|really|"
                       r"(?:and )?(?:it|that|this|they|he|she|those)\b)")
# When the LLM calls something a question but its suggested command is one of these (they only read
# information, never change anything), answering with the skill beats a made-up chat answer.
READ_ONLY = {"weather.get", "time.now", "date.today", "joke", "volume.get", "system.status", "system.battery",
             "calendar.list", "todo.list", "timer.remaining", "alarm.list", "reminder.list", "note.read",
             "email.check", "window.active", "help", "news.get", "net.ip", "net.status", "system.uptime",
             "system.top", "briefing", "calc.math", "calc.convert", "random.coin"}
RISKY_AFTER_REWRITE = {"power.shutdown", "power.restart", "power.sleep", "power.logoff", "email.send", "app.close",
                       "todo.clear", "recycle.empty", "radio.set", "code.run", "type.text"}


class Dialog:
    def __init__(self, skills: Skills, llm=None, clock=time.monotonic):
        self.skills, self.llm, self.clock = skills, llm, clock
        self.pending: Pending | None = None
        self.pending_at = 0.0
        self.history: list[dict] = []
        self.last_text = ""
        self.last_chat_at = -1e9

    def handle(self, raw: str) -> Reply:
        raw = raw.strip()
        text = normalize(raw)
        log.info("heard %r -> %r", raw, text)
        if not text:
            return Reply("")
        if self.pending is not None and self.clock() - self.pending_at > PENDING_SECONDS:
            self.pending = None      # an old unanswered question must not swallow a new command
        reply = self._understand(raw, text)
        if reply.pending is not None:
            self.pending = reply.pending
            self.pending_at = self.clock()
        if reply.text and reply.sentences is None:
            self.last_text = reply.text
            self.skills.state["last_text"] = reply.text
        return reply

    def clear_pending(self) -> None:
        """The user didn't answer Proton's question (the follow-up listening timed out)."""
        self.pending = None

    def _run(self, intent, raw: str) -> Reply:
        intent.slots.setdefault("_raw", raw)   # some skills need your exact words (typing, dictation)
        return self.skills.run(intent)

    # ── internals ─────────────────────────────────────────────────────────────

    def _understand(self, raw: str, text: str) -> Reply:
        intent = rules.parse(text)

        if self.pending is not None:
            pending, self.pending = self.pending, None
            if intent and intent.name in ("stop", "cancel"):
                return self.skills.run(intent) if intent.name == "stop" else Reply("Okay.")
            if pending.kind == "confirm":
                if intent and intent.name == "yes":
                    return pending.on_yes()
                if intent and intent.name == "no":
                    return Reply(pending.on_no)
                if intent and intent.name not in ("repeat", "thanks", "greet"):
                    return self._run(intent, raw)   # a new command instead of an answer: drop the question
                if pending.retries > 0:
                    pending.retries -= 1
                    return Reply("Sorry, was that a yes or a no?", pending=pending)
                return Reply("I'll take that as a no.")
            if pending.kind == "slot" and pending.fill:
                return pending.fill(raw, text)

        if intent and intent.name == "repeat":
            return Reply(self.last_text or "I haven't said anything yet.")
        if intent:
            return self._run(intent, raw)

        recent_chat = self.clock() - self.last_chat_at < CHAT_CONTEXT_SECONDS
        follow_up = recent_chat and FOLLOW_UP.search(text)
        if rules.looks_like_question(text) or follow_up or self.llm is None:
            return self._chat(raw)

        try:
            kind, command = self.llm.rewrite(raw)
        except Exception as exc:
            log.warning("LLM rewrite failed: %s", exc)
            return self._llm_down()
        log.info("LLM rewrite: %s %r", kind, command)
        rewritten = rules.parse(normalize(command)) if command else None
        if kind == "question" and rewritten and rewritten.name in READ_ONLY:
            return self._run(rewritten, command)      # "how's it looking outside" -> "what's the weather"
        if kind == "command" and rewritten:
            if rewritten.name not in ("yes", "no", "stop", "cancel", "repeat"):
                if rewritten.name in RISKY_AFTER_REWRITE:
                    return confirm(f"Just to check, you want me to {command}?", lambda: self._run(rewritten, command),
                                   on_no="Okay, I won't.")
                return self._run(rewritten, command)
        return self._chat(raw)

    def _llm_down(self) -> Reply:
        return Reply("I didn't understand that, and my language model isn't running, so I can't work it out. "
                     "Is Ollama started?")

    def _chat(self, raw: str) -> Reply:
        if self.llm is None:
            return self._llm_down()
        self.history.append({"role": "user", "content": raw})
        self.history = self.history[-CHAT_MEMORY_TURNS * 2:]
        self.last_chat_at = self.clock()
        user_name = self.skills.settings.user_name
        history = list(self.history)

        def sentences():
            spoken = []
            try:
                for s in self.llm.chat_stream(history, user_name=user_name, now=self.skills.now()):
                    spoken.append(s)
                    yield s
            except Exception as exc:
                log.warning("LLM chat failed: %s", exc)
                if not spoken:
                    yield "Sorry, my language model isn't responding. Is Ollama running?"
                    return
            answer = " ".join(spoken)
            self.history.append({"role": "assistant", "content": answer})
            self.last_text = answer
            self.last_chat_at = self.clock()

        return Reply(sentences=sentences(), kind="chat")
