"""The voice loop: idle -> (wake word) listening -> thinking -> speaking -> idle, like an Echo.

One thread reads the microphone and does wake-word / endpoint detection (every 80 ms).
Transcription, understanding and speaking run on a worker thread so the wake word keeps working
while Nebula talks: saying "Hey Nebula" mid-answer (barge-in) silences it and starts listening.
"Nebula, what time is it?" in one breath skips the listening step: the wake detector already heard it.

Conversation: after an answer it goes on listening for follow_up_seconds, so the next request needs no name.
Speech that doesn't sound meant for Nebula (dialog.meant_for_me) is ignored, and doesn't extend that time.

Every request's timings (listening, transcription, understanding, time to first word) go to the log and
to logs/timings.jsonl; scripts/timing_report.py summarises them.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Iterable

import numpy as np

from proton.audio import Endpointer
from proton.dialog import Dialog
from proton.nlu.parse import say_time
from proton.reply import Reply
from proton.scheduler import Item
from proton.wake import match_wake

log = logging.getLogger("proton.engine")

IDLE, LISTENING, THINKING, SPEAKING, SLEEPING = "idle", "listening", "thinking", "speaking", "sleeping"
RING_SECONDS = 60
WAKE_COOLDOWN = 1.0          # ignore further detections this long after one
LEAD_IN = 8                  # frames (0.64 s) kept from before you start talking


@dataclass
class Timing:
    """One request, in perf_counter seconds."""
    woke: float
    heard: float | None = None          # you stopped talking
    stt: float = 0.0                    # seconds spent transcribing
    understood: float | None = None     # an answer (or its first sentence) was ready
    first_speech: float | None = None   # Nebula started speaking
    done: float | None = None
    one_breath: bool = False
    follow_up: bool = False

    def summary(self) -> dict:
        def gap(a, b):
            return round(b - a, 2) if a is not None and b is not None else None
        return {"listening": gap(self.woke, self.heard), "stt": round(self.stt, 2),
                "understand": gap((self.heard or self.woke) + self.stt, self.understood),
                "first_word": gap(self.heard, self.first_speech),   # the delay you feel: you stop -> Nebula starts
                "total": gap(self.woke, self.done), "one_breath": self.one_breath, "follow_up": self.follow_up}


class Engine:
    def __init__(self, *, settings, dialog: Dialog, speaker, wake, vad, stt, sounds,
                 on_state: Callable[[str], None] = lambda s: None,
                 on_text: Callable[[str, float], None] = lambda t, secs: None,
                 on_ui: Callable[[str], None] = lambda view: None):
        self.settings, self.dialog, self.speaker = settings, dialog, speaker
        self.wake, self.vad, self.stt, self.sounds = wake, vad, stt, sounds
        self.on_state, self.on_text, self.on_ui = on_state, on_text, on_ui
        self.state = IDLE
        self._lock = threading.RLock()
        self._turn = 0                     # bumped on every barge-in; stale workers check it and stop
        self._buffer: list[np.ndarray] = []
        self._endpointer: Endpointer | None = None
        self._timing = Timing(woke=time.perf_counter())
        self._follow_up = False
        self._open_until: float | None = None    # conversation: when it goes back to needing the name
        self._last_wake = 0.0
        self._ringing_until = 0.0
        self._paused = False
        self.wake_cooldown = WAKE_COOLDOWN
        self.routine_runner = None          # proton.routines.RoutineRunner, set by the app
        self.stopped = threading.Event()

    # ── state ────────────────────────────────────────────────────────────────

    def _set(self, state: str) -> None:
        with self._lock:
            self.state = state
        self.on_state(SLEEPING if self._paused and state == IDLE else state)

    def pause(self) -> None:
        self._paused = True
        self.interrupt()
        self._set(SLEEPING)

    def resume(self) -> None:
        self._paused = False
        self._set(IDLE)

    def interrupt(self) -> None:
        """Silence everything: speech, ringing, and any answer still being worked out."""
        with self._lock:
            self._turn += 1
        self.speaker.stop()
        self.stop_ringing()

    # ── microphone loop ──────────────────────────────────────────────────────

    def run(self, frames: Iterable[np.ndarray]) -> None:
        for frame in frames:
            if self.stopped.is_set():
                break
            if self._paused:
                continue
            self.process_frame(frame)
            if self._ringing_until and time.monotonic() > self._ringing_until:
                self.stop_ringing()

    def process_frame(self, frame: np.ndarray) -> None:
        state = self.state
        if state == LISTENING:
            self._buffer.append(frame)
            result = self._endpointer.feed(self.vad.prob(frame))
            if result == "done":
                audio = np.concatenate(self._buffer)
                self._buffer = []
                self._timing.heard = time.perf_counter()
                self._set(THINKING)
                turn = self._turn
                threading.Thread(target=self._respond, args=(audio, turn, self._timing), name="respond",
                                 daemon=True).start()
            elif result == "waiting":
                del self._buffer[:-LEAD_IN]
            elif result == "timeout":
                self._buffer = []
                if not self._follow_up:
                    self.sounds.play("close")
                self.dialog.clear_pending()   # nobody answered; don't treat the next command as the answer
                self._set(IDLE)
            return

        hit = self.wake.detect(frame, speaking=state == SPEAKING)
        now = time.monotonic()
        if hit is not None and now - self._last_wake >= self.wake_cooldown:
            self._last_wake = now
            log.info("wake word (%.2f) in state %s%s", hit.score, state,
                     f", with the request {hit.command!r}" if hit.command else "")
            self.wake.reset()
            self.interrupt()
            if hit.command:                         # "Nebula, what time is it?": already heard, answer straight away
                now_pc = time.perf_counter()
                timing = Timing(woke=now_pc, heard=now_pc, one_breath=True)
                self.sounds.play("wake")
                self._set(THINKING)
                threading.Thread(target=self._respond_one_breath, args=(hit, self._turn, timing),
                                 name="respond", daemon=True).start()
            else:
                self.start_listening()

    def _converse(self) -> None:
        """Go on listening after an answer, without the wake word."""
        seconds = self.settings.follow_up_seconds
        self.start_listening(follow_up=True, timeout=seconds, open_until=time.monotonic() + seconds)

    def start_listening(self, follow_up: bool = False, timeout: float | None = None,
                        open_until: float | None = None) -> None:
        if not follow_up:
            self.sounds.play("wake")
        self._timing = Timing(woke=time.perf_counter(), follow_up=follow_up)
        self.vad.reset()
        self._buffer = []
        self._follow_up, self._open_until = follow_up, open_until
        self._endpointer = Endpointer(start_timeout=timeout or (6.0 if follow_up else 5.0))
        self._set(LISTENING)

    # ── worker ───────────────────────────────────────────────────────────────

    def _respond(self, audio: np.ndarray, turn: int, timing: Timing | None = None) -> None:
        timing = timing or Timing(woke=time.perf_counter(), heard=time.perf_counter())
        try:
            t0 = time.perf_counter()
            text = self.stt.transcribe(audio)
            timing.stt = time.perf_counter() - t0
            if turn != self._turn:
                return
            if self._open_until is not None:             # nobody said the name: was that for me?
                if getattr(self.stt, "dropped", "") in ("thank you", "bye"):
                    self._set(IDLE)      # perhaps you, perhaps only noise: end the conversation, but say nothing
                    return
                woke, rest = match_wake(text, self.settings.wake_phrase)
                if woke and not rest:
                    self.start_listening()
                    return
                if not woke and not self.dialog.meant_for_me(text):
                    log.info("ignored %d characters of speech that weren't for me", len(text))
                    left = self._open_until - time.monotonic()
                    if left > 1:
                        self.start_listening(follow_up=True, timeout=left, open_until=self._open_until)
                    else:
                        self._set(IDLE)
                    return
                text = rest or text
            log.info("transcribed in %.2fs: %r", timing.stt, text)
            if not text:
                if not self._follow_up:
                    self.sounds.play("close")
                self._set(IDLE)
                return
            self._respond_text(text, turn, timing)
        except Exception:
            log.exception("failed to respond")
            self.sounds.play("error")
            self._set(IDLE)

    def _respond_one_breath(self, hit, turn: int, timing: Timing) -> None:
        """The wake detector's model is small: let the real recogniser hear the request too."""
        command = hit.command
        if hit.audio is not None:
            try:
                t0 = time.perf_counter()
                woke, rest = match_wake(self.stt.transcribe(hit.audio), self.settings.wake_phrase)
                timing.stt = time.perf_counter() - t0
                if woke and rest:
                    log.info("heard again in %.2fs: %r", timing.stt, rest)
                    command = rest
            except Exception:
                log.exception("couldn't listen to the request again")
            if turn != self._turn:
                return
        self._respond_text(command, turn, timing)

    def _respond_text(self, text: str, turn: int, timing: Timing) -> None:
        try:
            self.on_text(f"“{text}”", 4)
            reply = self.dialog.handle(text)
            if reply.sentences is None:
                timing.understood = time.perf_counter()
            self._deliver(reply, turn, timing, text)
        except Exception:
            log.exception("failed to respond")
            self.sounds.play("error")
            self._set(IDLE)

    def _log_timing(self, timing: Timing, text: str, kind: str) -> None:
        timing.done = timing.done or time.perf_counter()
        s = timing.summary()
        log.info("timing [%s]%s listening %ss | stt %ss | understand %ss | first word %ss after you stopped | total %ss",
                 kind, " one-breath" if s["one_breath"] else "", s["listening"], s["stt"], s["understand"],
                 s["first_word"], s["total"])
        try:
            path = self.settings.logs_dir / "timings.jsonl"
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"at": datetime.now().isoformat(timespec="seconds"), "kind": kind,
                                    "text": text[:120], **s}) + "\n")
        except OSError:
            log.warning("could not write timings.jsonl")

    def _deliver(self, reply: Reply, turn: int, timing: Timing | None = None, text: str = "") -> None:
        timing = timing or Timing(woke=time.perf_counter())
        if reply.action == "stop":
            self.interrupt()
            self._set(IDLE)
            return
        if reply.action in ("console", "compact", "hologram", "hologram_off") or (reply.action or "").startswith("holo."):
            self.on_ui(reply.action)
        spoken = []
        if reply.sentences is not None:
            for sentence in reply.sentences:
                if turn != self._turn:
                    return
                if not spoken:
                    timing.understood = timing.first_speech = time.perf_counter()
                    self._set(SPEAKING)
                spoken.append(sentence)
                self.on_text(" ".join(spoken), 12)
                self.speaker.say(sentence)
        elif reply.text:
            if turn != self._turn:
                return
            timing.first_speech = time.perf_counter()
            self._set(SPEAKING)
            self.on_text(reply.text, max(6, len(reply.text) / 12))
            self.speaker.say(reply.text)
        while self.speaker.speaking and turn == self._turn:
            time.sleep(0.05)
        if turn != self._turn:
            return
        self._log_timing(timing, text, reply.kind if (reply.text or spoken) else "silent")
        if reply.action == "sleep":
            self.pause()
            return
        if reply.expects_answer or (reply.sentences is not None and self.dialog.pending is not None):
            self.start_listening(follow_up=True)      # a question, possibly asked mid-task by the agent
        elif self.settings.follow_up_seconds > 0 and (reply.text or spoken) and not self.dialog.conversation_over():
            self._converse()
        else:
            self._set(IDLE)

    def _busy(self) -> bool:
        """You are talking to it, or it to you (not: just waiting to see if you say more)."""
        if self.state == LISTENING and self._open_until is not None and not self._endpointer.started:
            return False
        return self.state in (LISTENING, THINKING, SPEAKING)

    def say(self, text: str, seconds: float = 8) -> None:
        """Speak something Proton starts on its own (reminders, routines, start-up notices).
        If you're talking to Proton right then, it waits (up to a minute) instead of talking over you."""
        def run():
            deadline = time.monotonic() + 60
            while self._busy() and time.monotonic() < deadline:
                time.sleep(0.25)
            if self._busy() or self._paused:
                return  # still busy (or muted): the bubble already shows it
            turn = self._turn
            self._set(SPEAKING)
            self.speaker.say(text)
            while self.speaker.speaking and turn == self._turn:
                time.sleep(0.05)
            if turn == self._turn and self.state == SPEAKING:
                self._set(IDLE)
        self.on_text(text, seconds)
        threading.Thread(target=run, name="announce", daemon=True).start()

    # ── timers, alarms, reminders ────────────────────────────────────────────

    def on_due(self, item: Item) -> None:
        if item.kind == "routine":
            if self.routine_runner is not None:
                self.routine_runner.on_due(item)
            return
        if item.kind == "reminder":
            self.sounds.play("reminder")
            time.sleep(1.0)
            self.say(f"Reminder: {item.label.removeprefix('that ')}.", seconds=30)
            return
        self.dialog.skills.state["last_rang"] = (item, time.time())   # for "snooze"
        what = f"Your {item.label} timer is done." if item.kind == "timer" and item.label else \
            "Your timer is done." if item.kind == "timer" else "It's " + datetime.now().strftime("%I:%M %p").lstrip("0") + "."
        self.on_text(what + f" Say {self.settings.wake_words}, stop or snooze.", RING_SECONDS)
        self._ringing_until = time.monotonic() + RING_SECONDS
        self.sounds.play("alarm", loop=True)

    def stop_ringing(self) -> None:
        if self._ringing_until:
            self._ringing_until = 0.0
            self.sounds.stop()

    def on_missed(self, items: list[Item]) -> None:
        now = datetime.now()
        for item in items:
            if item.kind == "routine" and self.routine_runner is not None:
                self.routine_runner.on_missed(item)
        parts = []
        reminders = [i.label for i in items if i.kind == "reminder"]
        if reminders:
            parts.append("you had " + ("a reminder to " + reminders[0] if len(reminders) == 1 else
                                       f"{len(reminders)} reminders: " + "; ".join(reminders)))
        alarms = [i for i in items if i.kind == "alarm"]
        if alarms:
            parts.append("you missed an alarm at " + say_time(datetime.fromtimestamp(alarms[-1].due), now))
        if parts:
            self.say("While I was off, " + ", and ".join(parts) + ".", seconds=30)
