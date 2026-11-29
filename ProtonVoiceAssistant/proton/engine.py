"""The voice loop: idle -> (wake word) listening -> thinking -> speaking -> idle, like an Echo.

One thread reads the microphone and does wake-word / endpoint detection (cheap, every 80 ms).
Transcription, understanding and speaking run on a worker thread so the wake word keeps working
while Proton talks: saying "Hey Jarvis" mid-answer (barge-in) silences it and starts listening.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from typing import Callable, Iterable

import numpy as np

from proton.audio import Endpointer
from proton.dialog import Dialog
from proton.nlu.parse import say_time
from proton.reply import Reply
from proton.scheduler import Item

log = logging.getLogger("proton.engine")

IDLE, LISTENING, THINKING, SPEAKING, SLEEPING = "idle", "listening", "thinking", "speaking", "sleeping"
RING_SECONDS = 60
WAKE_COOLDOWN = 1.0          # ignore further detections this long after one
BARGE_IN_EXTRA = 0.2         # while speaking, require a more certain wake word (our own voice is in the mic)


class Engine:
    def __init__(self, *, settings, dialog: Dialog, speaker, wake, vad, stt, sounds,
                 on_state: Callable[[str], None] = lambda s: None,
                 on_text: Callable[[str, float], None] = lambda t, secs: None):
        self.settings, self.dialog, self.speaker = settings, dialog, speaker
        self.wake, self.vad, self.stt, self.sounds = wake, vad, stt, sounds
        self.on_state, self.on_text = on_state, on_text
        self.state = IDLE
        self._lock = threading.RLock()
        self._turn = 0                     # bumped on every barge-in; stale workers check it and stop
        self._buffer: list[np.ndarray] = []
        self._endpointer: Endpointer | None = None
        self._follow_up = False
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
                self._set(THINKING)
                turn = self._turn
                threading.Thread(target=self._respond, args=(audio, turn), name="respond", daemon=True).start()
            elif result == "timeout":
                self._buffer = []
                if not self._follow_up:
                    self.sounds.play("close")
                self.dialog.clear_pending()   # nobody answered; don't treat the next command as the answer
                self._set(IDLE)
            return

        score = self.wake.score(frame)
        threshold = self.settings.wake_threshold + (BARGE_IN_EXTRA if state == SPEAKING else 0)
        now = time.monotonic()
        if score >= threshold and now - self._last_wake >= self.wake_cooldown:
            self._last_wake = now
            log.info("wake word (%.2f) in state %s", score, state)
            self.wake.reset()
            self.interrupt()
            self.start_listening()

    def start_listening(self, follow_up: bool = False, timeout: float | None = None) -> None:
        if not follow_up:
            self.sounds.play("wake")
        self.vad.reset()
        self._buffer = []
        self._follow_up = follow_up
        self._endpointer = Endpointer(start_timeout=timeout or (6.0 if follow_up else 5.0))
        self._set(LISTENING)

    # ── worker ───────────────────────────────────────────────────────────────

    def _respond(self, audio: np.ndarray, turn: int) -> None:
        try:
            t0 = time.perf_counter()
            text = self.stt.transcribe(audio)
            log.info("transcribed in %.2fs: %r", time.perf_counter() - t0, text)
            if turn != self._turn:
                return
            if not text:
                if not self._follow_up:
                    self.sounds.play("close")
                self._set(IDLE)
                return
            self.on_text(f"“{text}”", 4)
            reply = self.dialog.handle(text)
            self._deliver(reply, turn)
        except Exception:
            log.exception("failed to respond")
            self.sounds.play("error")
            self._set(IDLE)

    def _deliver(self, reply: Reply, turn: int) -> None:
        if reply.action == "stop":
            self.interrupt()
            self._set(IDLE)
            return
        spoken = []
        if reply.sentences is not None:
            for sentence in reply.sentences:
                if turn != self._turn:
                    return
                if not spoken:
                    self._set(SPEAKING)
                spoken.append(sentence)
                self.on_text(" ".join(spoken), 12)
                self.speaker.say(sentence)
        elif reply.text:
            if turn != self._turn:
                return
            self._set(SPEAKING)
            self.on_text(reply.text, max(6, len(reply.text) / 12))
            self.speaker.say(reply.text)
        while self.speaker.speaking and turn == self._turn:
            time.sleep(0.05)
        if turn != self._turn:
            return
        if reply.action == "sleep":
            self.pause()
            return
        if reply.expects_answer or (reply.sentences is not None and self.dialog.pending is not None):
            self.start_listening(follow_up=True)      # a question, possibly asked mid-task by the agent
        elif self.settings.follow_up_seconds > 0 and (reply.text or spoken):
            self.start_listening(follow_up=True, timeout=self.settings.follow_up_seconds)
        else:
            self._set(IDLE)

    def say(self, text: str, seconds: float = 8) -> None:
        """Speak something Proton starts on its own (reminders, routines, start-up notices).
        If you're talking to Proton right then, it waits (up to a minute) instead of talking over you."""
        def run():
            deadline = time.monotonic() + 60
            while self.state in (LISTENING, THINKING, SPEAKING) and time.monotonic() < deadline:
                time.sleep(0.25)
            if self.state in (LISTENING, THINKING, SPEAKING) or self._paused:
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
        self.on_text(what + " Say Hey Jarvis, stop or snooze.", RING_SECONDS)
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
