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

from proton.agent.loop import looks_multi_step
from proton.llm import OllamaBroken, RewriteFailed
from proton.nlu import rules
from proton.persona import chat_persona, style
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
# The LLM may only turn a sentence into one of these if the user's own words ask for it.
WRITES_NEED_ASKING = {"calendar.add", "todo.add", "reminder.set", "alarm.set", "note.add", "timer.set",
                      "routine.add", "memory.add"}
ASKED_TO_WRITE = re.compile(r"\b(?:remind|reminder|alarm|wake|calendar|schedule|book|meeting|appointment|event|"
                            r"note|jot|write down|list|to do|todo|add|put|save|set|timer|countdown|remember|"
                            r"don't let me forget|dont let me forget)\b")
RISKY_AFTER_REWRITE = {"power.shutdown", "power.restart", "power.sleep", "power.logoff", "email.send", "app.close",
                       "todo.clear", "recycle.empty", "radio.set", "code.run", "type.text"}


class Dialog:
    def __init__(self, skills: Skills, llm=None, clock=time.monotonic, agent=None):
        self.skills, self.llm, self.clock, self.agent = skills, llm, clock, agent
        self.pending: Pending | None = None
        self.pending_at = 0.0
        self._last_intent: str | None = None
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
        self._last_intent = None
        reply = self._understand(raw, text)
        settings = self.skills.settings
        if settings.persona == "butler" and reply.sentences is None and reply.text:
            reply.text = style(reply.text, self._last_intent, settings.address)
            if reply.pending is not None:
                reply.pending.prompt = reply.text
        if reply.pending is not None:
            self.pending = reply.pending
            self.pending_at = self.clock()
        if reply.text and reply.sentences is None:
            self.last_text = reply.text
            self.skills.state["last_text"] = reply.text
        if reply.sentences is not None:           # streamed: remember it once it has all been said
            reply.sentences = self._remembered(raw, reply.sentences, reply.kind)
        else:
            self._remember_turn(raw, reply.text, reply.kind)
        return reply

    # ── memory ────────────────────────────────────────────────────────────────

    def _remembered(self, raw: str, sentences, kind: str):
        said = []
        for s in sentences:
            said.append(s)
            yield s
        self._remember_turn(raw, " ".join(said), kind)

    def _remember_turn(self, raw: str, reply_text: str, kind: str) -> None:
        """Log the exchange, and let the learner look for lasting facts in conversational turns."""
        mem = self.skills.memory
        actions = "; ".join(self.skills.state.pop("agent_actions", []))
        try:
            if mem is not None:
                mem.log_turn(raw, reply_text, kind, actions)
            if self.skills.learner is not None and kind in ("chat", "agent"):
                self.skills.learner.observe(raw, reply_text)
        except Exception:
            log.exception("could not store the conversation in memory")

    def _memories_for(self, raw: str) -> list[str]:
        """What chat should know right now: related facts, and related things said in past conversations."""
        mem = self.skills.memory
        if mem is None:
            return []
        try:
            facts = mem.relevant_facts(raw)
            past = [f"On {r['ts'][:10]} the user said \"{r['user'][:120]}\" and you answered \"{r['reply'][:160]}\""
                    for r in mem.search_turns(raw, k=2, min_score=0.7) if r["kind"] in ("chat", "agent")]
            return facts + past
        except Exception:
            log.exception("memory recall failed")
            return []

    def set_pending(self, pending: Pending) -> None:
        """Something running in the background (the agent) needs a yes/no from the user."""
        self.pending = pending
        self.pending_at = self.clock()

    def clear_pending(self) -> None:
        """The user didn't answer Proton's question (the follow-up listening timed out)."""
        self.pending = None

    def _run(self, intent, raw: str) -> Reply:
        self._last_intent = intent.name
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
        if intent and intent.name.startswith(("routine.", "memory.")):
            return self._run(intent, raw)             # "every day at 9 ... and ..." is a routine, not a task for now
        if self.agent is not None and looks_multi_step(text) and self.agent.ready():
            return self.agent.start(raw)              # several steps: let the agent plan and use tools
        if intent:
            return self._run(intent, raw)

        recent_chat = self.clock() - self.last_chat_at < CHAT_CONTEXT_SECONDS
        follow_up = recent_chat and FOLLOW_UP.search(text)
        if rules.looks_like_question(text) or follow_up or self.llm is None:
            return self._chat(raw)

        try:
            kind, command = self.llm.rewrite(raw)
        except RewriteFailed:
            return self._chat(raw)          # the model is up but gave nothing usable twice: just answer it
        except Exception as exc:
            log.warning("LLM rewrite failed: %s", exc)
            return Reply(str(exc)) if isinstance(exc, OllamaBroken) else self._llm_down()
        log.info("LLM rewrite: %s %r", kind, command)
        rewritten = rules.parse(normalize(command)) if command else None
        if kind == "question" and rewritten and rewritten.name in READ_ONLY:
            return self._run(rewritten, command)      # "how's it looking outside" -> "what's the weather"
        if kind == "command" and rewritten and rewritten.name in WRITES_NEED_ASKING and not ASKED_TO_WRITE.search(text):
            log.info("ignoring rewrite to %s: the user didn't ask for one", rewritten.name)
            rewritten = None       # "I start work at 9" is a fact about you, not "add work to my calendar"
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
        memories = self._memories_for(raw)
        s = self.skills.settings
        persona = chat_persona(s.address, s.user_name) if s.persona == "butler" else ""

        def sentences():
            spoken = []
            try:
                for s in self.llm.chat_stream(history, user_name=user_name, now=self.skills.now(), facts=memories,
                                              persona=persona):
                    spoken.append(s)
                    yield s
            except Exception as exc:
                log.warning("LLM chat failed: %s", exc)
                if not spoken:
                    yield str(exc) if isinstance(exc, OllamaBroken) else \
                        "Sorry, my language model isn't responding. Is Ollama running?"
                    return
            answer = " ".join(spoken)
            self.history.append({"role": "assistant", "content": answer})
            self.last_text = answer
            self.last_chat_at = self.clock()

        return Reply(sentences=sentences(), kind="chat")
