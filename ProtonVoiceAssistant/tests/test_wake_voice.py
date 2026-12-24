"""The wake words ("Nebula", and "Omi" the old name), the rewrite retry, and the voice selection."""
from types import SimpleNamespace

import numpy as np
import pytest
import requests

from proton.llm import LLM, RewriteFailed
from proton.nlu.parse import normalize
from proton.wake import WhisperWake, match_wake


@pytest.mark.parametrize("heard,woke,rest", [
    ("Hey Omi, what time is it?", True, "what time is it?"),
    ("Hey Omi.", True, ""),
    ("Okay Omi, open Chrome.", True, "open Chrome."),
    ("Hi Omi, what's the weather?", True, "what's the weather?"),
    ("Omi, set a timer for 10 minutes.", True, "set a timer for 10 minutes."),    # bare name + a real request
    ("Omi Open Chrome", True, "Open Chrome"),        # Whisper sometimes drops the "okay"
    ("Omi, why is the sky blue?", True, "why is the sky blue?"),
    ("Omi, look at that", False, ""),                # really "oh my, look at that"
    ("Omi goodness", False, ""),
    ("Omi.", False, ""),                             # a lone "oh my." must not wake it
    ("Oh my god, that was close.", False, ""),
    ("Hey Tommy, come here.", False, ""),
    ("Amy called me this morning.", False, ""),
])
def test_match_wake_omi(heard, woke, rest):
    assert match_wake(heard, "omi") == (woke, rest)


@pytest.mark.parametrize("heard,woke,rest", [
    ("Hey Nebula, what time is it?", True, "what time is it?"),
    ("Nebula, open Chrome.", True, "open Chrome."),
    ("Nebula.", True, ""),                              # the name alone wakes it: nothing sounds like it
    ("Nebular, set a timer for 5 minutes.", True, "set a timer for 5 minutes."),
    ("Okay nebulla what's the weather", True, "what's the weather"),
    ("I saw a nebula through the telescope.", False, ""),
    ("Hey Omi, what time is it?", False, ""),
    ("Never mind.", False, ""),
])
def test_match_wake_nebula(heard, woke, rest):
    assert match_wake(heard, "nebula") == (woke, rest)


def test_custom_wake_name_and_hint():
    from proton.config import Settings
    assert match_wake("Hey Orion, open Chrome", "orion") == (True, "open Chrome")
    assert Settings(home=None, wake_phrase="nebula").wake_words == "Hey Nebula"
    assert Settings(home=None, wake_phrase="hey_jarvis").wake_words == "Hey Jarvis"
    assert Settings(home=None).wake_words == "Hey Nebula"
    assert Settings(home=None, wake_phrase="omi").wake_words == "Hey Omi"


def test_wake_words_are_stripped_from_commands():
    assert normalize("Hey Omi, set a timer for 5 minutes") == "set a timer for 5 minutes"
    assert normalize("Omi, what time is it?") == "what time is it"
    assert normalize("Okay Omi open chrome") == "open chrome"
    assert normalize("Hey Nebula, set a timer for 5 minutes") == "set a timer for 5 minutes"
    assert normalize("Nebula what is a nebula") == "what is a nebula"


class FakeVAD:
    def prob(self, f): return 0.9 if f[0] else 0.0
    def reset(self): pass


def make_wake(transcript):
    w = WhisperWake.__new__(WhisperWake)          # skip loading the real model
    w.vad = FakeVAD()
    from collections import deque
    w._pre, w._buf, w._speech, w._quiet = deque(maxlen=w.PREROLL), [], 0, 0
    w.heard_audio = []
    w.transcribe = lambda pcm: (w.heard_audio.append(len(pcm)), transcript)[1]
    return w


def feed(w, spec):
    hits = []
    for kind, n in spec:
        for _ in range(n):
            hit = w.detect(np.full(1280, kind, dtype=np.int16))
            if hit:
                hits.append(hit)
    return hits


def test_whisper_wake_snippets():
    w = make_wake("Hey Nebula, what time is it?")
    hits = feed(w, [(0, 10), (1, 20), (0, 8)])
    assert len(hits) == 1 and hits[0].command == "what time is it?"
    assert w.heard_audio == [1280 * (4 + 20 + 6 - 2)]        # pre-roll + speech + the quiet that ended it
    w = make_wake("Oh my god")
    assert feed(w, [(1, 20), (0, 8)]) == []                  # transcribed, but not a wake word
    w = make_wake("Hey Nebula, set a timer and then do lots of other things")
    hits = feed(w, [(1, 90), (0, 8)])                         # longer than 6 s: cut, so listen for the rest
    assert hits[0].command is None                            # (the engine stops feeding it once awake)
    w = make_wake("Hey Nebula")
    assert feed(w, [(1, 1), (0, 10)]) == [] and w.heard_audio == []    # a click, not speech: no transcription


def test_rewrite_retries_then_gives_up(monkeypatch):
    answers = iter(['{"kind": "command", "command": ""}', '{"kind": "command", "command": "volume up"}'])

    def post(*a, **k):
        return SimpleNamespace(status_code=200, text="", raise_for_status=lambda: None,
                               json=lambda: {"message": {"content": next(answers)}})
    monkeypatch.setattr(requests, "post", post)
    llm = LLM("http://127.0.0.1:11434", "qwen2.5:3b")
    assert llm.rewrite("make it louder") == ("command", "volume up")          # second try worked
    answers = iter(["not json", '{"oops": 1}'])
    with pytest.raises(RewriteFailed):
        llm.rewrite("blah")


def test_failed_rewrite_falls_back_to_chat(env):
    class Bad:
        def rewrite(self, t): raise RewriteFailed("junk")
        def chat_stream(self, *a, **k): yield "Here is an answer."
    env.dialog.llm = Bad()
    assert env.say("Make my computer feel faster somehow") == "Here is an answer."   # not "isn't running"


def test_make_speaker_falls_back_to_windows_voice(tmp_path, monkeypatch):
    import proton.tts as tts
    made = []
    monkeypatch.setattr(tts, "Speaker", lambda voice, rate: made.append(voice) or "sapi")
    assert tts.make_speaker("piper:no-such-voice", tmp_path) == "sapi" and made == ["Zira"]
    assert tts.make_speaker("Hazel", tmp_path) == "sapi" and made[-1] == "Hazel"


def test_startup_retries_on_memory_errors(tmp_path, monkeypatch):
    import proton.app as app_mod
    from proton.config import load_settings
    monkeypatch.setattr(app_mod.time, "sleep", lambda s: None)
    shown, attempts = [], []

    class UI:
        def set_state(self, s): pass
        def show_text(self, t, secs=8): shown.append(t)
    app = app_mod.VoiceApp(load_settings(tmp_path), ui=UI())

    def boot_once():
        attempts.append(1)
        if len(attempts) < 3:
            raise RuntimeError("mkl_malloc: failed to allocate memory")
    app._boot_once = boot_once
    app._boot()
    assert len(attempts) == 3 and app.error is None
    assert "Trying again in 20 seconds" in shown[0] and "Trying again in 40 seconds" in shown[1]
    attempts.clear()
    app._boot_once = lambda: (_ for _ in ()).throw(ValueError("bad config"))       # not memory: no retry
    app._boot()
    assert app.error == "bad config"


def test_is_memory_error():
    from proton.app import is_memory_error
    assert is_memory_error(MemoryError())
    assert is_memory_error(RuntimeError("mkl_malloc: failed to allocate memory"))
    assert not is_memory_error(RuntimeError("model file not found"))
