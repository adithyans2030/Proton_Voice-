"""Helper commands: typed conversation, WAV simulation, microphone test, email password."""
from __future__ import annotations

import getpass
import time
from pathlib import Path

from proton.app import build_dialog
from proton.config import Settings


def _print_reply(reply, speaker=None) -> str:
    if reply.sentences is not None:
        parts = []
        for s in reply.sentences:
            parts.append(s)
            print("Jarvis:", s, flush=True)
            if speaker:
                speaker.say(s)
        text = " ".join(parts)
    else:
        text = reply.text
        print("Jarvis:", text or "(no spoken reply)" + (f" [{reply.action}]" if reply.action else ""), flush=True)
        if speaker:
            speaker.say(text)
    if speaker:
        speaker.wait(60)
    return text


def text_loop(settings: Settings, speak: bool = False) -> int:
    def due(item):
        print(f"\n*** {item.kind.upper()}: {item.label or 'done'} ***\nYou: ", end="", flush=True)
    dialog, scheduler, llm = build_dialog(settings, on_due=due,
                                          on_missed=lambda items: print(f"(missed while off: {[i.label or i.kind for i in items]})"))
    scheduler.start()
    speaker = None
    if speak:
        from proton.tts import Speaker
        speaker = Speaker(settings.voice, settings.speech_rate)
    print("Type what you would say after 'Hey Jarvis'. Empty line or Ctrl+C to quit.")
    try:
        while True:
            line = input("You: ").strip()
            if not line:
                break
            _print_reply(dialog.handle(line), speaker)
    except (KeyboardInterrupt, EOFError):
        pass
    scheduler.stop()
    return 0


def simulate(settings: Settings, wav: Path) -> int:
    """Feed a recording through wake word -> endpointing -> speech-to-text -> dialog, printing each step."""
    import numpy as np
    from proton.audio import VAD, Endpointer, Transcriber, WakeWord, wav_frames, FRAME_SECONDS

    wake, vad = WakeWord(settings.models_dir), VAD(settings.models_dir)
    t0 = time.perf_counter()
    stt = Transcriber(settings.models_dir)
    print(f"models loaded in {time.perf_counter() - t0:.1f}s")
    frames = list(wav_frames(wav))
    woke_at, buf, ep = None, [], None
    for i, f in enumerate(frames):
        if woke_at is None:
            score = wake.score(f)
            if score >= settings.wake_threshold:
                woke_at = i * FRAME_SECONDS
                print(f"wake word at {woke_at:.2f}s (score {score:.2f})")
                ep = Endpointer()
            continue
        buf.append(f)
        r = ep.feed(vad.prob(f))
        if r in ("done", "timeout"):
            print(f"end of speech: {r} after {ep.elapsed:.2f}s")
            break
    if woke_at is None:
        print("wake word NOT detected")
        return 1
    t0 = time.perf_counter()
    text = stt.transcribe(np.concatenate(buf)) if buf else ""
    print(f"heard: {text!r} ({time.perf_counter() - t0:.2f}s)")
    # a throw-away data folder, so a simulated "set a timer" doesn't create a real one
    import dataclasses
    import tempfile
    scratch = Path(tempfile.mkdtemp(prefix="proton-sim-"))
    (scratch / "data").mkdir()
    dialog, _, _ = build_dialog(dataclasses.replace(settings, home=scratch))
    t0 = time.perf_counter()
    reply = dialog.handle(text)
    spoken = _print_reply(reply)
    print(f"understood + answered in {time.perf_counter() - t0:.2f}s")
    return 0 if spoken or reply.action else 1


def mic_test(settings: Settings, seconds: float = 15) -> int:
    from proton.audio import VAD, Mic, WakeWord
    mic, wake, vad = Mic(settings.mic_device), WakeWord(settings.models_dir), VAD(settings.models_dir)
    print(f"Microphone: {mic.device_name}. Say 'Hey Jarvis' a few times. ({seconds:.0f} s)")
    end = time.monotonic() + seconds
    best = 0.0
    for f in mic.frames():
        w, v = wake.score(f), vad.prob(f)
        best = max(best, w)
        level = int(min(1.0, abs(f).mean() / 3000) * 30)
        print(f"\rlevel {'#' * level:<30} speech {v:4.2f}  wake {w:4.2f}  best {best:4.2f}", end="", flush=True)
        if time.monotonic() > end:
            break
    mic.close()
    print(f"\nBest wake score {best:.2f}; threshold is {settings.wake_threshold}.")
    if best < settings.wake_threshold:
        print("Wake word was not detected: speak closer, or lower [wake_word] threshold in", settings.config_path)
    return 0


def set_email_password(settings: Settings) -> int:
    from proton.skills.email import set_password
    if not settings.email_address:
        print(f"First put your address under [email] in {settings.config_path}")
        return 1
    pw = getpass.getpass(f"App password for {settings.email_address} (input hidden): ").strip()
    if not pw:
        return 1
    set_password(settings.email_address, pw.replace(" ", ""))
    print("Saved in Windows Credential Manager.")
    return 0
