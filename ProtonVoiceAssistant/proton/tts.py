"""Offline text-to-speech through the Windows voices (SAPI), on its own thread, and stoppable mid-sentence.

SAPI COM objects must stay on the thread that created them, so every call goes through a queue.
"""
from __future__ import annotations

import logging
import queue
import threading

log = logging.getLogger("proton.tts")
SVSF_ASYNC, SVSF_PURGE = 1, 2


class Speaker:
    def __init__(self, voice: str = "David", rate: int = 1):
        self._q: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._idle = threading.Event()
        self._idle.set()
        self._ready = threading.Event()
        self.voice_name = ""
        self._thread = threading.Thread(target=self._run, args=(voice, rate), name="tts", daemon=True)
        self._thread.start()
        self._ready.wait(10)

    def _run(self, voice: str, rate: int) -> None:
        import comtypes
        import comtypes.client
        comtypes.CoInitialize()
        sp = comtypes.client.CreateObject("SAPI.SpVoice")
        for token in sp.GetVoices():
            if voice.lower() in token.GetDescription().lower():
                sp.Voice = token
                break
        sp.Rate = max(-10, min(10, rate))
        self.voice_name = sp.Voice.GetDescription()
        log.info("voice: %s", self.voice_name)
        self._ready.set()
        while True:
            text = self._q.get()
            if text is None:
                break
            if self._stop.is_set():
                self._mark_idle_if_empty()
                continue
            sp.Speak(text, SVSF_ASYNC)
            while not sp.WaitUntilDone(40):
                if self._stop.is_set():
                    sp.Speak("", SVSF_ASYNC | SVSF_PURGE)
                    break
            self._mark_idle_if_empty()

    def _mark_idle_if_empty(self) -> None:
        if self._q.empty():
            self._idle.set()

    def say(self, text: str) -> None:
        """Queue text to speak (returns immediately)."""
        if not text:
            return
        self._stop.clear()
        self._idle.clear()
        self._q.put(text)

    def stop(self) -> None:
        """Stop speaking now and drop anything queued."""
        self._stop.set()
        try:
            while True:
                self._q.get_nowait()
        except queue.Empty:
            pass
        self._idle.set()

    def wait(self, timeout: float | None = None) -> bool:
        return self._idle.wait(timeout)

    @property
    def speaking(self) -> bool:
        return not self._idle.is_set()

    def close(self) -> None:
        self.stop()
        self._q.put(None)
