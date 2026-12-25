"""Talking without repeating the name, the extra names, and the hologram as Nebula's window."""
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from proton.engine import IDLE, LISTENING
from proton.nlu.parse import normalize
from proton.nlu.rules import parse
from proton.wake import match_wake
from tests.test_engine import QUIET, SPEECH, WAKE, frames, make, wait_for  # noqa: F401

NAMES = "nebula, buddy, bud, fred"


@pytest.mark.parametrize("heard,woke,rest", [
    ("Hey Nebula, what time is it?", True, "what time is it?"),
    ("Hey Buddy.", True, ""),
    ("Hey bud, open Chrome.", True, "open Chrome."),
    ("Hey Fred, what's the weather?", True, "what's the weather?"),
    ("Hey Fed", True, ""),
    ("Buddy, set a timer for 5 minutes.", True, "set a timer for 5 minutes."),
    ("Buddy, look at that!", False, ""),          # talking to a friend
    ("Buddy.", False, ""),
    ("Fred is coming over tonight.", False, ""),
    ("Buddy, is it raining?", True, "is it raining?"),
    ("A Nebula", True, ""),                       # "Hey Nebula", misheard
    ("A nebula is a cloud of gas.", False, ""),
    ("Fred called me yesterday.", False, ""),
    ("The budget is due.", False, ""),
    ("Hey, the bus is here.", False, ""),
])
def test_all_the_names_wake_it(heard, woke, rest):
    assert match_wake(heard, NAMES) == (woke, rest)


def test_names_are_not_part_of_the_request():
    from proton.config import Settings
    assert normalize("Hey bud, what time is it?") == normalize("What time is it, buddy?") == "what time is it"
    assert normalize("Remind me to call my buddy") == "remind me to call my buddy"
    assert Settings(home=None, wake_phrase=NAMES).wake_words == "Hey Nebula"


def talk(eng, *parts):
    eng.run(frames(*parts))


def test_the_next_request_needs_no_name(make, env):
    env.settings.follow_up_seconds = 5
    eng = make(["what time is it", "set a timer for 5 minutes", "thank you"])
    talk(eng, (WAKE, 1), (SPEECH, 8), (QUIET, 12))
    assert wait_for(lambda: eng.state == LISTENING and len(eng.speaker.said) == 1)
    talk(eng, (QUIET, 20), (SPEECH, 8), (QUIET, 12))
    assert wait_for(lambda: eng.state == LISTENING and len(eng.speaker.said) == 2)
    assert "5 minutes" in eng.speaker.said[1]
    talk(eng, (SPEECH, 8), (QUIET, 12))
    assert wait_for(lambda: eng.state == IDLE and len(eng.speaker.said) == 3)       # "thank you" ends it
    assert eng.sounds.played.count("close") == 0


def test_people_talking_in_the_room_are_ignored(make, env):
    env.settings.follow_up_seconds = 5
    eng = make(["what time is it", "yeah I saw him at the shop yesterday", "how much time is left"])
    shown = []
    eng.on_text = lambda t, s: shown.append(t)
    talk(eng, (WAKE, 1), (SPEECH, 8), (QUIET, 12))
    assert wait_for(lambda: eng.state == LISTENING and len(eng.speaker.said) == 1)
    until = eng._open_until
    talk(eng, (SPEECH, 8), (QUIET, 12))
    assert wait_for(lambda: eng.state == LISTENING and not eng.stt.texts[1:])
    assert len(eng.speaker.said) == 1 and not any("shop" in t for t in shown)
    assert eng._open_until == until                       # chatter doesn't keep it listening longer
    talk(eng, (SPEECH, 8), (QUIET, 12))
    assert wait_for(lambda: len(eng.speaker.said) == 2)


def test_conversation_ends_quietly(make, env):
    env.settings.follow_up_seconds = 2
    eng = make(["what time is it"])
    talk(eng, (WAKE, 1), (SPEECH, 8), (QUIET, 12))
    assert wait_for(lambda: eng.state == LISTENING)
    talk(eng, (QUIET, 30))
    assert eng.state == IDLE and "close" not in eng.sounds.played


