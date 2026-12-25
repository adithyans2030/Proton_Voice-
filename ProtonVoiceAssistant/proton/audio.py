"""Microphone, wake word, voice-activity endpointing, offline speech-to-text and alert sounds.

Audio format everywhere: 16 kHz, mono, int16, in frames of 1280 samples (80 ms) - what openWakeWord wants.
"""
from __future__ import annotations

import logging
import queue
import struct
import wave
import winsound
from pathlib import Path
from typing import Iterator

import numpy as np

log = logging.getLogger("proton.audio")
RATE = 16000
FRAME = 1280
FRAME_SECONDS = FRAME / RATE


# ── Microphone ───────────────────────────────────────────────────────────────

class Mic:
    """Continuous microphone capture into a queue of 80 ms frames (resampled to 16 kHz if needed)."""

    def __init__(self, device_hint: str = ""):
        import pyaudio
        self._pa = pyaudio.PyAudio()
        self._q: queue.Queue[np.ndarray] = queue.Queue(maxsize=200)
        self.device_index, self.device_name = self._pick(device_hint)
        self._rate = RATE
        try:
            self._stream = self._open(RATE)
        except OSError:
            self._rate = int(self._pa.get_device_info_by_index(self.device_index)["defaultSampleRate"])
            log.info("microphone does not do 16 kHz; recording at %d Hz and resampling", self._rate)
            self._stream = self._open(self._rate)
        self._carry = np.zeros(0, dtype=np.int16)
        log.info("microphone: %s", self.device_name)

    def _pick(self, hint: str) -> tuple[int, str]:
        default = self._pa.get_default_input_device_info()
        if hint:
            for i in range(self._pa.get_device_count()):
                info = self._pa.get_device_info_by_index(i)
                if info["maxInputChannels"] > 0 and hint.lower() in info["name"].lower():
                    return i, info["name"]
            log.warning("no microphone matching %r; using the default", hint)
        return int(default["index"]), default["name"]

    def _open(self, rate: int):
        import pyaudio
        per_buffer = int(rate * FRAME_SECONDS)
        return self._pa.open(format=pyaudio.paInt16, channels=1, rate=rate, input=True,
                             input_device_index=self.device_index, frames_per_buffer=per_buffer,
                             stream_callback=self._callback)

    def _callback(self, data, frame_count, time_info, status):
        import pyaudio
        pcm = np.frombuffer(data, dtype=np.int16)
        if self._rate != RATE:
            n = int(len(pcm) * RATE / self._rate)
            pcm = np.interp(np.linspace(0, len(pcm) - 1, n), np.arange(len(pcm)), pcm).astype(np.int16)
        pcm = np.concatenate([self._carry, pcm])
        while len(pcm) >= FRAME:
            frame, pcm = pcm[:FRAME], pcm[FRAME:]
            try:
                self._q.put_nowait(frame)
            except queue.Full:   # the consumer stalled; drop the oldest audio rather than lag behind
                try:
                    self._q.get_nowait()
                except queue.Empty:
                    pass
                self._q.put_nowait(frame)
        self._carry = pcm
        return None, pyaudio.paContinue

    def frames(self) -> Iterator[np.ndarray]:
        while True:
            try:
                yield self._q.get(timeout=1.0)
            except queue.Empty:
                try:
                    active = self._stream.is_active()
                except OSError:              # close() was called: Nebula is exiting
                    return
                if not active:
                    log.error("microphone stream stopped")
                    return

    def close(self) -> None:
        try:
            self._stream.stop_stream()
            self._stream.close()
        finally:
            self._pa.terminate()


def wav_frames(path: Path, pad_seconds: float = 1.0) -> Iterator[np.ndarray]:
    """Frames from a 16 kHz mono WAV, with silence around it (used by `proton simulate` and tests)."""
    with wave.open(str(path)) as w:
        if w.getframerate() != RATE or w.getnchannels() != 1:
            raise ValueError("expected a 16 kHz mono WAV")
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    pad = np.zeros(int(RATE * pad_seconds), dtype=np.int16)
    pcm = np.concatenate([pad, pcm, pad, pad])
    for i in range(0, len(pcm) - FRAME + 1, FRAME):
        yield pcm[i:i + FRAME]


# ── Wake word and voice activity ─────────────────────────────────────────────

