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
            print("Nebula:", s, flush=True)
            if speaker:
                speaker.say(s)
        text = " ".join(parts)
    else:
        text = reply.text
        print("Nebula:", text or "(no spoken reply)" + (f" [{reply.action}]" if reply.action else ""), flush=True)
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
    if dialog.skills.learner is not None:
        dialog.skills.learner.notify = lambda t: print(f"  ({t})", flush=True)
    speaker = None
    if speak:
        from proton.tts import make_speaker
        speaker = make_speaker(settings.voice, settings.models_dir, settings.speech_rate)
    print(f"Type what you would say after '{settings.wake_words}'. Empty line or Ctrl+C to quit.")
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
    from proton.app import build_wake
    from proton.audio import VAD, Endpointer, Transcriber, wav_frames, FRAME_SECONDS

    t0 = time.perf_counter()
    wake, vad, stt = build_wake(settings, VAD), VAD(settings.models_dir), Transcriber(settings.models_dir, settings.stt_model)
    print(f"models loaded in {time.perf_counter() - t0:.1f}s")
    frames = list(wav_frames(wav))
    woke_at, buf, ep, text = None, [], None, None
    for i, f in enumerate(frames):
        if woke_at is None:
            hit = wake.detect(f)
            if hit:
                woke_at = i * FRAME_SECONDS
                print(f"wake word at {woke_at:.2f}s" + (f", with the request {hit.command!r}" if hit.command else ""))
                if hit.command:
                    text = hit.command
                    break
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
    if text is None:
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


def mic_test(settings: Settings, seconds: float = 20) -> int:
    from proton.app import build_wake
    from proton.audio import VAD, Mic
    wake, vad = build_wake(settings, VAD), VAD(settings.models_dir)
    mic = Mic(settings.mic_device)
    print(f"Microphone: {mic.device_name}. Say '{settings.wake_words}' (or '{settings.wake_words}, what time is it?') a few times. "
          f"({seconds:.0f} s)")
    end = time.monotonic() + seconds
    wakes = 0
    for f in mic.frames():
        v = vad.prob(f)
        level = int(min(1.0, abs(f).mean() / 3000) * 30)
        print(f"\rlevel {'#' * level:<30} speech {v:4.2f}  wakes {wakes}", end="", flush=True)
        hit = wake.detect(f)
        if hit:
            wakes += 1
            print("\n  WOKE" + (f" with the request: {hit.command!r}" if hit.command else ""), flush=True)
        if time.monotonic() > end:
            break
    mic.close()
    print(f"\n{wakes} wake-up(s) detected.")
    if not wakes:
        print(f"The wake word wasn't detected: speak a little closer and say '{settings.wake_words}' clearly.")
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
