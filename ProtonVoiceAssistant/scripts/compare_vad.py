"""The current Silero voice-activity detector against the old one, on Piper speech mixed with noise (no microphone)."""
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from proton.audio import FRAME, RATE, VAD      # noqa: E402
from proton.config import default_home          # noqa: E402

SENTENCES = ["Nebula, what time is it?", "Set a timer for ten minutes.", "Open Chrome and search for the weather.",
             "Remind me to call Priya at five.", "Stop."]


def speech(models: Path) -> list[np.ndarray]:
    from piper import PiperVoice
    voice = PiperVoice.load(str(next((models / "piper").glob("*.onnx"))))
    clips = []
    for text in SENTENCES:
        pcm = np.concatenate([c.audio_int16_array for c in voice.synthesize(text)]).astype(float)
        n = int(len(pcm) * RATE / voice.config.sample_rate)
        clips.append(np.interp(np.linspace(0, len(pcm) - 1, n), np.arange(len(pcm)), pcm))
    return clips


def noises(n: int) -> dict[str, np.ndarray]:
    rng, t = np.random.default_rng(1), np.arange(n) / RATE
    white = rng.normal(0, 1, n)
    fan = np.convolve(white, np.ones(24) / 24, "same") * 4 + 0.6 * np.sin(2 * np.pi * 120 * t)
    typing = np.zeros(n)
    for at in rng.integers(0, n - 800, n // 2500):
        typing[at:at + 800] += rng.normal(0, 6, 800) * np.exp(-np.arange(800) / 90)
    music = sum(np.sin(2 * np.pi * f * t) * (0.5 + 0.5 * np.sin(2 * np.pi * 2 * t + f)) for f in (262, 330, 392, 523))
    return {"quiet room": white * 0.02, "fan": fan, "typing": typing, "music": music, "hiss": white}


if __name__ == "__main__":
    models = default_home() / "models"
    detectors = {"new": VAD(models), "old": VAD.__new__(VAD)}
    from openwakeword.vad import VAD as Silero
    detectors["old"]._old = Silero(model_path=str(models / "openwakeword" / "silero_vad.onnx"))
    gap = np.zeros(int(1.5 * RATE))
    audio = np.concatenate([gap] + [x for c in speech(models) for x in (c, gap)])
    audio = audio[:len(audio) // FRAME * FRAME]
    level = np.sqrt((audio.reshape(-1, FRAME) ** 2).mean(axis=1))
    said, silent = level > 400, level < 5
    for name, noise in noises(len(audio)).items():
        for snr in (10, 0):
            mix = audio + noise / np.sqrt((noise ** 2).mean()) * np.sqrt((audio[np.repeat(said, FRAME)] ** 2).mean()) \
                / 10 ** (snr / 20) * (0.02 if name == "quiet room" else 1)
            frames = mix.clip(-32768, 32767).astype(np.int16).reshape(-1, FRAME)
            for which, vad in detectors.items():
                vad.reset()
                t0 = time.perf_counter()
                p = np.array([vad.prob(f) for f in frames])
                ms = (time.perf_counter() - t0) / len(frames) * 1000
                print(f"{name:11s} noise -{snr:2d} dB  {which}: speech caught {100 * (p[said] >= .5).mean():5.1f}%   "
                      f"false alarms {100 * (p[silent] >= .5).mean():5.1f}%   {ms:.2f} ms/frame")
