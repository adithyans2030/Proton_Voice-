"""Nebula's manner: a composed, courteous, quietly witty butler (inspired by the AI assistants of sci-fi films).

The language model gets this personality through its prompts (chat, agent). The fixed replies of the skills
("Timer set for 10 minutes.") get it here, after the skill has answered, so the skills stay plain and testable:

    "Timer set for 10 minutes."                  -> "Very good, sir. Timer set for 10 minutes."
    "It's 2:00 PM."                              -> "It's 2:00 PM, sir."
    "Are you sure you want to shut down ...?"    -> "Are you certain you wish to shut down ..., sir?"
    "Sorry, something went wrong ..."            -> "My apologies, sir. Something went wrong ..."

It is varied on purpose (not every reply gets "sir" or a flourish) so it never sounds like a template.
persona = "plain" in config.toml turns all of this off.
"""
from __future__ import annotations

import random
import re
from datetime import datetime

# Skills that *did* something: an acknowledgement in front fits ("Very good, sir.").
ACTIONS = {"timer.set", "timer.cancel", "alarm.set", "alarm.cancel", "reminder.set", "reminder.cancel", "todo.add",
           "todo.done", "note.add", "volume.set", "volume.up", "volume.down", "volume.unmute", "brightness.set",
           "brightness.up", "brightness.down", "app.open", "app.close", "screenshot", "power.lock", "power.abort",
           "theme.set", "radio.set", "calendar.add", "routine.add", "routine.delete", "memory.add", "memory.forget",
           "music.play", "search.youtube", "search.google", "web.open", "clipboard.copy", "alarm.snooze",
           "write.notepad", "code.write", "home.set", "screen.copy"}
# Skills that *tell* something: a "sir" at the end of the first sentence fits ("It's 2 PM, sir.").
INFO = {"time.now", "date.today", "weather.get", "system.battery", "system.status", "system.uptime", "net.ip",
        "net.status", "calc.math", "calc.convert", "calc.currency", "timer.remaining", "alarm.list", "reminder.list",
        "todo.list", "calendar.list", "email.check", "volume.get", "routine.list", "memory.list", "news.get"}

ACKS = ["Very good{a}.", "Right away{a}.", "Of course{a}.", "Certainly{a}.", "Done{a}.", "As you wish{a}."]
THANKS = ["Always a pleasure{a}.", "Happy to be of service{a}.", "You're most welcome{a}.", "Any time{a}."]
GREETS = {"morning": "Good morning{a}. How may I help?", "afternoon": "Good afternoon{a}. What can I do for you?",
          "evening": "Good evening{a}. How may I be of assistance?"}


def _a(address: str) -> str:
    return f", {address}" if address else ""


def part_of_day(now: datetime) -> str:
    return "morning" if now.hour < 12 else "afternoon" if now.hour < 17 else "evening"


def startup_greeting(now: datetime, address: str) -> str:
    return f"Good {part_of_day(now)}{_a(address)}. Nebula is online and at your service."


def _add_address_to_first_sentence(text: str, address: str) -> str:
    """"It's 2:00 PM." -> "It's 2:00 PM, sir."  (only on a short, plain first sentence)."""
    m = re.match(r"^([^.!?]{3,90}?)([.!])(\s|$)", text)
    if not m or address.lower() in m.group(1).lower() or m.group(1).rstrip().endswith((",", ":")):
        return text
    return f"{m.group(1)}, {address}{m.group(2)}{text[m.end(2):]}"


def style(text: str, intent: str | None, address: str, rng: random.Random | None = None) -> str:
    """Give a skill's plain reply Nebula's manner. Empty replies (media keys, mute) stay silent."""
    if not text:
        return text
    rng = rng or random
    a = _a(address)

    if intent == "thanks":
        return rng.choice(THANKS).format(a=a)
    if intent == "greet":
        for part, line in GREETS.items():
            if text.lower().startswith(f"good {part}"):
                return line.format(a=a)
        return text
    # confirmations and apologies read more formally
    m = re.match(r"^Are you sure you want to (.+?)\?(.*)$", text, re.S)
    if m:
        return f"Are you certain you wish to {m.group(1)}{a}?{m.group(2)}"
    if re.match(r"^(?:Sorry|I'm sorry),?\s", text):
        rest = re.sub(r"^(?:Sorry|I'm sorry),?\s+", "", text)
        return f"My apologies{a}. {rest[:1].upper()}{rest[1:]}"
    if text.startswith("Okay, I'll "):
        return f"Very good{a}. I'll {text[len("Okay, I'll "):]}"
    if text in ("Okay.", "Okay"):
        return rng.choice(["Very well{a}.", "As you wish{a}.", "Understood{a}."]).format(a=a)
    if text.startswith("Okay, "):            # "Okay, I won't." -> "Very well, sir. I won't."
        rest = text[len("Okay, "):]
        return f"Very well{a}. {rest[:1].upper()}{rest[1:]}"

    if intent in ACTIONS and rng.random() < 0.5 and not re.match(r"^(?:Done|Okay|Very good|I couldn't|I can't|There's no|"
                                                                     r"You don't|I don't|I didn't)\b", text):
        return f"{rng.choice(ACKS).format(a=a)} {text}"
    if intent in INFO and address and rng.random() < 0.4:
        return _add_address_to_first_sentence(text, address)
    return text


def chat_persona(address: str, user_name: str) -> str:
    """Personality for the language model (chat and agent answers)."""
    who = f"Address the user as '{address}' now and then (not in every sentence). " if address else \
        (f"You may call the user {user_name} now and then. " if user_name else "")
    return ("Your manner: a composed, highly capable AI assistant in the style of a refined British butler. "
            "Calm, precise and courteous, with a dry, understated wit used sparingly; never fawning, never sarcastic "
            "at the user's expense, and entirely serious when the matter is serious. " + who +
            "You are Nebula; you are not any fictional character.")
