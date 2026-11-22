"""Timers, alarms and reminders (stored by the Scheduler, so they survive a restart)."""
from __future__ import annotations

from datetime import datetime, timedelta

from proton.nlu.parse import parse_duration, resolve_time, say_duration, say_time
from proton.nlu.rules import Intent
from proton.reply import Reply, ask
from proton.skills.base import skill


def _list(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


# ── Timers ───────────────────────────────────────────────────────────────────

@skill("timer.set")
def timer_set(s, intent):
    seconds, label = intent.slots.get("seconds"), intent.slots.get("label")
    if not seconds:
        def fill(raw, norm):
            sec = parse_duration(norm) or parse_duration(norm + " minutes" if norm.isdigit() else norm)
            if not sec:
                return Reply("Sorry, I didn't catch a length. Try again with something like ten minutes.")
            return timer_set(s, Intent("timer.set", {"seconds": sec, "label": label}))
        return ask("For how long?", fill)
    if seconds > 24 * 3600:
        return Reply("Timers can be up to 24 hours. For later than that, set an alarm or a reminder.")
    s.scheduler.add("timer", s.now().timestamp() + seconds, label or "", duration=seconds)
    what = f"{label} timer" if label else "timer"
    return Reply(f"{say_duration(seconds)} {what}, starting now." if label else f"Timer set for {say_duration(seconds)}.")


@skill("timer.remaining")
def timer_remaining(s, intent):
    timers = s.scheduler.list("timer")
    if not timers:
        return Reply("You don't have any timers running.")
    now = s.now().timestamp()
    parts = [f"{say_duration(max(1, t.due - now))} left on your {t.label + ' ' if t.label else ''}timer" for t in timers]
    return Reply(_list(parts).capitalize() + ".")


@skill("timer.cancel")
def timer_cancel(s, intent):
    timers = s.scheduler.list("timer")
    if not timers:
        return Reply("You don't have any timers running.")
    label = intent.slots.get("label")
    if label:
        match = [t for t in timers if label in t.label or t.label in label and t.label]
        if not match:
            return Reply(f"I couldn't find a {label} timer.")
        s.scheduler.remove([t.id for t in match])
        return Reply(f"{label.capitalize()} timer cancelled.")
    if len(timers) == 1 or intent.slots.get("all"):
        s.scheduler.remove([t.id for t in timers])
        return Reply("Timer cancelled." if len(timers) == 1 else f"All {len(timers)} timers cancelled.")

    def fill(raw, norm):
        if "all" in norm or "both" in norm:
            return timer_cancel(s, Intent("timer.cancel", {"all": True}))
        label = " ".join(w for w in norm.split() if w not in ("the", "a", "my", "one", "timer", "cancel"))
        return timer_cancel(s, Intent("timer.cancel", {"label": label}))
    names = [t.label or say_duration(t.duration) for t in timers]
    return ask(f"You have {len(timers)} timers: {_list(names)}. Which one should I cancel?", fill)


# ── Alarms ───────────────────────────────────────────────────────────────────

@skill("alarm.set")
def alarm_set(s, intent):
    now = s.now()
    when = None
    if intent.slots.get("in_seconds"):
        when = now + timedelta(seconds=intent.slots["in_seconds"])
    elif intent.slots.get("text"):
        when = resolve_time(intent.slots["text"], now)
    if when is None:
        def fill(raw, norm):
            t = resolve_time(norm if norm.startswith(("at ", "for ")) else "at " + norm, now)
            if t is None:
                return Reply("Sorry, I didn't catch a time. Try something like 7 AM.")
            return _add_alarm(s, t, now)
        return ask("For what time?", fill)
    return _add_alarm(s, when, now)


def _add_alarm(s, when: datetime, now: datetime) -> Reply:
    s.scheduler.add("alarm", when.timestamp(), "")
    return Reply(f"Alarm set for {say_time(when, now)}.")


@skill("alarm.list")
def alarm_list(s, intent):
    alarms = s.scheduler.list("alarm")
    if not alarms:
        return Reply("You don't have any alarms set.")
    now = s.now()
    times = [say_time(datetime.fromtimestamp(a.due), now) for a in alarms]
    return Reply(f"You have {len(alarms)} alarm{'s' if len(alarms) > 1 else ''}: {_list(times)}.")


@skill("alarm.cancel")
def alarm_cancel(s, intent):
    alarms = s.scheduler.list("alarm")
    if not alarms:
        return Reply("You don't have any alarms set.")
    now = s.now()
    target = resolve_time(intent.slots.get("text", ""), now)
    if target:
        match = [a for a in alarms if abs(a.due - target.timestamp()) < 60]
        if match:
            s.scheduler.remove([a.id for a in match])
            return Reply(f"Your {say_time(target, now)} alarm is cancelled.")
    if len(alarms) == 1 or intent.slots.get("all"):
        s.scheduler.remove([a.id for a in alarms])
        return Reply("Alarm cancelled." if len(alarms) == 1 else f"All {len(alarms)} alarms cancelled.")

    def fill(raw, norm):
        if "all" in norm or "both" in norm:
            return alarm_cancel(s, Intent("alarm.cancel", {"all": True}))
        return alarm_cancel(s, Intent("alarm.cancel", {"text": "at " + norm if not norm.startswith("at ") else norm}))
    times = [say_time(datetime.fromtimestamp(a.due), now) for a in alarms]
    return ask(f"You have alarms {_list(times)}. Which one should I cancel?", fill)


# ── Reminders ────────────────────────────────────────────────────────────────

@skill("reminder.set")
def reminder_set(s, intent):
    text, seconds, when_text = intent.slots.get("text"), intent.slots.get("in_seconds"), intent.slots.get("when_text", "")
    now = s.now()
    if not text:
        def fill_text(raw, norm):
            t = norm.removeprefix("to ").strip()
            return reminder_set(s, Intent("reminder.set", {"text": t, "in_seconds": seconds, "when_text": when_text}))
        return ask("What should I remind you about?", fill_text)
    when = now + timedelta(seconds=seconds) if seconds else resolve_time(when_text, now)
    if when is None:
        def fill_when(raw, norm):
            sec = parse_duration(norm)
            if sec:
                return reminder_set(s, Intent("reminder.set", {"text": text, "in_seconds": sec}))
            t = resolve_time(norm if norm.startswith(("at ", "on ", "tomorrow", "today")) else "at " + norm, now)
            if t is None:
                return Reply("Sorry, I didn't catch when. Try something like in 20 minutes, or at 5 PM.")
            return reminder_set(s, Intent("reminder.set", {"text": text, "when_text": "at " + norm}))
        return ask("When should I remind you?", fill_when)
    s.scheduler.add("reminder", when.timestamp(), text)
    what = text if text.startswith("that ") else "to " + text.removeprefix("to ")
    when_said = ("in " + say_duration(seconds)) if seconds else say_time(when, now)
    return Reply(f"Okay, I'll remind you {what} {when_said}.")


@skill("reminder.list")
def reminder_list(s, intent):
    items = s.scheduler.list("reminder")
    if not items:
        return Reply("You don't have any reminders.")
    now = s.now()
    parts = [f"{r.label.removeprefix('that ')}, {say_time(datetime.fromtimestamp(r.due), now)}" for r in items[:5]]
    more = f" And {len(items) - 5} more." if len(items) > 5 else ""
    return Reply(f"You have {len(items)} reminder{'s' if len(items) > 1 else ''}: " + "; ".join(parts) + "." + more)


@skill("reminder.cancel")
def reminder_cancel(s, intent):
    items = s.scheduler.list("reminder")
    if not items:
        return Reply("You don't have any reminders.")
    if len(items) == 1 or intent.slots.get("all"):
        s.scheduler.remove([r.id for r in items])
        return Reply("Reminder cancelled." if len(items) == 1 else f"All {len(items)} reminders cancelled.")

    def fill(raw, norm):
        if "all" in norm:
            return reminder_cancel(s, Intent("reminder.cancel", {"all": True}))
        words = set(norm.split()) - {"the", "a", "to", "reminder", "one", "about"}
        best = max(items, key=lambda r: len(words & set(r.label.split())))
        if not words & set(best.label.split()):
            return Reply("I couldn't tell which reminder you meant, so I left them all.")
        s.scheduler.remove([best.id])
        return Reply(f"Cancelled the reminder to {best.label}.")
    return ask("Which reminder? " + "; ".join(r.label for r in items[:5]) + ".", fill)
