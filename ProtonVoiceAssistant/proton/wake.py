"""Wake word detection. Two interchangeable detectors, both with detect(frame, speaking) -> WakeHit | None:

  * WhisperWake (the names in config, e.g. "nebula, buddy, bud, fred"): the voice-activity detector
    finds each spoken snippet (<= 6 s); a tiny offline Whisper model (tiny.en, ~0.7 s) transcribes just that
    snippet, and match_wake() decides. Because the whole snippet is transcribed, "Nebula, what time is it?" works
    in one breath.
  * KeywordWake ("hey_jarvis"): openWakeWord's ready-made model, scored on every 80 ms frame.

Why not openWakeWord for "Nebula": there is no ready-made model, and training one needs a GPU notebook and a
17 GB dataset. "Nebula" sounds like nothing people say in passing, so a bare "Nebula" wakes it on its own (16 of 16 synthetic
test clips right). With "Omi", a bare "Omi ..." wakes only when a real request follows, because
"oh my, look at that" sounds exactly like "Omi, look at that".
"""
from __future__ import annotations

import logging
import re
from collections import deque
from functools import lru_cache
from dataclasses import dataclass
from pathlib import Path

import numpy as np

log = logging.getLogger("proton.wake")

GREETING = r"(?:hey|hi|hiya|ok|okay|hello|yo)"
# "Fred is coming over", "buddy was here": about someone, unless there's a pause ("Buddy, is it raining?")
ABOUT_SOMEONE = re.compile(r"^\s+(?:is|was|are|were|has|had|does|did|will|would|can|could|should|and|or)\b", re.I)


@dataclass(frozen=True)
class WakeName:
    pattern: str          # regex for the ways Whisper writes the name
    hotword: str          # spelling that nudges Whisper towards the name
    bare_needs_request: bool   # a bare name (no "hey") wakes only if a real request follows


WAKE_NAMES = {
    "omi": WakeName(r"(?:omi|omie|omee|ommy|oumi|omy|homi|oomi)", "Omi", True),     # "oh my" sounds the same
    "nebula": WakeName(r"(?:n[ae][bv]+y?[uoa]+l+(?:[ae]+|ah)r?|nebulae?)", "Nebula", False),
    "buddy": WakeName(r"budd?(?:y|ie|ey)", "Buddy", True),       # people say "buddy" to each other too
    "bud": WakeName(r"bud+", "Bud", True),
    "fred": WakeName(r"fr?ed+(?:y|ie)?", "Fred", True),           # also "Fed"
}


def wake_names(phrase: str) -> list[WakeName]:
    """The names in a wake phrase such as "nebula, buddy, bud"."""
    return [wake_name(p) for p in phrase.split(",") if p.strip()] or [WAKE_NAMES["nebula"]]


def wake_name(phrase: str) -> WakeName:
    """The settings for one name; a name that isn't in WAKE_NAMES is matched as spelled."""
    key = phrase.strip().lower()
    if key in WAKE_NAMES:
        return WAKE_NAMES[key]
    return WakeName(re.escape(key), phrase.strip().title(), len(key) < 6)


@lru_cache(maxsize=8)
def _patterns(phrase: str) -> list[tuple[re.Pattern, re.Pattern, bool]]:
    return [(re.compile(rf"^\W*{GREETING}\W+{w.pattern}\b[\W_]*(?P<rest>.*)$", re.I | re.S),
             re.compile(rf"^\W*(?P<name>{w.pattern})\b[\W_]*(?P<rest>.*)$", re.I | re.S), w.bare_needs_request)
            for w in wake_names(phrase)]


@dataclass
class WakeHit:
    score: float
    command: str | None = None     # what was said right after the wake word, if anything ("what time is it")
    audio: np.ndarray | None = None    # the whole snippet, for the better speech recogniser to hear again


def _is_request(text: str) -> bool:
    from proton.nlu import rules
    from proton.nlu.parse import normalize
    t = normalize(text)
    return bool(t) and (rules.parse(t) is not None or rules.looks_like_question(t))