def test_thank_you_dropped_as_noise_still_ends_it(make, env):
    env.settings.follow_up_seconds = 5
    eng = make(["what time is it", ""])
    talk(eng, (WAKE, 1), (SPEECH, 8), (QUIET, 12))
    assert wait_for(lambda: eng.state == LISTENING and eng.speaker.said)
    eng.stt.dropped = "thank you"
    talk(eng, (SPEECH, 8), (QUIET, 12))
    assert wait_for(lambda: eng.state == IDLE) and len(eng.speaker.said) == 1


def test_the_name_alone_in_a_conversation_gets_full_attention(make, env):
    env.settings.follow_up_seconds, env.settings.wake_phrase = 5, NAMES
    eng = make(["what time is it", "Hey buddy", "Buddy, what time is it?"])
    talk(eng, (WAKE, 1), (SPEECH, 8), (QUIET, 12))
    assert wait_for(lambda: eng.state == LISTENING and eng.speaker.said)
    talk(eng, (SPEECH, 8), (QUIET, 12))
    assert wait_for(lambda: eng.state == LISTENING and eng._open_until is None)
    talk(eng, (SPEECH, 8), (QUIET, 12))
    assert wait_for(lambda: len(eng.speaker.said) == 2)


def test_reminders_can_speak_while_it_waits_for_more(make, env):
    env.settings.follow_up_seconds = 5
    eng = make(["what time is it"])
    talk(eng, (WAKE, 1), (SPEECH, 8), (QUIET, 12))
    assert wait_for(lambda: eng.state == LISTENING)
    eng.say("Reminder: tea.")
    assert wait_for(lambda: "Reminder: tea." in eng.speaker.said, 1)


@pytest.mark.parametrize("heard,mine", [
    ("What's the weather tomorrow?", True), ("Open Chrome.", True), ("Write me a poem about rain.", True),
    ("Could you check that again?", True), ("Zoom in.", True), ("Thanks.", True), ("Never mind.", True),
    ("Yeah.", False), ("Okay.", False), ("", False), ("He said it was fine.", False),
    ("Laudment.", False), ("And then we went home after the match with everyone from the office", False),
])
def test_meant_for_me(env, heard, mine):
    assert env.dialog.meant_for_me(heard) is mine


def test_one_breath_requests_get_the_better_recogniser(make, env):
    import numpy as np
    from proton.wake import WakeHit
    for better, small in (("Hey Nebula, what time is it?", "what thyme easy"), ("", "what time is it")):
        eng = make([better])
        eng._respond_one_breath(WakeHit(1.0, small, np.zeros(1280, np.int16)), eng._turn,
                                __import__("proton.engine", fromlist=["Timing"]).Timing(woke=0.0))
        assert "2:00 PM" in eng.speaker.said[0]


def test_parakeet_is_used_and_whisper_is_the_fallback(monkeypatch, tmp_path):
    import numpy as np
    from proton.audio import Transcriber
    heard = SimpleNamespace(recognize=lambda a, sample_rate: "Open gestures.")
    monkeypatch.setitem(sys.modules, "onnx_asr", SimpleNamespace(load_model=lambda *a, **k: heard))
    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=lambda *a, **k: "whisper"))
    assert Transcriber(tmp_path, "parakeet").model == "whisper"                    # not downloaded
    (tmp_path / "parakeet").mkdir()
    (tmp_path / "parakeet" / "encoder-model.int8.onnx").write_bytes(b"")
    assert Transcriber(tmp_path, "parakeet").transcribe(np.zeros(1600, np.int16)) == "Open gestures."


def test_a_late_start_is_not_cut_short():
    from proton.audio import Endpointer
    ep = Endpointer(start_timeout=15)
    assert {ep.feed(0.0) for _ in range(170)} == {"waiting"}             # 13.6 s of quiet
    assert "done" not in [ep.feed(0.9) for _ in range(100)]              # then 8 s of talking


@pytest.mark.parametrize("said,action", [
    ("Zoom in", "in"), ("Zoom out a little", "out"), ("Zoom in on the hologram", "in"), ("Make the orb smaller", "out"),
    ("Spin the hologram", "spin"), ("Rotate it to the left", "spin_left"), ("Turn the orb right", "spin_right"),
    ("Stop spinning", "spin_stop"), ("Reset the view", "reset"),
    ("Turn on hand gestures", "gestures_on"), ("Switch off the hand tracking", "gestures_off"),
    ("Can you switch off justice?", "gestures_off"), ("Open districts", "gestures_on"),
    ("Hand gestures off", "gestures_off"), ("Hand gestures", "gestures_on"), ("Disable gestures", "gestures_off"),
    ("Let me control the hologram with my hands", "gestures_on"),
])
def test_hologram_commands(env, said, action):
    reply = env.dialog.handle(said)
    assert reply.action == "holo." + action and reply.text
    env.settings.ui = "robot"
    assert env.dialog.handle(said).action is None


