from datetime import date, datetime

import pytest

from proton.nlu.parse import normalize, parse_duration, resolve_time, say_duration, say_time, parse_date
from proton.nlu.rules import parse, looks_like_question

NOW = datetime(2026, 11, 19, 14, 0)  # a Thursday afternoon


@pytest.mark.parametrize("raw,expected", [
    ("Hey Omi, set a timer for twenty-five minutes.", "set a timer for 25 minutes"),
    ("Can you please wake me up at 7.30 a.m.?", "wake me up at 7:30 am"),
    ("Set volume to 40%.", "set volume to 40 percent"),
    ("Add milk to my to-do list.", "add milk to my to do list"),
    ("What's the weather?", "what's the weather"),
    ("Remind me at 5pm to call Mom.", "remind me at 5 pm to call mom"),
    ("Set a timer for 2.5 minutes", "set a timer for 2.5 minutes"),
    ("The tea one", "the tea one"),
    ("Next one", "next one"),
    ("One hour", "1 hour"),
    ("Twenty one minutes", "21 minutes"),
])
def test_normalize(raw, expected):
    assert normalize(raw) == expected


@pytest.mark.parametrize("text,seconds", [
    ("10 minutes", 600), ("an hour and a half", 5400), ("1 hour 30 minutes", 5400),
    ("1 hour and 30 minutes", 5400), ("half an hour", 1800), ("90 seconds", 90), ("a minute", 60),
    ("2.5 minutes", 150), ("2 and a half minutes", 150), ("5 mins", 300), ("3 hours", 10800),
    ("no duration here", None), ("in a moment", None),
])
def test_duration(text, seconds):
    assert parse_duration(text) == seconds


def test_say_duration():
    assert say_duration(3725) == "1 hour, 2 minutes and 5 seconds"
    assert say_duration(60) == "1 minute"
    assert say_duration(90) == "1 minute and 30 seconds"


@pytest.mark.parametrize("text,expected", [
    ("wake me up at 7 am", datetime(2026, 11, 20, 7, 0)),
    ("at 7:30 pm", datetime(2026, 11, 19, 19, 30)),
    ("at 3", datetime(2026, 11, 19, 15, 0)),             # 3 am passed -> next 3 is 3 pm today
    ("at 1", datetime(2026, 11, 20, 1, 0)),              # 1 pm passed -> 1 am tomorrow
    ("at 6 tomorrow", datetime(2026, 11, 20, 6, 0)),     # tomorrow: earliest 6 = 6 am
    ("at 9 tonight", datetime(2026, 11, 19, 21, 0)),
    ("at noon tomorrow", datetime(2026, 11, 20, 12, 0)),
    ("at half past 6", datetime(2026, 11, 19, 18, 30)),
    ("at quarter to 8", datetime(2026, 11, 19, 19, 45)),
    ("on monday at 9 am", datetime(2026, 11, 23, 9, 0)),
    ("at 7 30 pm", datetime(2026, 11, 19, 19, 30)),
    ("at 18:15", datetime(2026, 11, 19, 18, 15)),
    ("at 7 oclock", datetime(2026, 11, 19, 19, 0)),
    ("for 10 minutes", None),
    ("nothing", None),
])
def test_resolve_time(text, expected):
    assert resolve_time(text, NOW) == expected


def test_parse_date():
    today = NOW.date()
    assert parse_date("next thursday", today) == date(2026, 11, 26)
    assert parse_date("on thursday", today) == today
    assert parse_date("on the 25th december", today) == date(2026, 12, 25)
    assert parse_date("december 1st", today) == date(2026, 12, 1)
    assert parse_date("on the 5th", today) == date(2026, 12, 5)
    assert parse_date("march 3", today) == date(2027, 3, 3)


def test_say_time():
    assert say_time(datetime(2026, 11, 19, 19, 30), NOW) == "7:30 PM"
    assert say_time(datetime(2026, 11, 20, 7, 0), NOW) == "tomorrow at 7 AM"
    assert say_time(datetime(2026, 11, 23, 9, 0), NOW) == "on Monday at 9 AM"


def I(text):  # noqa: E743 - short helper for the table below
    intent = parse(normalize(text))
    return (intent.name, intent.slots) if intent else None