class WakeWord:
    def __init__(self, models_dir: Path, name: str = "hey_jarvis_v0.1"):
        from openwakeword.model import Model
        d = models_dir / "openwakeword"
        self.name = name
        self.model = Model(wakeword_models=[str(d / f"{name}.onnx")], inference_framework="onnx",
                           melspec_model_path=str(d / "melspectrogram.onnx"),
                           embedding_model_path=str(d / "embedding_model.onnx"))

    def score(self, frame: np.ndarray) -> float:
        return float(self.model.predict(frame)[self.name])

    def reset(self) -> None:
        self.model.reset()


class VAD:
    """Silero voice-activity detector (github.com/snakers4/silero-vad, MIT): probability that a frame is speech.

    Uses the current Silero model (v6) when setup has put it in models/silero, otherwise the older one that
    comes with openWakeWord. `scripts/compare_vad.py` compares the two.
    """

    CHUNK, CONTEXT = 512, 64          # v6 takes 32 ms at a time plus the last 4 ms of the chunk before

    def __init__(self, models_dir: Path):
        path = models_dir / "silero" / "silero_vad_v6.onnx"
        self._old = None
        if not path.exists():
            from openwakeword.vad import VAD as Silero
            self._old = Silero(model_path=str(models_dir / "openwakeword" / "silero_vad.onnx"))
            return
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.inter_op_num_threads = opts.intra_op_num_threads = 1
        self._session = ort.InferenceSession(str(path), opts, providers=["CPUExecutionProvider"])
        self.reset()

    def prob(self, frame: np.ndarray) -> float:
        if self._old is not None:
            return float(self._old.predict(frame, frame_size=640))
        # an 80 ms frame is two and a half chunks: what is left over waits for the next frame
        pcm = np.concatenate([self._carry, frame.astype(np.float32) / 32768.0])
        probs = []
        while len(pcm) >= self.CHUNK:
            chunk, pcm = pcm[:self.CHUNK], pcm[self.CHUNK:]
            out, self._state = self._session.run(None, {
                "input": np.concatenate([self._context, chunk])[None], "state": self._state, "sr": self._rate})
            self._context = chunk[-self.CONTEXT:]
            probs.append(float(out[0, 0]))
        self._carry = pcm
        if probs:
            self._last = sum(probs) / len(probs)
        return self._last

    def reset(self) -> None:
        if self._old is not None:
            self._old.reset_states()
            return
        self._state = np.zeros((2, 1, 128), np.float32)
        self._context = np.zeros(self.CONTEXT, np.float32)
        self._carry = np.zeros(0, np.float32)
        self._rate = np.array(RATE, np.int64)
        self._last = 0.0


class Endpointer:
    """Decides when the user has finished speaking. Feed one VAD probability per 80 ms frame."""

    def __init__(self, start_timeout: float = 5.0, end_silence: float = 0.8, max_length: float = 15.0,
                 threshold: float = 0.5, min_speech: float = 0.16):
        self.start_timeout, self.end_silence, self.max_length = start_timeout, end_silence, max_length
        self.threshold, self.min_speech = threshold, min_speech
        self.elapsed = self.speech = self.silence = self.talking = 0.0
        self.started = False

    def feed(self, prob: float) -> str:
        """'waiting' | 'speaking' | 'done' | 'timeout'."""
        self.elapsed += FRAME_SECONDS
        if prob >= self.threshold:
            self.speech += FRAME_SECONDS
            self.silence = 0.0
            if self.speech >= self.min_speech:
                self.started = True
        else:
            self.silence += FRAME_SECONDS
            if not self.started:
                self.speech = 0.0
        if not self.started:
            return "timeout" if self.elapsed >= self.start_timeout else "waiting"
        self.talking += FRAME_SECONDS
        if self.silence >= self.end_silence or self.talking >= self.max_length:
            return "done"
        return "speaking"


# ── Speech to text ───────────────────────────────────────────────────────────

# Whisper sometimes "hears" these in noise or silence.
HALLUCINATIONS = {"", "you", "thank you", "thanks for watching", "thank you for watching", "bye", "so", "uh", "um",
                  "subtitles by the amara.org community", "please subscribe", "okay", "oh", "hmm"}