def match_wake(transcript: str, phrase: str = "nebula") -> tuple[bool, str]:
    """(woke, the rest of the sentence) for a transcribed snippet."""
    for with_greeting, bare, needs_request in _patterns(phrase):
        m = with_greeting.match(transcript.strip())
        if m:
            return True, m.group("rest").strip()
        # "Hey Nebula" on its own is sometimes heard as "A Nebula"
        said = transcript.strip() if needs_request else re.sub(rf"^\W*a\s+(?=\S+\W*$)", "", transcript.strip(), flags=re.I)
        m = bare.match(said)
        if m:
            rest = m.group("rest").strip()
            if not needs_request:                 # "Nebula" or "Nebula, open Chrome"
                return True, rest
            if ABOUT_SOMEONE.match(transcript.strip()[m.end("name"):]):
                continue
            if rest and _is_request(rest):        # "Buddy, open Chrome" yes; "buddy, look at that" no
                return True, rest
    return False, ""


class WhisperWake:
    START_FRAMES = 2          # 0.16 s of speech starts a snippet
    END_SILENCE = 6           # 0.48 s of quiet ends it
    MAX_FRAMES = 75           # 6 s at most
    PREROLL = 4               # keep 0.32 s before speech started, so the first syllable isn't clipped

    phrase = "nebula"

    def __init__(self, models_dir: Path, vad, model: str = "whisper-tiny.en", phrase: str = "nebula"):
        from faster_whisper import WhisperModel
        path = models_dir / model
        self.model = WhisperModel(str(path) if path.exists() else model.removeprefix("whisper-"), device="cpu",
                                  compute_type="int8", cpu_threads=2, download_root=str(models_dir))
        self.vad = vad
        self.phrase = phrase
        self._pre: deque = deque(maxlen=self.PREROLL)
        self._buf: list[np.ndarray] = []
        self._speech = self._quiet = 0

    def warm(self) -> None:
        self.transcribe(np.zeros(16000, dtype=np.int16))

    def transcribe(self, pcm: np.ndarray) -> str:
        segments, _ = self.model.transcribe(pcm.astype(np.float32) / 32768.0, language="en", beam_size=1,
                                            hotwords=", ".join(w.hotword for w in wake_names(self.phrase)), without_timestamps=True, condition_on_previous_text=False)
        return " ".join(s.text.strip() for s in segments if s.no_speech_prob < 0.8).strip()

    def reset(self) -> None:
        self._pre.clear()
        self._buf, self._speech, self._quiet = [], 0, 0
        self.vad.reset()

    def detect(self, frame: np.ndarray, speaking: bool = False) -> WakeHit | None:
        voiced = self.vad.prob(frame) >= 0.5
        if not self._buf:
            self._pre.append(frame)
            self._speech = self._speech + 1 if voiced else 0
            if self._speech >= self.START_FRAMES:
                self._buf = list(self._pre)
            return None
        self._buf.append(frame)
        self._quiet = 0 if voiced else self._quiet + 1
        if self._quiet < self.END_SILENCE and len(self._buf) < self.MAX_FRAMES:
            return None
        audio, cut = np.concatenate(self._buf), len(self._buf) >= self.MAX_FRAMES
        self.reset()
        text = self.transcribe(audio)
        woke, rest = match_wake(text, self.phrase)
        if text:
            log.debug("wake check heard %r -> %s", text, woke)
        if not woke:
            return None
        log.info("wake word in %r", text)
        # a snippet cut off at 6 s may hold only half a request: listen for the rest instead
        return WakeHit(1.0, None if cut or not rest else rest, audio)


class KeywordWake:
    """openWakeWord (for "hey_jarvis"): a score per frame; more certainty needed while Nebula itself is talking."""

    def __init__(self, models_dir: Path, name: str = "hey_jarvis_v0.1", threshold: float = 0.5, extra_when_speaking=0.2):
        from proton.audio import WakeWord
        self.ww, self.threshold, self.extra = WakeWord(models_dir, name), threshold, extra_when_speaking

    def warm(self) -> None:
        pass

    def reset(self) -> None:
        self.ww.reset()

    def detect(self, frame: np.ndarray, speaking: bool = False) -> WakeHit | None:
        score = self.ww.score(frame)
        if score >= self.threshold + (self.extra if speaking else 0):
            self.ww.reset()
            return WakeHit(score)
        return None
