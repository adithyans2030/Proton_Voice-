"""Nebula's butler manner: varied, courteous, never in the way of the facts."""
import random
from datetime import datetime

import pytest

from proton.persona import chat_persona, startup_greeting, style


class Always(random.Random):
    """A random source that always 'decides yes' and picks the first option, for predictable tests."""
    def random(self): return 0.0
    def choice(self, seq): return seq[0]


class Never(random.Random):
    def random(self): return 0.99
    def choice(self, seq): return seq[0]


@pytest.mark.parametrize("text,intent,expected", [
    ("Timer set for 10 minutes.", "timer.set", "Very good, sir. Timer set for 10 minutes."),
    ("It's 2:00 PM.", "time.now", "It's 2:00 PM, sir."),
    ("Are you sure you want to shut down the computer? Unsaved work will be lost.", "power.shutdown",
     "Are you certain you wish to shut down the computer, sir? Unsaved work will be lost."),
    ("Sorry, I didn't catch a time.", "alarm.set", "My apologies, sir. I didn't catch a time."),
    ("Okay, I'll remind you to call mom in 20 minutes.", "reminder.set",
     "Very good, sir. I'll remind you to call mom in 20 minutes."),
    ("Okay.", "cancel", "Very well, sir."),
    ("You're welcome.", "thanks", "Always a pleasure, sir."),
    ("Good evening, Adi. What can I do for you?", "greet", "Good evening, sir. How may I be of assistance?"),
    ("", "media.next", ""),                                                 # silent stays silent
    ("I couldn't find an app or website called photoshop.", "app.open",
     "I couldn't find an app or website called photoshop."),                # no "Very good" on a failure
])
def test_style(text, intent, expected):
    assert style(text, intent, "sir", Always()) == expected


def test_style_is_varied_and_optional():
    assert style("Timer set for 10 minutes.", "timer.set", "sir", Never()) == "Timer set for 10 minutes."
    assert style("It's 2:00 PM.", "time.now", "", Always()) == "It's 2:00 PM."     # no title configured
    outs = {style("Timer set for 10 minutes.", "timer.set", "sir", random.Random(seed)) for seed in range(40)}
    assert len(outs) >= 4                                                     # not one fixed template


def test_greeting_and_persona_prompt():
    assert startup_greeting(datetime(2026, 12, 24, 9, 0), "sir") == "Good morning, sir. Nebula is online and at your service."
    assert startup_greeting(datetime(2026, 12, 24, 20, 0), "") == "Good evening. Nebula is online and at your service."
    p = chat_persona("sir", "Adi")
    assert "'sir'" in p and "not in every sentence" in p and "not any fictional character" in p
    assert "Adi" in chat_persona("", "Adi")


def test_butler_mode_in_the_dialog(env):
    env.settings.persona, env.settings.address = "butler", "sir"
    out = env.say("Shut down the computer")
    assert out.startswith("Are you certain you wish to shut down the computer, sir?")
    assert env.dialog.pending.prompt == out                                   # the repeated question matches too
    assert env.say("no") == "Very well, sir. I won't."
    env.say("Why is the sky blue?")
    assert "refined British butler" in env.llm.persona and "'sir'" in env.llm.persona


def test_plain_mode_changes_nothing(env):
    assert env.say("Set a timer for 10 minutes") == "Timer set for 10 minutes."
    env.say("Why is the sky blue?")
    assert env.llm.persona == ""


def test_okay_replies_read_formally():
    assert style("Okay, I won't.", None, "sir", Always()) == "Very well, sir. I won't."
    assert style("Okay, I've stopped there. Nothing was sent.", None, "sir", Always()) == \
        "Very well, sir. I've stopped there. Nothing was sent."


def test_app_names_do_not_match_a_different_app(tmp_path):
    import json
    from proton.windows import AppIndex
    cache = tmp_path / "apps.json"
    cache.write_text(json.dumps({"photos": "Microsoft.Windows.Photos", "spotify": "Spotify.exe",
                                 "visual studio code": "Code"}), encoding="utf-8")
    idx = AppIndex(cache)
    assert idx.find("photoshop") is None                   # was matched to Photos before
    assert idx.find("spotfy") == ("spotify", "Spotify.exe")  # a misheard name still works
    assert idx.find("vs code") == ("visual studio code", "Code")