@pytest.mark.parametrize("text,name,slots", [
    ("Stop.", "stop", {}),
    ("Never mind", "cancel", {}),
    ("Yes please", "yes", {}),
    ("No", "no", {}),
    ("What time is it?", "time.now", {}),
    ("What's the date today?", "date.today", {}),
    ("Set a timer for 10 minutes", "timer.set", {"seconds": 600, "label": None}),
    ("Set a pasta timer for 12 minutes", "timer.set", {"seconds": 720, "label": "pasta"}),
    ("Set a timer for 5 minutes for the eggs", "timer.set", {"seconds": 300, "label": "eggs"}),
    ("10 minute timer", "timer.set", {"seconds": 600, "label": None}),
    ("Set a timer", "timer.set", {"seconds": None, "label": None}),
    ("Cancel the timer", "timer.cancel", {"label": None, "all": False}),
    ("Cancel the pasta timer", "timer.cancel", {"label": "pasta", "all": False}),
    ("How much time is left on my timer?", "timer.remaining", {}),
    ("Wake me up at 7 am", "alarm.set", {"text": "wake me up at 7 am"}),
    ("Set an alarm for 6:30", "alarm.set", {"text": "set an alarm for 6:30"}),
    ("Set an alarm in 20 minutes", "alarm.set", {"text": "set an alarm in 20 minutes", "in_seconds": 1200}),
    ("What alarms do I have?", "alarm.list", {}),
    ("Cancel my alarm", "alarm.cancel", {"all": False, "text": "cancel my alarm"}),
    ("Remind me to call mom in 20 minutes", "reminder.set",
     {"text": "call mom", "in_seconds": 1200, "when_text": "to call mom in 20 minutes"}),
    ("Remind me in an hour to take my medicine", "reminder.set",
     {"text": "take my medicine", "in_seconds": 3600, "when_text": "in an hour to take my medicine"}),
    ("Remind me at 5 pm to submit the assignment", "reminder.set",
     {"text": "submit the assignment", "in_seconds": None, "when_text": "at 5 pm to submit the assignment"}),
    ("Remind me to pay rent tomorrow at 9 am", "reminder.set",
     {"text": "pay rent", "in_seconds": None, "when_text": "to pay rent tomorrow at 9 am"}),
    ("Remind me in like ten minutes to check the oven", "reminder.set",
     {"text": "check the oven", "in_seconds": 600}),
    ("Wake me up in like twenty minutes", "alarm.set", {"in_seconds": 1200}),
    ("Let me know in 15 minutes that the laundry is done", "reminder.set",
     {"text": "that the laundry is done", "in_seconds": 900}),
    ("Make it a bit quieter, like thirty percent", "volume.set", {"level": 30}),
    ("Put on some Taylor Swift", "music.play", {"query": "taylor swift"}),
    ("Jot down that the meeting moved to Friday", "note.add", {"text": "the meeting moved to friday"}),
    ("Skip this one, I hate it", "media.next", {}),
    ("I should probably write down that I owe Priya 200 rupees", "note.add", {"text": "i owe priya 200 rupees"}),
    ("When is my next meeting?", "calendar.list", {}),
    ("I need to remember to buy eggs", "reminder.set", {"text": "buy eggs", "in_seconds": None}),
    ("Don't let me forget to water the plants tomorrow at 8 am", "reminder.set", {"text": "water the plants"}),
    ("What are my reminders?", "reminder.list", {}),
    ("Add milk to my shopping list", "todo.add", {"item": "milk"}),
    ("Add finish the report to my to-do list", "todo.add", {"item": "finish the report"}),
    ("What's on my to-do list?", "todo.list", {}),
    ("Mark milk as done", "todo.done", {"item": "milk"}),
    ("Remove milk from my list", "todo.done", {"item": "milk"}),
    ("Clear my to-do list", "todo.clear", {}),
    ("Take a note that the wifi password is on the router", "note.add",
     {"text": "the wifi password is on the router"}),
    ("Read my notes", "note.read", {}),
    ("Volume up", "volume.up", {"step": 10}),
    ("Turn it down", "volume.down", {"step": 10}),
    ("Turn the volume down by 20", "volume.down", {"step": 20}),
    ("Set the volume to 30 percent", "volume.set", {"level": 30}),
    ("Volume 50", "volume.set", {"level": 50}),
    ("Louder", "volume.up", {"step": 10}),
    ("Max volume", "volume.set", {"level": 100}),
    ("Mute", "volume.mute", {}),
    ("Unmute", "volume.unmute", {}),
    ("What's the volume?", "volume.get", {}),
    ("Set brightness to 70", "brightness.set", {"level": 70}),
    ("Dim the screen", "brightness.down", {"step": 20}),
    ("Next song", "media.next", {}),
    ("Pause", "media.playpause", {}),
    ("Pause the music", "media.playpause", {}),
    ("Previous track", "media.previous", {}),
    ("Play Believer by Imagine Dragons", "music.play", {"query": "believer by imagine dragons"}),
    ("Open Chrome", "app.open", {"name": "chrome"}),
    ("Launch Visual Studio Code", "app.open", {"name": "visual studio code"}),
    ("Open YouTube", "app.open", {"name": "youtube"}),
    ("Close Notepad", "app.close", {"name": "notepad"}),
    ("Close this window", "app.close", {"name": None}),
    ("Take a screenshot", "screenshot", {}),
    ("Lock the computer", "power.lock", {}),
    ("Shut down the computer", "power.shutdown", {}),
    ("Restart my PC", "power.restart", {}),
    ("Cancel the shutdown", "power.abort", {}),
    ("Put the computer to sleep", "power.sleep", {}),
    ("What's my battery?", "system.battery", {}),
    ("How's my computer doing?", "system.status", {}),
    ("What's the weather?", "weather.get", {"place": None, "day": "today"}),
    ("What's the weather in Mumbai tomorrow?", "weather.get", {"place": "mumbai", "day": "tomorrow"}),
    ("Will it rain tomorrow?", "weather.get", {"place": None, "day": "tomorrow"}),
    ("Search for best pizza near me", "search.web", {"query": "best pizza near me"}),
    ("Look up Alan Turing on Wikipedia", "search.wikipedia", {"query": "alan turing"}),
    ("Check my email", "email.check", {}),
    ("Do I have any new emails?", "email.check", {}),
    ("Send an email to mom saying I'll be late", "email.send", {"to": "mom", "body": "i'll be late"}),
    ("Send an email", "email.send", {"to": None, "body": None}),
    ("What's on my calendar today?", "calendar.list", {"range": "today"}),
    ("What's on my schedule this week?", "calendar.list", {"range": "week"}),
    ("Add dentist appointment to my calendar on Monday at 10 am", "calendar.add",
     {"title": "dentist appointment", "when_text": "add dentist appointment to my calendar on monday at 10 am"}),
    ("Turn on the bedroom light", "home.set", {"device": "bedroom light", "state": "on"}),
    ("Turn the fan off", "home.set", {"device": "fan", "state": "off"}),
    ("Tell me a joke", "joke", {}),
    ("Read my clipboard", "clipboard.read", {}),
    ("What am I looking at?", "screen.describe", {}),
    ("Thank you", "thanks", {}),
    ("Stop listening", "assistant.sleep", {}),
    ("Enter space", "ui.console", {}),
    ("Hey Nebula, open the console.", "ui.console", {}),
    ("Show the interface", "ui.console", {}),
    ("Exit space", "ui.compact", {}),
    ("Close the console", "ui.compact", {}),
    ("Go back to compact mode", "ui.compact", {}),
    ("Open control panel", "app.open", {}),
    ("Full screen", "window.maximize", {}),
])
def test_rules(text, name, slots):
    got = I(text)
    assert got is not None, f"no rule matched {text!r}"
    assert got[0] == name, f"{text!r} -> {got}"
    for k, v in slots.items():
        assert got[1].get(k) == v, f"{text!r}: slot {k} = {got[1].get(k)!r}, expected {v!r}"


@pytest.mark.parametrize("text", [
    "Why is the sky blue?", "Who wrote Hamlet?", "Explain photosynthesis", "How do airplanes fly?",
    "What is the capital of France?",
])
def test_questions_fall_through(text):
    t = normalize(text)
    assert parse(t) is None, f"{text!r} wrongly matched {parse(t)}"
    assert looks_like_question(t)
