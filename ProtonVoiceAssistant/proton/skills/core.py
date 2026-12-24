"""Time, date, help, small talk, and assistant control."""
from __future__ import annotations

import random

from proton.reply import Reply
from proton.skills.base import skill

JOKES = [
    "I told my computer I needed a break. It said: no problem, I'll go to sleep.",
    "Why do programmers prefer dark mode? Because light attracts bugs.",
    "There are 10 kinds of people in the world: those who understand binary, and those who don't.",
    "I would tell you a UDP joke, but you might not get it.",
    "Why did the developer go broke? He used up all his cache.",
    "A SQL query walks into a bar, walks up to two tables and asks: may I join you?",
    "Why was the computer cold? It left its Windows open.",
    "I'm reading a book about anti-gravity. It's impossible to put down.",
    "Why don't scientists trust atoms? Because they make up everything.",
    "What do you call a fake noodle? An impasta.",
    "Parallel lines have so much in common. It's a shame they'll never meet.",
    "Why did the scarecrow win an award? He was outstanding in his field.",
]

HELP = ("I can set timers, alarms and reminders, keep your to-do list and notes, control volume, brightness "
        "and music, open and close apps, take screenshots, read your screen, look through the camera, browse the web, lock the PC, tell you the weather, search the web, "
        "check your email and calendar, switch smart devices, and answer questions. Just say {wake} first.")


def _clock(dt) -> str:
    return dt.strftime("%I:%M %p").lstrip("0")


@skill("time.now")
def time_now(s, intent):
    return Reply(f"It's {_clock(s.now())}.")


@skill("date.today")
def date_today(s, intent):
    n = s.now()
    return Reply(f"Today is {n.strftime('%A, %B')} {n.day}, {n.year}.")


@skill("help")
def help_(s, intent):
    return Reply(HELP.format(wake=s.settings.wake_words))


@skill("joke")
def joke(s, intent):
    return Reply(random.choice(JOKES))


@skill("thanks")
def thanks(s, intent):
    return Reply(random.choice(["You're welcome.", "Any time.", "Happy to help.", "My pleasure."]))


@skill("greet")
def greet(s, intent):
    h = s.now().hour
    part = "morning" if h < 12 else "afternoon" if h < 17 else "evening"
    name = f", {s.settings.user_name}" if s.settings.user_name else ""
    return Reply(f"Good {part}{name}. What can I do for you?")


@skill("stop")
def stop(s, intent):
    return Reply("", action="stop")


@skill("cancel", "no")
def cancel(s, intent):
    return Reply("Okay.")


@skill("yes")
def yes(s, intent):
    return Reply("Sorry, I wasn't waiting for an answer. What would you like?")


@skill("assistant.sleep")
def sleep(s, intent):
    return Reply("Microphone off. Right-click me and choose Resume when you need me.", action="sleep")


@skill("ui.hologram")
def hologram(s, intent):
    return Reply("Opening the hologram.", action="hologram")


@skill("ui.hologram_off")
def hologram_off(s, intent):
    return Reply("Hologram closed.", action="hologram_off")


@skill("ui.console")
def ui_console(s, intent):
    return Reply("Console view.", action="console")


@skill("ui.compact")
def ui_compact(s, intent):
    return Reply("Compact view.", action="compact")


@skill("alarm.snooze")
def snooze(s, intent):
    import time as _time
    last = s.state.get("last_rang")
    if not last or _time.time() - last[1] > 15 * 60:
        return Reply("There's nothing to snooze.")
    item, _ = last
    minutes = max(1, min(60, intent.slots.get("minutes", 9)))
    s.scheduler.add(item.kind if item.kind != "reminder" else "alarm", s.now().timestamp() + minutes * 60, item.label)
    s.state.pop("last_rang", None)
    return Reply(f"Snoozed for {minutes} minutes.")


@skill("briefing")
def briefing(s, intent):
    """A morning rundown: time, weather, calendar, reminders, to-dos and unread email, in one go."""
    from datetime import datetime, timedelta
    from proton.nlu.rules import Intent
    from proton.skills.base import REGISTRY
    n = s.now()
    part = "morning" if n.hour < 12 else "afternoon" if n.hour < 17 else "evening"
    name = f", {s.settings.user_name}" if s.settings.user_name else ""
    lines = [f"Good {part}{name}. It's {_clock(n)} on {n.strftime('%A')}."]

    def piece(intent_name, slots=None):
        try:
            return REGISTRY[intent_name](s, Intent(intent_name, slots or {})).text
        except Exception:
            return ""
    weather = piece("weather.get", {"day": "today"})
    if weather and "can't reach" not in weather:
        lines.append(weather.split(" Today's")[0].rstrip(".") + ".")
    cal = piece("calendar.list", {"range": "today"})
    lines.append(cal if not cal.startswith("Nothing") else "Your calendar is clear today.")
    end_of_day = datetime.combine(n.date() + timedelta(days=1), datetime.min.time()).timestamp()
    reminders = [r for r in s.scheduler.list("reminder") if r.due < end_of_day and "starts in" not in r.label]
    if reminders:
        lines.append(f"You have {len(reminders)} reminder{'s' if len(reminders) > 1 else ''} today.")
    todos = s.store("todo", {"items": []}).load()["items"]
    if todos:
        lines.append(f"{len(todos)} thing{'s' if len(todos) > 1 else ''} on your to-do list.")
    if s.mail and s.mail.configured():
        mail = piece("email.check")
        if mail.startswith("You have"):
            lines.append(mail.split(". The latest")[0] + ".")
    return Reply(" ".join(lines))
