"""Nebula gets smarter as you use it (shortcuts, corrections) and follows a conversation (follow-ups)."""
from datetime import datetime, timedelta

import pytest

from proton.nlu.followup import resolve
from proton.nlu.parse import normalize
from proton.nlu.rules import Intent, parse
from tests.conftest import NOW


# ── shortcuts ────────────────────────────────────────────────────────────────

def test_learns_from_the_model_then_skips_it(env):
    env.llm.rewrites["Kill the noise"] = ("command", "mute")
    calls = []
    original = env.llm.rewrite
    env.llm.rewrite = lambda t: (calls.append(t), original(t))[1]
    env.say("Kill the noise")
    assert env.pc.muted and calls == ["Kill the noise"]
    env.pc.muted = False
    env.say("Kill the noise")                        # second time: from memory, no model call
    assert env.pc.muted and calls == ["Kill the noise"]
    assert env.skills.memory.shortcuts()[0]["source"] == "learned"


def test_risky_rewrites_are_not_learned(env):
    env.llm.rewrites["Kill the power to this thing"] = ("command", "shut down the computer")
    env.say("Kill the power to this thing")
    env.say("no")
    assert env.skills.memory.shortcuts() == []


def test_teach_a_shortcut(env):
    assert env.say("When I say lights out, I mean lock the computer") == \
        "Understood. When you say “lights out”, I'll lock the computer."
    env.say("Lights out")
    assert env.pc.locked
    assert env.say("What shortcuts have you learned?") == "I know 1 shortcut: “lights out” means lock the computer."
    assert env.say("Forget the shortcut for lights out") == "Forgotten: “lights out”."
    assert env.skills.memory.shortcuts() == []


def test_cannot_redefine_control_words_or_nonsense(env):
    assert env.say("When I say yes, I mean shut down the computer") == "I'd better not change what that phrase means."
    assert env.say("When I say banana, I mean do the floop") == \
        "I'm not sure what “do the floop” should do, so I haven't saved that."


def test_correction_does_it_and_remembers(env):
    env.llm.rewrites["Get rid of the sound"] = ("command", "volume down")
    env.say("Get rid of the sound")
    assert env.pc.volume == 40 and not env.pc.muted
    assert env.say("No, I meant mute") == "My mistake. I'll remember that."      # mute itself says nothing
    assert env.pc.muted
    env.pc.muted = False
    env.say("Get rid of the sound")                  # corrected meaning wins over what was learned
    assert env.pc.muted
    assert env.skills.memory.shortcuts()[0]["source"] == "corrected"


def test_correction_overrides_a_rule(env):
    env.say("Play")                                  # rule: play/pause
    assert env.pc.keys == ["playpause"]
    env.say("I meant next song")
    env.say("Play")
    assert env.pc.keys == ["playpause", "next", "next"]


@pytest.mark.parametrize("text,name", [
    ("When I say lights out, I mean lock the computer", "shortcut.teach"),
    ("No, I meant mute", "shortcut.correct"),
    ("That's not what I meant I wanted volume up", "shortcut.correct"),
    ("I meant next song", "shortcut.correct"),
    ("What shortcuts have you learned?", "shortcut.list"),
    ("Forget the shortcut for lights out", "shortcut.forget"),
    ("Forget that I prefer tea", "memory.forget"),
])
def test_phrasings(text, name):
    i = parse(normalize(text))
    assert i and i.name == name, f"{text!r} -> {i}"


# ── follow-ups ───────────────────────────────────────────────────────────────

def test_weather_follow_ups(env):
    env.say("What's the weather?")
    assert env.say("And tomorrow?").startswith("Tomorrow in Bengaluru")
    assert env.say("What about in Mumbai?").startswith("Tomorrow in Bengaluru")   # place kept the fake geocoder
    assert env.net.calls.count("https://geocoding-api.open-meteo.com/v1/search") == 3


def test_timer_make_it_and_undo(env):
    env.say("Set a timer for 10 minutes")
    assert env.say("Make it 15") == "Timer set for 15 minutes."
    [t] = env.sched.list("timer")
    assert t.duration == 900                         # replaced, not added
    assert env.say("Undo that") == "Undone. The timer is cancelled."
    assert env.sched.list("timer") == []


def test_alarm_and_reminder_moves(env):
    env.say("Wake me up at 7 am")
    assert env.say("Make it 7:30") == "Alarm set for tomorrow at 7:30 AM."
    assert [datetime.fromtimestamp(a.due) for a in env.sched.list("alarm")] == [datetime(2026, 11, 20, 7, 30)]
    env.say("Remind me to call mom in 20 minutes")
    assert env.say("Make it in an hour") == "Okay, I'll remind you to call mom in 1 hour."
    [r] = env.sched.list("reminder")
    assert r.due == (NOW + timedelta(hours=1)).timestamp()


def test_undo_list_note_calendar(env):
    env.say("Add milk to my shopping list")
    assert env.say("Undo that") == "Undone. I've taken milk off your list."
    assert env.say("What's on my to-do list?") == "Your to-do list is empty."
    env.say("Take a note that the key is under the plant")
    assert env.say("Scratch that") == "Undone. That note is deleted."
    env.say("Add dentist appointment to my calendar on Monday at 10 am")
    assert env.say("Undo that") == "Undone. Dentist appointment is off your calendar."
    assert env.sched.list("reminder") == []          # its 10-minute heads-up went too


def test_redo_and_expiry(env):
    env.say("Tell me a joke")
    assert env.say("Another one") != ""              # a joke again
    env.say("Set a timer for 10 minutes")
    env.dialog._last_cmd_at -= 200                   # long ago: no longer a follow-up
    env.say("Make it 15")
    assert [t.duration for t in env.sched.list("timer")] == [600]


def test_resolve_ignores_unrelated_text():
    last = Intent("timer.set", {"seconds": 600})
    assert resolve("make it louder", last, NOW) is None          # not a duration: let the rules handle it
    assert resolve("and tomorrow", last, NOW) is None             # not a weather follow-up
    assert resolve("undo that", Intent("volume.up", {}), NOW) is None
