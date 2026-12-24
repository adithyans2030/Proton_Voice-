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
from datetime import datetime

from proton.agent.loop import looks_multi_step
from proton.llm import OllamaBroken, RewriteFailed
from proton.nlu import followup, rules
from proton.nlu.followup import FOLLOW_UP_SECONDS
from proton.nlu.rules import Intent
from proton.persona import chat_persona, style
from proton.nlu.parse import normalize
from proton.reply import Pending, Reply, confirm
from proton.skills.base import Skills

log = logging.getLogger("proton.dialog")
# Conversation-control intents: never remembered as "the last command", never targets of shortcuts.
CONTROL = {"yes", "no", "stop", "cancel", "repeat", "thanks", "greet", "help", "shortcut.teach", "shortcut.correct",
           "shortcut.list", "shortcut.forget", "memory.recent", "memory.list"}


def _your(command: str) -> str:
    """"lock my computer" -> "lock your computer", for reading a command back."""
    return " ".join({"my": "your", "me": "you", "i": "you", "mine": "yours"}.get(w, w) for w in command.split())


# In a conversation (listening without the name), these count as talking to Nebula even if no rule knows them.
REQUEST = re.compile(r"^(?:tell|write|make|create|draft|show|find|search|look|read|open|close|play|pause|put|add|set|"
                     r"turn|switch|start|send|email|call|give|get|check|explain|describe|summari[sz]e|translate|"
                     r"calculate|convert|compare|suggest|recommend|help|teach|remember|forget|remind|save|delete|remove|"
                     r"change|move|copy|type|click|go|let's|lets|sing|define|spell|count|list|plan|book|order|"
                     r"i want|i need|i'd like|i would like)\b")
