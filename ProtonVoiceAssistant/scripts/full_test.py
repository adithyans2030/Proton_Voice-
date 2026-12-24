"""Try the whole application: the real robot window, wake word, speech recognition, language model, camera,
browser and hologram, with spoken commands (made by Piper) in place of the microphone.

    python scripts\\full_test.py [words...]      only the commands containing one of these words

Windows open and close while it runs and the camera takes a picture. Timers, notes and memory go to a scratch
folder. Replies are printed instead of spoken, so another Nebula that is running won't hear them.
"""
import dataclasses
import logging
import queue
import re
import sys
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import proton.audio as audio                       # noqa: E402
import proton.tts as tts                           # noqa: E402
from proton.app import VoiceApp                    # noqa: E402
from proton.config import Settings, load_settings  # noqa: E402

REAL = load_settings()
STEPS = [  # (what is said, what the reply must contain (regular expression))
    ("Nebula, what time is it?", r"\d+:\d\d"),
    ("Nebula, what is eighteen percent of two thousand four hundred and fifty?", r"441"),
    ("Nebula, set a timer for ten minutes.", r"10 minutes"),
    ("Nebula, how much time is left?", r"9 minutes|10 minutes"),
    ("Nebula, cancel the timer.", r"(?i)cancel"),
    ("Nebula, take a note that the meeting moved to Friday.", r"(?i)not"),
    ("Nebula, what's the weather?", r"(?i)degrees|°"),
    ("Nebula, what's the world news?", r"BBC"),
    ("Nebula, what am I looking at?", r"\w+ \w+"),
    ("Nebula, what do you see?", r"(?i)I can see|don't recogni[sz]e"),
    ("Nebula, how many people are in the room?", r"(?i)see (?:one|two|three|anyone)|can't see anyone"),
    ("Nebula, browse to Wikipedia.", r"Wikipedia.* is open"),
    ("Nebula, stop browsing.", r"Closed my browser"),
    ("Nebula, show the hologram.", r"(?i)hologram"),
    ("Nebula, close the hologram.", r"(?i)hologram"),
    ("Nebula, enter space.", r"(?i)console"),
    ("Nebula, exit space.", r"\w"),
    ("Nebula, why is the sky blue?", r"(?i)scatter|light"),
]


class TestSettings(Settings):
    models_dir = property(lambda self: REAL.home / "models")


class FakeMic:
    device_name = "spoken test commands"

    def __init__(self, hint=""):
        self.q, self.open = queue.Queue(), True

    def frames(self):
        rng, due = np.random.default_rng(0), time.monotonic()
        while self.open:
            due += audio.FRAME_SECONDS
            time.sleep(max(0, due - time.monotonic()))
            try:
                yield self.q.get_nowait()
            except queue.Empty:
                yield rng.normal(0, 20, audio.FRAME).astype(np.int16)

    def close(self):
        self.open = False


class PrintedVoice:
    voice_name, speaking = "printed", False

    def __init__(self): self.said = []
    def say(self, text): self.said.append(text)
    def stop(self): pass
    def wait(self, timeout=None): return True
    def close(self): pass


def speech(voice, text):
    pcm = np.concatenate([c.audio_int16_array for c in voice.synthesize(text)]).astype(float)
    n = int(len(pcm) * audio.RATE / voice.config.sample_rate)
    pcm = np.interp(np.linspace(0, len(pcm) - 1, n), np.arange(len(pcm)), pcm) + np.random.default_rng(1).normal(0, 60, n)
    pcm = np.pad(pcm, (0, -n % audio.FRAME)).clip(-32768, 32767).astype(np.int16)
    return pcm.reshape(-1, audio.FRAME)


def main() -> int:
    from piper import PiperVoice
    from proton.browser import Browser
    from ui.overlay import ProtonOverlay
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    steps = [s for s in STEPS if not sys.argv[1:] or any(w.lower() in s[0].lower() for w in sys.argv[1:])]
    home = Path(tempfile.mkdtemp(prefix="nebula-test-"))
    fields = {f.name: getattr(REAL, f.name) for f in dataclasses.fields(Settings)}
    settings = TestSettings(**{**fields, "home": home, "greet_on_start": False})
    settings.data_dir.mkdir()
    settings.logs_dir.mkdir()
    out = PrintedVoice()
    audio.Mic, tts.make_speaker = FakeMic, lambda *a: out
    audio.Sounds.play = lambda *a, **k: None
    overlay = ProtonOverlay()
    app = VoiceApp(settings, ui=overlay)
    failed: list[str] = []

    def drive():
        try:
            t0 = time.time()
            app.start()
            while not app.ready.is_set() and not app.error and time.time() - t0 < 180:
                time.sleep(0.2)
            if not app.ready.is_set():
                failed.append(f"start-up: {app.error or 'took too long'}")
                return
            print(f"started in {time.time() - t0:.1f}s", flush=True)
            app.engine.dialog.skills.browser = Browser(REAL.home / "browser")
            voice = PiperVoice.load(str(next((settings.models_dir / "piper").glob("en_GB*.onnx"),
                                             next((settings.models_dir / "piper").glob("*.onnx")))))
            for text, want in steps:
                out.said.clear()
                for frame in speech(voice, text):
                    app.mic.q.put(frame)
                while not app.mic.q.empty():
                    time.sleep(0.05)
                t0 = time.time()
                while time.time() - t0 < 60 and not (out.said and app.engine.state == "idle"):
                    if not out.said and time.time() - t0 > 12 and app.engine.state == "idle":
                        break                                  # it never woke up
                    time.sleep(0.05)
                reply, secs = " ".join(out.said), time.time() - t0
                ok = bool(re.search(want, reply))
                if "hologram" in text:
                    time.sleep(4)
                    ok = ok and overlay.hologram.showing == ("show" in text)
                if "space" in text:
                    time.sleep(1)
                    ok = ok and overlay._view == ("console" if "enter" in text else "compact")
                if not ok:
                    failed.append(text)
                shown = f"({len(reply)} characters about your screen)" if "looking at" in text and ok else reply
                print(f"{'ok  ' if ok else 'FAIL'} {secs:5.1f}s  {text}  ->  {shown[:170]!r}", flush=True)
        finally:
            import psutil
            print(f"memory used: {psutil.Process().memory_info().private / 1e6:.0f} MB")
            app.stop()
            overlay.root.after(0, overlay.stop)

    threading.Thread(target=drive, daemon=True).start()
    overlay.run()
    print(f"{len(steps) - len(failed)} of {len(steps)} worked" + (f"; failed: {failed}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
