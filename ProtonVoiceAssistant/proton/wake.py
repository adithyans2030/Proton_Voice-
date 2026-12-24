"""Wake word detection. Two interchangeable detectors, both with detect(frame, speaking) -> WakeHit | None:

  * WhisperWake ("Omi", the default): the voice-activity detector finds each spoken snippet (<= 6 s); a tiny
    offline Whisper model (tiny.en, ~0.7 s) transcribes just that snippet, and match_wake() decides.
    Because the whole snippet is transcribed, "Omi, what time is it?" works in one breath.
  * KeywordWake ("hey_jarvis"): openWakeWord's ready-made model, scored on every 80 ms frame.

Why not openWakeWord for "Omi": there is no ready-made model, and training one needs a GPU notebook and a
17 GB dataset. Measured on test clips: "Hey/OK/Hi Omi ..." always wakes; a bare "Omi ..." wakes only when a
real request follows, because "oh my, look at that" sounds exactly like "Omi, look at that".
"""
from __future__ import annotations

import logging
import re
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import numpy as np

log = logging.getLogger("proton.wake")

NAME = r"(?:omi|omie|omee|ommy|oumi|omy|homi|oomi)"
GREETING = r"(?:hey|hi|hiya|ok|okay|hello|yo)"
_WITH_GREETING = re.compile(rf"^\W*{GREETING}\W+{NAME}\b[\W_]*(?P<rest>.*)$", re.I | re.S)
_BARE = re.compile(rf"^\W*{NAME}\b[\W_]*(?P<rest>.*)$", re.I | re.S)


@dataclass
class WakeHit:
    score: float
    command: str | None = None     # what was said right after the wake word, if anything ("what time is it")


def _is_request(text: str) -> bool:
    from proton.nlu import rules
    from proton.nlu.parse import normalize
    t = normalize(text)
    return bool(t) and (rules.parse(t) is not None or rules.looks_like_question(t))


def match_wake(transcript: str) -> tuple[bool, str]:
    """(woke, the rest of the sentence) for a transcribed snippet."""
    m = _WITH_GREETING.match(transcript.strip())
    if m:
        return True, m.group("rest").strip()
    m = _BARE.match(transcript.strip())
    if m:
        rest = m.group("rest").strip()
        if rest and _is_request(rest):        # "Omi, open Chrome" yes; "oh my, look at that" no
            return True, rest
    return False, ""


class WhisperWake:
    START_FRAMES = 2          # 0.16 s of speech starts a snippet
    END_SILENCE = 6           # 0.48 s of quiet ends it
    MAX_FRAMES = 75           # 6 s at most
    PREROLL = 4               # keep 0.32 s before speech started, so the first syllable isn't clipped

    def __init__(self, models_dir: Path, vad, model: str = "whisper-tiny.en"):
        from faster_whisper import WhisperModel
        path = models_dir / model
        self.model = WhisperModel(str(path) if path.exists() else model.removeprefix("whisper-"), device="cpu",
                                  compute_type="int8", cpu_threads=2, download_root=str(models_dir))
        self.vad = vad
        self._pre: deque = deque(maxlen=self.PREROLL)
        self._buf: list[np.ndarray] = []
        self._speech = self._quiet = 0

    def warm(self) -> None:
        self.transcribe(np.zeros(16000, dtype=np.int16))

    def transcribe(self, pcm: np.ndarray) -> str:
        segments, _ = self.model.transcribe(pcm.astype(np.float32) / 32768.0, language="en", beam_size=1,
                                            hotwords="Omi", without_timestamps=True, condition_on_previous_text=False)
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
        woke, rest = match_wake(text)
        if text:
            log.debug("wake check heard %r -> %s", text, woke)
        if not woke:
            return None
        log.info("wake word in %r", text)
        # a snippet cut off at 6 s may hold only half a request: listen for the rest instead
        return WakeHit(1.0, None if cut or not rest else rest)


class KeywordWake:
    """openWakeWord (for "hey_jarvis"): a score per frame; more certainty needed while Omi itself is talking."""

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
