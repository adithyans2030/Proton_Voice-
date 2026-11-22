from datetime import datetime, timedelta

from tests.conftest import NOW


def test_time_and_date(env):
    assert env.say("What time is it?") == "It's 2:00 PM."
    assert env.say("What's the date today?") == "Today is Thursday, November 19, 2026."


def test_timer_flow(env):
    assert env.say("Set a timer for 10 minutes") == "Timer set for 10 minutes."
    [t] = env.sched.list("timer")
    assert t.due == NOW.timestamp() + 600
    env.clock.dt = NOW + timedelta(minutes=4)
    assert env.say("How much time is left on my timer?") == "6 minutes left on your timer."
    assert env.say("Cancel the timer") == "Timer cancelled."
    assert env.sched.list("timer") == []


def test_timer_asks_for_length(env):
    assert env.say("Set a timer") == "For how long?"
    assert env.dialog.pending is not None
    assert env.say("five minutes") == "Timer set for 5 minutes."
    assert env.dialog.pending is None


def test_two_timers_ask_which(env):
    env.say("Set a pasta timer for 12 minutes")
    env.say("Set a tea timer for 3 minutes")
    assert env.say("Cancel the timer").startswith("You have 2 timers: tea and pasta.")  # soonest first
    assert env.say("the tea one") == "Tea timer cancelled."
    assert [t.label for t in env.sched.list("timer")] == ["pasta"]


def test_timer_fires(env):
    env.say("Set a timer for 90 seconds")
    env.clock.dt = NOW + timedelta(seconds=91)
    env.sched.tick()
    assert [i.kind for i in env.fired] == ["timer"]
    assert env.sched.list() == []


def test_alarm_and_reminder(env):
    assert env.say("Wake me up at 7 am") == "Alarm set for tomorrow at 7 AM."
    assert env.say("Remind me to call mom in 20 minutes") == "Okay, I'll remind you to call mom in 20 minutes."
    assert env.say("Remind me at 5 pm to submit the assignment") == \
        "Okay, I'll remind you to submit the assignment 5 PM."
    assert env.say("What are my reminders?").startswith("You have 2 reminders: call mom, 2:20 PM; submit the assignment, 5 PM")
    assert env.say("What alarms do I have?") == "You have 1 alarm: tomorrow at 7 AM."


def test_reminder_slot_filling(env):
    assert env.say("Remind me to drink water") == "When should I remind you?"
    assert env.say("in 30 minutes") == "Okay, I'll remind you to drink water in 30 minutes."


def test_missed_items_reported_at_start(env, tmp_path):
    env.say("Remind me to stretch in 5 minutes")
    missed = []
    env.sched._on_missed = missed.extend
    env.clock.dt = NOW + timedelta(hours=2)
    env.sched.check_missed()
    assert [m.label for m in missed] == ["stretch"]


def test_todo(env):
    assert env.say("Add milk to my shopping list") == "I've added milk to your list."
    assert env.say("Add milk to my list") == "Milk is already on your list."
    env.say("Add finish the report to my to-do list")
    assert env.say("What's on my to-do list?") == "You have 2 things on your list: milk and finish the report."
    assert env.say("Mark the report as done") == "Done. I've taken finish the report off your list."
    assert env.say("Clear my to-do list") == "Clear all 1 items from your to-do list?"
    assert env.say("yes") == "Your to-do list is cleared."
    assert env.say("What's on my to-do list?") == "Your to-do list is empty."


def test_notes(env):
    assert env.say("Take a note") == "What's the note?"
    assert env.say("The spare key is under the plant.") == "Got it, I've saved that note."
    assert env.say("Read my notes") == "Your latest note: The spare key is under the plant."


def test_volume_and_media(env):
    assert env.say("Volume up") == "Volume 60."
    assert env.say("Set the volume to 30 percent") == "Volume 30."
    assert env.say("Turn it down by 20") == "Volume 10."
    env.say("Mute")
    assert env.pc.muted
    env.say("Next song")
    env.say("Pause")
    assert env.pc.keys == ["next", "playpause"]


