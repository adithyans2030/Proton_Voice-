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


class PiperSpeaker:
    """A natural offline voice (Piper neural TTS), same interface as Speaker.

    Measured on this laptop's CPU (warm): 3.7 s of speech made in 0.25 s, so a sentence starts almost at once.
    The first synthesis is much slower (model warm-up), so it is done at start-up. Audio is written in 0.1 s
    slices, so stop() (barge-in) cuts it off within about a tenth of a second.
    """

    SLICE_SECONDS = 0.1

    def __init__(self, model_path, rate: int = 1):
        from piper import PiperVoice, SynthesisConfig
        self._voice = PiperVoice.load(str(model_path))
        self._cfg = SynthesisConfig(length_scale=max(0.65, min(1.5, 1.0 - 0.04 * rate)))
        self.sample_rate = self._voice.config.sample_rate
        self.voice_name = f"Piper {model_path.stem}"
        self._q: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._idle = threading.Event()
        self._idle.set()
        self._ready = threading.Event()
        self._error: Exception | None = None
        self._thread = threading.Thread(target=self._run, name="tts-piper", daemon=True)
        self._thread.start()
        self._ready.wait(30)
        if self._error:
            raise self._error

    def _run(self) -> None:
        try:
            import pyaudio
            pa = pyaudio.PyAudio()
            stream = pa.open(format=pyaudio.paInt16, channels=1, rate=self.sample_rate, output=True,
                             frames_per_buffer=1024)
            list(self._voice.synthesize("Hello.", syn_config=self._cfg))      # warm-up
        except Exception as exc:
            self._error = exc
            self._ready.set()
            return
        log.info("voice: %s", self.voice_name)
        self._ready.set()
        step = int(self.sample_rate * self.SLICE_SECONDS) * 2      # bytes per slice (16-bit mono)
        while True:
            text = self._q.get()
            if text is None:
                break
            try:
                for chunk in self._voice.synthesize(text, syn_config=self._cfg):
                    if self._stop.is_set():
                        break
                    data = chunk.audio_int16_array.tobytes()
                    for i in range(0, len(data), step):
                        if self._stop.is_set():
                            break
                        stream.write(data[i:i + step])
            except Exception:
                log.exception("Piper could not speak %r", text[:60])
            if self._q.empty():
                self._idle.set()
        stream.stop_stream()
        stream.close()
        pa.terminate()

    def say(self, text: str) -> None:
        if not text:
            return
        self._stop.clear()
        self._idle.clear()
        self._q.put(text)

    def stop(self) -> None:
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


def make_speaker(voice: str, models_dir, rate: int = 1):
    """"piper:<voice>" -> Piper (falls back to the Windows voice if it can't load); otherwise a Windows voice."""
    if voice.lower().startswith("piper:"):
        name = voice.split(":", 1)[1].strip()
        path = models_dir / "piper" / f"{name}.onnx"
        try:
            return PiperSpeaker(path, rate)
        except Exception:
            log.exception("Piper voice %s unavailable; using the Windows voice instead", name)
            return Speaker("Zira", rate)
    return Speaker(voice, rate)