POLITE = re.compile(r"\b(?:please|(?:can|could|would|will) you)\b", re.I)
# After these the conversation is over: you said so, or music and videos would be "heard" as requests.
ENDS_CONVERSATION = {"thanks", "cancel", "stop", "music.play", "media.playpause", "media.next", "media.previous",
                     "search.youtube", "narrate.clipboard", "power.lock", "power.sleep", "power.logoff",
                     "power.shutdown", "power.restart"}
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
        self._last_cmd: Intent | None = None     # the previous command, for follow-ups
        self._last_cmd_at = -1e9
        self._last_created: list = []            # scheduler items that command created (for undo / make it ...)
        self._prev_text = ""                     # the previous thing you said (for "no, I meant ...")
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
        if self._last_intent not in CONTROL and not followup.looks_like_follow_up(text):
            self._prev_text = text                # what "no, I meant ..." will refer to
        return reply

    # ── conversation without the wake word ────────────────────────────────────

    def meant_for_me(self, raw: str) -> bool:
        """Heard while waiting for a follow-up, without the name: a request, or people talking in the room?"""
        text = normalize(raw)
        if not text:
            return False
        if self.pending is not None:
            return True
        intent = rules.parse(text)
        if intent is not None:
            return intent.name not in ("yes", "no", "greet")      # "yeah", "okay": nothing was asked
        if rules.looks_like_question(text) or REQUEST.search(text) or POLITE.search(raw):
            return True
        if len(text.split()) <= 8:                                # "and tomorrow?", "make it 15", "tell me more"
            chatting = self.clock() - self.last_chat_at < CHAT_CONTEXT_SECONDS
            if (self._last_cmd is not None and followup.looks_like_follow_up(text)) or (chatting and FOLLOW_UP.search(text)):
                return True
        return self._shortcut_for(text) is not None

    def conversation_over(self) -> bool:
        return self._last_intent in ENDS_CONVERSATION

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
        before = {i.id for i in self.skills.scheduler.list()}
        reply = self.skills.run(intent)
        if intent.name not in CONTROL:            # remembered for "and tomorrow?", "make it 15", "undo that"
            self._last_cmd = Intent(intent.name, {k: v for k, v in intent.slots.items() if k != "_raw"})
            self._last_cmd_at = self.clock()
            self._last_created = [i for i in self.skills.scheduler.list() if i.id not in before]
        return reply

    # ── shortcuts and corrections ─────────────────────────────────────────────

    def _shortcut_for(self, text: str):
        mem = self.skills.memory
        command = mem.shortcut(text) if mem is not None else None
        if not command:
            return None
        intent = rules.parse(command)
        if intent is None or intent.name in CONTROL:
            return None
        log.info("shortcut %r -> %r", text, command)
        return intent

    def _learn_shortcut(self, text: str, command: str) -> None:
        mem = self.skills.memory
        if mem is not None:
            mem.add_shortcut(text, normalize(command), "learned")

    def _teach(self, intent) -> Reply:
        """"When I say lights out, I mean lock the computer"."""
        phrase, command = normalize(intent.slots["phrase"]), normalize(intent.slots["command"])
        said = rules.parse(phrase)
        if not phrase or (said is not None and said.name in CONTROL):
            return Reply("I'd better not change what that phrase means.")
        target = rules.parse(command)
        if target is None or target.name in CONTROL:
            return Reply(f"I'm not sure what “{command}” should do, so I haven't saved that.")
        if self.skills.memory is None:
            return Reply("My memory isn't available, so I can't learn that.")
        self.skills.memory.add_shortcut(phrase, command, "taught")
        return Reply(f"Understood. When you say “{phrase}”, I'll {_your(command)}.")

    def _correct(self, intent) -> Reply:
        """"No, I meant mute": do it, and remember that the previous phrase meant this."""
        command = normalize(intent.slots["command"])
        target = self._shortcut_for(command) or rules.parse(command)
        if target is None or target.name in CONTROL:
            return self._understand(intent.slots["command"], command)   # not a command: just handle it
        prev = self._prev_text
        reply = self._run(target, command)
        learned = False
        if prev and prev != command and self.skills.memory is not None:
            self.skills.memory.add_shortcut(prev, command, "corrected")
            learned = True
        if reply.pending is None and reply.sentences is None:
            reply.text = "My mistake. " + (reply.text + " " if reply.text else "") + \
                ("I'll remember that." if learned else "")
            reply.text = reply.text.strip()
        return reply

    # ── follow-ups ────────────────────────────────────────────────────────────

    def _follow_up(self, kind: str, value, raw: str) -> Reply:
        last = self._last_cmd
        if kind == "redo":
            return self._run(Intent(last.name, dict(last.slots)), raw)
        if kind == "intent":
            return self._run(value, raw)
        if kind == "undo":
            return self._undo(last)
        # modify: replace what the previous command created
        self.skills.scheduler.remove([i.id for i in self._last_created])
        when = value.get("when")
        if last.name == "timer.set":
            new = Intent("timer.set", {"seconds": value["seconds"], "label": last.slots.get("label")})
        elif last.name == "alarm.set":
            new = Intent("alarm.set", {"text": f"on {when:%A} at {when:%H:%M}".lower()})
        else:
            slots = {"text": last.slots.get("text")}
            slots.update({"in_seconds": value["in_seconds"]} if "in_seconds" in value else
                         {"in_seconds": None, "when_text": f"on {when:%A} at {when:%H:%M}".lower()})
            new = Intent("reminder.set", slots)
        return self._run(new, raw)

    def _undo(self, last) -> Reply:
        s = self.skills
        if self._last_created and last.name in ("timer.set", "alarm.set", "reminder.set"):
            s.scheduler.remove([i.id for i in self._last_created])
            what = {"timer": "timer", "alarm": "alarm", "reminder": "reminder"}.get(self._last_created[0].kind, "that")
            self._last_created, self._last_cmd = [], None
            return Reply(f"Undone. The {what} is cancelled.")
        if last.name == "todo.add" and last.slots.get("item"):
            item = last.slots["item"].lower()
            s.store("todo", {"items": []}).update(
                lambda d: d.__setitem__("items", [i for i in d["items"] if i["text"].lower() != item]))
            self._last_cmd = None
            return Reply(f"Undone. I've taken {item} off your list.")
        if last.name == "note.add":
            store = s.store("notes", {"notes": []})
            store.update(lambda d: d["notes"].pop() if d["notes"] else None)
            self._last_cmd = None
            return Reply("Undone. That note is deleted.")
        if last.name == "calendar.add" and last.slots.get("title"):
            title = last.slots["title"]

            def drop_newest(d):
                for idx in range(len(d["events"]) - 1, -1, -1):
                    if d["events"][idx]["title"] == title:
                        del d["events"][idx]
                        return
            s.store("calendar", {"events": []}).update(drop_newest)
            for i in s.scheduler.list("reminder"):
                if i.label.startswith(title + " starts in"):
                    s.scheduler.remove([i.id])
            self._last_cmd = None
            return Reply(f"Undone. {title.capitalize()} is off your calendar.")
        return Reply("There's nothing I can undo there.")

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

        # a follow-up to the previous command: "and tomorrow?", "make it 15", "undo that", "another one"
        if self._last_cmd is not None and self.clock() - self._last_cmd_at < FOLLOW_UP_SECONDS:
            ref = datetime.fromtimestamp(self._last_created[0].due) if self._last_created else None
            fu = followup.resolve(text, self._last_cmd, self.skills.now(), ref)
            if fu is not None:
                return self._follow_up(fu[0], fu[1], raw)
        if intent and intent.name == "shortcut.teach":
            return self._teach(intent)
        if intent and intent.name == "shortcut.correct":
            return self._correct(intent)
        # a personal shortcut ("lights out" -> "lock the computer"), taught, corrected or learned
        if intent is None or intent.name not in CONTROL:
            shortcut = self._shortcut_for(text)
            if shortcut is not None:
                return self._run(shortcut, raw)

        if intent and intent.name == "repeat":
            return Reply(self.last_text or "I haven't said anything yet.")
        if intent and intent.name.startswith(("routine.", "memory.", "screen.", "camera.", "browser.")):
            return self._run(intent, raw)             # "every day at 9 ... and ..." is a routine, not a task for now;
                                                      # "summarise this page" is the screen, not a file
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
            self._learn_shortcut(text, command)
            return self._run(rewritten, command)      # "how's it looking outside" -> "what's the weather"
        if kind == "command" and rewritten and rewritten.name in WRITES_NEED_ASKING and not ASKED_TO_WRITE.search(text):
            log.info("ignoring rewrite to %s: the user didn't ask for one", rewritten.name)
            rewritten = None       # "I start work at 9" is a fact about you, not "add work to my calendar"
        if kind == "command" and rewritten:
            if rewritten.name not in ("yes", "no", "stop", "cancel", "repeat"):
                if rewritten.name in RISKY_AFTER_REWRITE:
                    return confirm(f"Just to check, you want me to {command}?", lambda: self._run(rewritten, command),
                                   on_no="Okay, I won't.")
                self._learn_shortcut(text, command)   # next time: instant, exact, no model needed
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
