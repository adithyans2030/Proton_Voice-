"""Building and running the whole assistant."""
from __future__ import annotations

import ctypes
import gc
import logging
import logging.handlers
import sys
import threading
import time
from pathlib import Path

from proton import __version__
from proton.config import Settings, load_settings

log = logging.getLogger("proton")


def setup_logging(settings: Settings, console: bool = True) -> None:
    handler = logging.handlers.RotatingFileHandler(settings.logs_dir / "proton.log", maxBytes=2_000_000,
                                                   backupCount=3, encoding="utf-8")
    handlers: list[logging.Handler] = [handler]
    if console and sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, handlers=handlers, force=True,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    for noisy in ("comtypes", "urllib3", "faster_whisper"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


_mutex = None


def single_instance() -> bool:
    """False if another Proton is already running (two would fight over the microphone)."""
    global _mutex
    _mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\ProtonVoiceAssistant")
    return ctypes.windll.kernel32.GetLastError() != 183  # ERROR_ALREADY_EXISTS


def build_memory(settings: Settings, llm):
    """Long-term memory (facts + conversation history, recall by meaning) and the learner that feeds it."""
    from proton.memory.learner import Learner
    from proton.memory.store import Embedder, MemoryStore
    store = MemoryStore(settings.data_dir / "memory.db", Embedder(settings.models_dir), settings.memory_days)
    moved = store.import_json_facts(settings.data_dir / "memory.json")
    if moved:
        log.info("moved %d facts from memory.json into memory.db", moved)
    pruned = store.prune()
    if pruned:
        log.info("deleted %d conversations older than %d days", pruned, settings.memory_days)
    threading.Thread(target=store.embedder.embed, args=(["warm up"],), name="embed-warm", daemon=True).start()
    learner = Learner(store, llm, settings.llm_model, notify=lambda t: log.info("learned: %s", t),
                      enabled=settings.memory_learn and llm is not None)
    return store, learner


def build_dialog(settings: Settings, on_due=None, on_missed=None, with_llm: bool = True):
    """The non-audio half: skills, scheduler and dialog. Used by the voice app and by `proton text`."""
    from proton.dialog import Dialog
    from proton.llm import LLM
    from proton.scheduler import Scheduler
    from proton.skills.base import Skills, load_all
    from proton.skills.email import Mail
    from proton.skills.web import Net
    from proton.windows import WindowsPC

    load_all()
    scheduler = Scheduler(settings.data_dir / "schedule.json", on_due=on_due or (lambda i: None), on_missed=on_missed)
    pc = WindowsPC(settings.data_dir, settings.app_aliases)
    from proton.screen import choose_ocr
    choose_ocr(settings.ocr, settings.models_dir)
    llm = LLM(settings.llm_url, settings.llm_model) if with_llm else None
    skills = Skills(settings=settings, scheduler=scheduler, pc=pc, net=Net(), mail=Mail(settings), llm=llm)
    skills.memory, skills.learner = build_memory(settings, llm)
    threading.Thread(target=pc.apps.load, name="app-index", daemon=True).start()
    dialog = Dialog(skills, llm)
    if llm is not None and settings.agent_model:
        from proton.agent.loop import Agent
        dialog.agent = Agent(skills, llm, settings.agent_model, ask=dialog.set_pending)
    return dialog, scheduler, llm


BOOT_ATTEMPTS = 4      # memory-related start-up failures are retried after 20, 40 and 60 s


def is_memory_error(exc: BaseException) -> bool:
    """Out-of-memory, as Python or the model libraries report it (e.g. "mkl_malloc: failed to allocate memory")."""
    if isinstance(exc, MemoryError):
        return True
    text = str(exc).lower()
    return any(w in text for w in ("failed to allocate", "out of memory", "bad_alloc", "not enough memory",
                                   "mkl_malloc", "cannot allocate"))


def build_wake(settings: Settings, vad_class):
    """"nebula" (default), "omi" or another name: tiny Whisper on each spoken snippet.
    "hey_jarvis": the openWakeWord model."""
    from proton.wake import KeywordWake, WhisperWake
    phrase = settings.wake_phrase.lower().replace(" ", "_")
    if phrase in ("hey_jarvis", "jarvis"):
        return KeywordWake(settings.models_dir, "hey_jarvis_v0.1", settings.wake_threshold)
    wake = WhisperWake(settings.models_dir, vad_class(settings.models_dir),   # its own speech detector
                       phrase=settings.wake_phrase)
    wake.warm()
    return wake


def build_routine_runner(dialog, llm, announce):
    """Routines run on their own, so their agent gets no dangerous tools: nobody may be there to say yes."""
    from proton.agent.loop import Agent
    from proton.agent.tools import TOOLS
    from proton.routines import RoutineRunner
    from proton.skills.routines import routines_of
    skills = dialog.skills
    safe_tools = [t for t in TOOLS if t.risk != "danger"]
    factory = None
    if llm is not None and skills.settings.agent_model:
        factory = lambda: Agent(skills, llm, skills.settings.agent_model, ask=lambda p: None, tools=safe_tools)  # noqa: E731
    routines = routines_of(skills)
    routines.sync()
    return RoutineRunner(routines, skills, factory, announce)


class VoiceApp:
    def __init__(self, settings: Settings, ui=None):
        self.settings, self.ui = settings, ui
        self.engine = None
        self.mic = None
        self.ready = threading.Event()
        self.error: str | None = None

    def _state(self, state):
        if self.ui:
            self.ui.set_state(state)

    def _text(self, text, seconds=8):
        if self.ui:
            self.ui.show_text(text, seconds)

    def _view(self, view):
        if self.ui and hasattr(self.ui, "set_view"):
            self.ui.set_view(view)

    def start(self) -> None:
        threading.Thread(target=self._boot, name="boot", daemon=True).start()

    def _boot(self) -> None:
        """Start everything. If memory is too tight (common at login while Windows is still busy, or with other
        heavy programs open), release what was half-loaded, wait and try again instead of giving up."""
        for attempt in range(1, BOOT_ATTEMPTS + 1):
            try:
                self._boot_once()
                return
            except Exception as exc:
                log.exception("start-up failed (attempt %d of %d)", attempt, BOOT_ATTEMPTS)
                if is_memory_error(exc) and attempt < BOOT_ATTEMPTS:
                    wait = 20 * attempt
                    self._state("sleeping")
                    self._text(f"Not enough free memory to start yet. Trying again in {wait} seconds...", wait + 5)
                    gc.collect()
                    time.sleep(wait)
                    continue
                self.error = str(exc)
                self._state("sleeping")
                hint = " Close some programs and restart me." if is_memory_error(exc) else ""
                self._text(f"I couldn't start: {exc}.{hint} See the log in {self.settings.logs_dir}.", 120)
                return

    def _cleanup_partial(self) -> None:
        """Free what a failed start-up attempt already loaded (the voice thread holds its model in memory)."""
        speaker, self._speaker = getattr(self, "_speaker", None), None
        if speaker is not None:
            try:
                speaker.close()
            except Exception:
                pass
        mic, self.mic = self.mic, None
        if mic is not None:
            try:
                mic.close()
            except Exception:
                pass
        self.engine = None

    def _boot_once(self) -> None:
        try:
            from proton.audio import VAD, Mic, Sounds, Transcriber
            from proton.engine import Engine
            from proton.tts import make_speaker

            s = self.settings
            self._state("thinking")
            self._text("Starting up...", 120)
            t0 = time.perf_counter()
            stt_box: dict = {}

            def load_stt():   # the slowest part; load it while everything else starts
                try:
                    stt_box["stt"] = Transcriber(s.models_dir, s.stt_model)
                    stt_box["stt"].warm()
                except Exception as exc:
                    stt_box["error"] = exc
            stt_thread = threading.Thread(target=load_stt, name="load-stt", daemon=True)
            stt_thread.start()
            missed = []
            dialog, scheduler, llm = build_dialog(s, on_due=lambda i: self.engine and self.engine.on_due(i),
                                                  on_missed=missed.extend)
            speaker = self._speaker = make_speaker(s.voice, s.models_dir, s.speech_rate)
            vad, sounds = VAD(s.models_dir), Sounds(s.home / "sounds")
            wake = build_wake(s, VAD)
            stt_thread.join()
            if "error" in stt_box:
                raise stt_box["error"]
            self.engine = Engine(settings=s, dialog=dialog, speaker=speaker, wake=wake, vad=vad, stt=stt_box["stt"],
                                 sounds=sounds, on_state=self._state, on_text=self._text,
                                 on_ui=self._view)
            self.engine.routine_runner = build_routine_runner(dialog, llm, announce=self.engine.say)
            if dialog.skills.learner is not None:   # what it learns appears in the speech bubble (not spoken)
                dialog.skills.learner.notify = lambda t: self._text(t, 8)
            self.mic = Mic(s.mic_device)
            scheduler.start()
            llm_ok = llm.server_up() if llm else False
            if llm:
                threading.Thread(target=self._start_llm, args=(llm,), name="llm-start", daemon=True).start()
            from proton.screen import warm_up
            threading.Thread(target=warm_up, name="ocr-warm", daemon=True).start()
            self.ready.set()
            self._state("idle")
            self._text(f"Say '{s.wake_words}'" + ("" if llm_ok or not llm else " (starting my language model...)"), 8)
            log.info("Nebula %s ready in %.1fs; mic=%s; voice=%s; llm=%s", __version__, time.perf_counter() - t0,
                     self.mic.device_name, speaker.voice_name, "ok" if llm_ok else "starting")
            if s.persona == "butler" and s.greet_on_start:
                from datetime import datetime
                from proton.persona import startup_greeting
                self.engine.say(startup_greeting(datetime.now(), s.address), seconds=6)
            if missed:
                self.engine.on_missed(missed)
            self.engine.run(self.mic.frames())
        except Exception:
            self._cleanup_partial()
            raise

    def _start_llm(self, llm) -> None:
        """Make sure Ollama is running (start it if needed), then load the model so the first question is quick."""
        if not llm.ensure_running(wait=45):
            self._text("I couldn't start Ollama, so I can only do commands for now. Is it installed?", 20)
            return
        if not llm.available():
            self._text(f"Ollama is running but the model {self.settings.llm_model} isn't installed.", 20)
            return
        llm.warm()

    def pause(self):
        if self.engine:
            self.engine.pause()

    def resume(self):
        if self.engine:
            self.engine.resume()

    def stop(self):
        """Safe to call more than once (Exit stops at take-off; the window closing calls it again)."""
        if self.engine:
            self.engine.stopped.set()
            self.engine.interrupt()
            browser = self.engine.dialog.skills.browser
            if browser is not None:
                browser.close()
        mic, self.mic = self.mic, None
        if mic:
            try:
                mic.close()
            except OSError:
                pass


def make_window(settings: Settings):
    """The hologram, or the robot if you chose it (or this PC can't show the hologram)."""
    if settings.ui != "robot":
        from ui.hologram_window import HologramUI, available
        if available():
            settings.ui = "hologram"
            return HologramUI(settings.home, settings.models_dir / "hands")
        settings.ui = "robot"
    from ui.overlay import ProtonOverlay
    return ProtonOverlay()


def run_desktop(settings: Settings) -> None:
    overlay = make_window(settings)
    overlay.wake_words = settings.wake_words
    app = VoiceApp(settings, ui=overlay)
    overlay.pause_callback, overlay.resume_callback = app.pause, app.resume
    overlay.exit_callback = app.stop
    app.start()
    overlay.run()
    app.stop()


def run_headless(settings: Settings) -> None:
    class ConsoleUI:
        def set_state(self, state): print(f"[{state}]", flush=True)
        def show_text(self, text, seconds=8): print(f"  {text}", flush=True)
    app = VoiceApp(settings, ui=ConsoleUI())
    app.start()
    try:
        while not (app.engine and app.engine.stopped.is_set()) and not app.error:
            threading.Event().wait(0.5)
    except KeyboardInterrupt:
        pass
    app.stop()


def main(argv: list[str] | None = None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="proton", description="Nebula, a local voice assistant. Say 'Hey Nebula'.")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("run", help="start with its window (default)")
    sub.add_parser("headless", help="start without a window; status in the console")
    t = sub.add_parser("text", help="type to Nebula instead of speaking (for testing)")
    t.add_argument("--speak", action="store_true", help="also speak the replies")
    sim = sub.add_parser("simulate", help="run the whole voice pipeline on a 16 kHz mono WAV file")
    sim.add_argument("wav", type=Path)
    sub.add_parser("mic-test", help="show live wake-word and speech levels for 15 seconds")
    sub.add_parser("set-email-password", help="store your email app password in Windows Credential Manager")
    a = sub.add_parser("autostart", help="start Nebula when you log in")
    a.add_argument("action", choices=["install", "uninstall", "status"])
    args = p.parse_args(argv)

    settings = load_settings()
    cmd = args.cmd or "run"
    gui = cmd == "run"
    setup_logging(settings, console=not gui)

    if cmd in ("run", "headless"):
        if not single_instance():
            log.info("Proton is already running")
            return 0
        (run_desktop if gui else run_headless)(settings)
        return 0
    if cmd == "text":
        from proton.cli import text_loop
        return text_loop(settings, speak=args.speak)
    if cmd == "simulate":
        from proton.cli import simulate
        return simulate(settings, args.wav)
    if cmd == "mic-test":
        from proton.cli import mic_test
        return mic_test(settings)
    if cmd == "set-email-password":
        from proton.cli import set_email_password
        return set_email_password(settings)
    if cmd == "autostart":
        from proton import autostart
        return autostart.main(args.action)
    return 1
