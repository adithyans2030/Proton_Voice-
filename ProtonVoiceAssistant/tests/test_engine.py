"""Engine state machine with fake audio parts. A frame's first sample says what it 'contains':
1 = the wake word, 2 = speech, 0 = silence, 3 = wake word + a request in one breath."""
import threading
import time

import numpy as np
import pytest

from proton.audio import Endpointer
from proton.engine import IDLE, LISTENING, SPEAKING, Engine
from proton.scheduler import Item
from proton.wake import WakeHit

WAKE, SPEECH, QUIET, ONE_BREATH = 1, 2, 0, 3


def frames(*spec):
    out = []
    for kind, n in spec:
        out += [np.full(1280, kind, dtype=np.int16)] * n
    return out


class FakeWake:
    def detect(self, f, speaking=False):
        if f[0] == WAKE:
            return WakeHit(0.95)
        if f[0] == ONE_BREATH:                       # "Nebula, what time is it?" said in one go
            return WakeHit(1.0, "what time is it")
        return None
    def reset(self): pass


class FakeVAD:
    def prob(self, f): return 0.9 if f[0] == SPEECH else 0.05
    def reset(self): pass


class FakeSTT:
    def __init__(self, texts): self.texts = list(texts)
    def transcribe(self, audio): return self.texts.pop(0) if self.texts else ""


class FakeSpeaker:
    def __init__(self, seconds=0.0):
        self.said, self.seconds, self._until = [], seconds, 0.0
        self.stops = 0
    def say(self, t):
        self.said.append(t)
        self._until = time.monotonic() + self.seconds
    def stop(self):
        self.stops += 1
        self._until = 0.0
    @property
    def speaking(self): return time.monotonic() < self._until


class FakeSounds:
    def __init__(self): self.played, self.stopped = [], 0
    def play(self, name, loop=False): self.played.append(name)
    def stop(self): self.stopped += 1


@pytest.fixture
def make(env):
    def _make(texts, speak_seconds=0.0):
        states = []
        eng = Engine(settings=env.settings, dialog=env.dialog, speaker=FakeSpeaker(speak_seconds), wake=FakeWake(),
                     vad=FakeVAD(), stt=FakeSTT(texts), sounds=FakeSounds(), on_state=states.append)
        eng.states = states
        eng.wake_cooldown = 0.0   # frames arrive far faster than real time here
        return eng
    return _make


def wait_for(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_endpointer():
    ep = Endpointer(start_timeout=1.0, end_silence=0.4)
    assert [ep.feed(0.1) for _ in range(3)] == ["waiting"] * 3
    assert [ep.feed(0.9) for _ in range(3)][-1] == "speaking"
    results = [ep.feed(0.1) for _ in range(5)]
    assert results[-1] == "done"
    ep = Endpointer(start_timeout=0.4)
    assert [ep.feed(0.0) for _ in range(5)][-1] == "timeout"


def test_wake_listen_answer(make, env):
    eng = make(["What time is it"])
    eng.run(frames((QUIET, 3), (WAKE, 1), (SPEECH, 10), (QUIET, 12)))
    assert wait_for(lambda: eng.state == IDLE and eng.speaker.said)
    assert eng.speaker.said == ["It's 2:00 PM."]
    assert eng.sounds.played[0] == "wake"
    assert LISTENING in eng.states and SPEAKING in eng.states


def test_question_reopens_mic_without_wake_word(make, env):
    eng = make(["Set a timer", "five minutes"])
    eng.run(frames((WAKE, 1), (SPEECH, 8), (QUIET, 12)))
    assert wait_for(lambda: eng.state == LISTENING and eng.speaker.said == ["For how long?"])
    eng.run(frames((SPEECH, 8), (QUIET, 12)))           # no wake word this time
    assert wait_for(lambda: len(eng.speaker.said) == 2)
    assert eng.speaker.said[1] == "Timer set for 5 minutes."
    assert len(env.sched.list("timer")) == 1


def test_silence_after_wake_times_out(make):
    eng = make([])
    eng.run(frames((WAKE, 1), (QUIET, 70)))
    assert eng.state == IDLE
    assert eng.sounds.played == ["wake", "close"]


def test_barge_in_stops_speech(make):
    eng = make(["Tell me a joke", "What time is it"], speak_seconds=5.0)
    eng.run(frames((WAKE, 1), (SPEECH, 8), (QUIET, 12)))
    assert wait_for(lambda: eng.state == SPEAKING)
    stops = eng.speaker.stops
    eng.run(frames((WAKE, 1)))                           # "Hey Nebula" while it is talking
    assert eng.state == LISTENING and eng.speaker.stops > stops


def test_alarm_rings_until_wake_word(make):
    eng = make([])
    eng.on_due(Item(id="x", kind="alarm", due=0))
    assert eng.sounds.played == ["alarm"] and eng._ringing_until
    eng.run(frames((WAKE, 1)))
    assert eng.sounds.stopped == 1 and not eng._ringing_until


def test_stop_command_is_silent(make):
    eng = make(["stop"])
    eng.run(frames((WAKE, 1), (SPEECH, 6), (QUIET, 12)))
    assert wait_for(lambda: eng.state == IDLE and eng.states.count(IDLE) >= 1 and LISTENING in eng.states)
    time.sleep(0.1)
    assert eng.speaker.said == []


def test_sleep_mutes_until_resume(make):
    eng = make(["stop listening"])
    eng.run(frames((WAKE, 1), (SPEECH, 6), (QUIET, 12)))
    assert wait_for(lambda: eng._paused)
    eng.run(frames((WAKE, 1)))
    assert eng.state != LISTENING
    eng.resume()
    eng.run(frames((WAKE, 1)))
    assert eng.state == LISTENING


def test_view_commands_switch_the_robot_window(make):
    eng = make(["enter space", "exit space"])
    views = []
    eng.on_ui = views.append
    eng.run(frames((WAKE, 1), (SPEECH, 6), (QUIET, 12)))
    assert wait_for(lambda: views == ["console"])
    eng.run(frames((WAKE, 1), (SPEECH, 6), (QUIET, 12)))
    assert wait_for(lambda: views == ["console", "compact"])


def test_one_breath_request_skips_listening(make, env):
    eng = make([])                                   # the transcriber must not even be needed
    eng.run(frames((ONE_BREATH, 1)))
    assert wait_for(lambda: eng.speaker.said == ["It's 2:00 PM."])
    assert LISTENING not in eng.states


def test_timings_are_logged(make, env):
    import json
    eng = make(["What time is it"])
    eng.run(frames((WAKE, 1), (SPEECH, 8), (QUIET, 12)))
    assert wait_for(lambda: (env.settings.logs_dir / "timings.jsonl").exists())
    row = json.loads((env.settings.logs_dir / "timings.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert row["kind"] == "skill" and row["text"] == "What time is it"
    assert row["listening"] is not None and row["first_word"] is not None and row["total"] >= row["first_word"]