class Transcriber:
    dropped = ""           # what the last transcribe() threw away as probably just noise

    def __init__(self, models_dir: Path, model: str = "whisper-base.en", threads: int = 4):
        """model: "parakeet" (NVIDIA Parakeet TDT 0.6B v2) or a Whisper model. On 56 commands in Indian-accented
        synthetic voices, Parakeet got 9.6% of words wrong and Whisper base.en 15.4%, at about the same speed."""
        self.parakeet = None
        if model == "parakeet":
            try:
                import onnx_asr
                import onnxruntime
                options = onnxruntime.SessionOptions()
                options.intra_op_num_threads = threads
                self.parakeet = onnx_asr.load_model("nemo-parakeet-tdt-0.6b-v2", str(self._folder(models_dir)),
                                                    quantization="int8", sess_options=options,
                                                    providers=["CPUExecutionProvider"])
                return
            except Exception as exc:
                log.warning("can't use Parakeet (%s); using Whisper", exc)
                model = "whisper-base.en"
        from faster_whisper import WhisperModel
        path = models_dir / model
        source = str(path) if path.exists() else model.removeprefix("whisper-")
        self.model = WhisperModel(source, device="cpu", compute_type="int8", cpu_threads=threads,
                                  download_root=str(models_dir))

    @staticmethod
    def _folder(models_dir: Path) -> Path:
        folder = models_dir / "parakeet"
        if not (folder / "encoder-model.int8.onnx").exists():      # else onnx_asr would start a 600 MB download
            raise FileNotFoundError("the model isn't in " + str(folder))
        return folder

    def warm(self) -> None:
        """The first transcription is about twice as slow (measured 2.4 s vs 1.1 s); pay that at start-up."""
        t = np.arange(RATE) / RATE
        self.transcribe((np.sin(2 * np.pi * 220 * t) * 3000).astype(np.int16))

    def transcribe(self, pcm: np.ndarray) -> str:
        audio = pcm.astype(np.float32) / 32768.0
        if self.parakeet is not None:
            text = str(self.parakeet.recognize(audio, sample_rate=RATE)).strip()
        else:
            segments, _ = self.model.transcribe(audio, language="en", beam_size=3, vad_filter=False,
                                                condition_on_previous_text=False, without_timestamps=True)
            text = " ".join(s.text.strip() for s in segments if s.no_speech_prob < 0.8).strip()
        self.dropped = text.lower().strip(" .!?,") if text.lower().strip(" .!?,") in HALLUCINATIONS else ""
        if self.dropped or not text:
            return ""
        return text


# ── Sounds ───────────────────────────────────────────────────────────────────

def _tone_wav(path: Path, notes: list[tuple[float, float]], volume: float = 0.35, rate: int = 22050) -> None:
    """Write a WAV of (frequency Hz, seconds) notes with soft attack/decay; frequency 0 = silence."""
    samples = []
    for freq, secs in notes:
        n = int(rate * secs)
        t = np.arange(n) / rate
        wave_ = np.sin(2 * np.pi * freq * t) if freq else np.zeros(n)
        env = np.minimum(1, np.minimum(t / 0.01, (secs - t) / 0.04).clip(0))
        samples.append(wave_ * env * volume)
    pcm = (np.concatenate(samples) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack(f"<{len(pcm)}h", *pcm))


class Sounds:
    def __init__(self, folder: Path):
        folder.mkdir(parents=True, exist_ok=True)
        self.files = {
            "wake": ([(660, 0.07), (990, 0.09)], 0.25),
            "close": ([(880, 0.06), (587, 0.09)], 0.2),
            "error": ([(330, 0.12), (247, 0.18)], 0.25),
            "reminder": ([(784, 0.12), (0, 0.06), (988, 0.12), (0, 0.06), (1175, 0.2)], 0.35),
            "alarm": ([(880, 0.15), (0, 0.08), (880, 0.15), (0, 0.08), (880, 0.15), (0, 0.6)], 0.45),
        }
        self.paths = {}
        for name, (notes, vol) in self.files.items():
            p = folder / f"{name}.wav"
            if not p.exists():
                _tone_wav(p, notes, vol)
            self.paths[name] = p

    def play(self, name: str, loop: bool = False) -> None:
        flags = winsound.SND_FILENAME | winsound.SND_ASYNC | (winsound.SND_LOOP if loop else 0)
        try:
            winsound.PlaySound(str(self.paths[name]), flags)
        except RuntimeError:
            log.warning("could not play %s", name)

    def stop(self) -> None:
        winsound.PlaySound(None, winsound.SND_PURGE)