def test_apps(env):
    assert env.say("Open Chrome") == "Opening Chrome."
    assert env.say("Open Photoshop") == "I couldn't find an app or website called photoshop."
    assert env.say("Close Notepad") == "Closed."


def test_shutdown_requires_yes(env):
    assert env.say("Shut down the computer").startswith("Are you sure you want to shut down")
    assert env.say("no") == "Okay, I won't."
    assert env.pc.shutdowns == []
    env.say("Restart my PC")
    assert env.say("maybe") == "Sorry, was that a yes or a no?"
    assert env.say("yes").startswith("The computer will restart in 30 seconds")
    assert env.pc.shutdowns == [(True, 30)]
    assert env.say("Cancel the shutdown") == "Shutdown cancelled."


def test_cancel_while_pending(env):
    env.say("Shut down the computer")
    assert env.say("never mind") == "Okay."
    assert env.dialog.pending is None and env.pc.shutdowns == []


def test_weather(env):
    assert env.say("What's the weather?") == \
        "It's 25 degrees in Bengaluru with partly cloudy skies. Today's high is 28, low 19. Rain is unlikely."
    assert env.say("Will it rain tomorrow?") == ("Tomorrow in Bengaluru: light rain, a high of 27 and a low of 18 degrees. "
                                                 "There's a 70 percent chance of rain, so take an umbrella.")


def test_music(env):
    assert env.say("Play Believer by Imagine Dragons") == "Playing believer by imagine dragons on YouTube."
    assert env.pc.urls == ["https://www.youtube.com/watch?v=abcdefghijk"]


def test_calendar(env):
    assert env.say("Add dentist appointment to my calendar on Monday at 10 am") == \
        "Added dentist appointment to your calendar, on Monday at 10 AM."
    assert env.say("What's on my calendar this week?") == \
        "You have 1 event this week: dentist appointment on Monday at 10 AM."
    assert [r.label for r in env.sched.list("reminder")] == ["dentist appointment starts in 10 minutes"]


def test_smart_home_unconfigured(env):
    assert env.say("Turn on the bedroom light").startswith("I don't have any smart devices set up yet")


def test_smart_home_configured(env):
    env.settings.devices = {"bedroom light": {"on": "http://plug/on", "off": "http://plug/off"}}
    assert env.say("Turn on the bedroom light") == "Turned on the bedroom light."
    assert env.net.calls == ["http://plug/on"]


def test_email_unconfigured(env):
    assert env.say("Check my email").startswith("Email isn't set up yet")


def test_question_goes_to_chat(env):
    assert env.say("Why is the sky blue?") == "Because of Rayleigh scattering Blue light scatters more."
    assert env.llm.chats[0][-1] == {"role": "user", "content": "Why is the sky blue?"}


def test_chat_follow_up_keeps_context(env):
    env.say("Who wrote Hamlet?")
    env.say("And when was it written?")
    history = env.llm.chats[1]
    assert [m["role"] for m in history] == ["user", "assistant", "user"]


def test_llm_rewrite_runs_skill(env):
    env.llm.rewrites["Get me some peace and quiet, like turn it to ten"] = ("command", "set the volume to 10 percent")
    assert env.say("Get me some peace and quiet, like turn it to ten") == "Volume 10."


def test_risky_rewrite_is_confirmed(env):
    env.llm.rewrites["Kill the power to this thing"] = ("command", "shut down the computer")
    assert env.say("Kill the power to this thing").startswith("Just to check, you want me to shut down the computer?")
    assert env.say("yes").startswith("Are you sure")   # the skill's own confirmation still applies
    assert env.say("yes").startswith("The computer will shut down")


def test_repeat(env):
    env.say("What time is it?")
    assert env.say("Say that again") == "It's 2:00 PM."


def test_llm_down(env):
    class Down:
        def rewrite(self, t): raise ConnectionError
        def chat_stream(self, *a, **k):
            raise ConnectionError
            yield
    env.dialog.llm = Down()
    assert "language model isn't running" in env.say("Make my computer go faster somehow")
    assert "isn't responding" in env.say("Why is the sky blue?")