@pytest.mark.parametrize("said,intent", [
    ("Make yourself full screen", "ui.console"), ("Full screen", "window.maximize"), ("Make it bigger", "ui.console"), ("Expand", "ui.console"),
    ("Make yourself small", "ui.compact"), ("Go small", "ui.compact"),
    ("What can you do?", "help"), ("What all can you do?", "help"), ("What features do you have?", "help"),
    ("List your abilities", "help"), ("Turn on the fan", "home.set"), ("Turn right", None),
    ("What features does the new phone have?", None),
])
def test_views_and_features(said, intent):
    found = parse(normalize(said))
    assert (found.name if found else None) == intent


def test_help_mentions_the_hologram_and_conversation(env):
    env.settings.follow_up_seconds = 15
    text = env.say("What can you do?")
    assert "hand gestures" in text and "keep talking" in text
    env.settings.ui, env.settings.follow_up_seconds = "robot", 0
    text = env.say("What can you do?")
    assert "hand gestures" not in text and "keep talking" not in text


class Event(list):
    def __iadd__(self, fn): self.append(fn); return self
    def __isub__(self, fn): self.remove(fn); return self


def test_hologram_window_passes_everything_on(monkeypatch, tmp_path):
    from ui import hologram_window
    closed, scripts = threading.Event(), []
    window = SimpleNamespace(run_js=scripts.append, destroy=closed.set,
                             events=SimpleNamespace(loaded=Event(), shown=Event(), closed=Event()))

    def start(**kw):
        assert kw["private_mode"] is False
        for fn in list(window.events.loaded):
            fn()
        assert closed.wait(5)
    created = {}
    monkeypatch.setitem(sys.modules, "webview", SimpleNamespace(
        create_window=lambda *a, **kw: created.update(kw, url=a[1]) or window, start=start))
    monkeypatch.setattr(hologram_window, "serve", lambda hands, real=hologram_window.serve: real(hands, 0))
    ui = hologram_window.HologramUI(tmp_path)
    monkeypatch.setattr(ui, "_on_window", lambda fn: None)
    pressed = []
    ui.pause_callback, ui.resume_callback = lambda: pressed.append("pause"), lambda: pressed.append("resume")
    ui.exit_callback = lambda: pressed.append("exit")
    ui.set_state("thinking")                              # before the page is there: kept for later
    runner = threading.Thread(target=ui.run)
    runner.start()
    ui.show_text("“</script> 'hi'”", 4)
    ui.set_view("hologram")
    ui.set_view("holo.spin")
    ui.set_view("compact")
    buttons = created["js_api"] if wait_for(lambda: "js_api" in created) else None
    for name in ("pause", "resume", "large", "nonsense"):
        buttons.press(name)
    assert wait_for(lambda: len(scripts) == 9)
    assert scripts[0] == 'nebula.start("Hey Nebula")' and '"thinking"' in scripts[1]
    assert '"view": "large"' in scripts[3] and '"action": "spin"' in scripts[4] and '"view": "small"' in scripts[5]
    assert '"sleeping"' in scripts[6] and '"idle"' in scripts[7] and '"large"' in scripts[8]
    buttons.press("exit")
    runner.join(5)
    assert not runner.is_alive() and pressed == ["pause", "resume", "exit"]


def test_robot_is_the_fallback(monkeypatch, tmp_path):
    from proton import app
    from proton.config import Settings
    from ui import hologram_window
    monkeypatch.setitem(sys.modules, "ui.overlay", SimpleNamespace(ProtonOverlay=lambda: "robot"))
    monkeypatch.setattr(hologram_window, "available", lambda: False)
    settings = Settings(home=tmp_path)
    assert app.make_window(settings) == "robot" and settings.ui == "robot"
    monkeypatch.setattr(hologram_window, "available", lambda: True)
    assert app.make_window(settings) == "robot"           # chosen in the config
    settings.ui = "hologram"
    assert isinstance(app.make_window(settings), hologram_window.HologramUI)
