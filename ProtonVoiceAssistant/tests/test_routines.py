"""Phase 3: routines (scheduled, proactive tasks). Phase 2: memory, whole-document summaries, attachments."""
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from proton.agent.loop import Agent
from proton.agent.tools import TOOLS, _read_file, _summarize_file, check_attachment
from proton.nlu.parse import normalize
from proton.nlu.rules import parse
from proton.routines import Routine, RoutineRunner, next_run, parse_routine
from proton.scheduler import Item
from proton.skills.routines import routines_of
from tests.conftest import NOW
from tests.test_agent import ScriptedLLM, call, final


# ── understanding schedules ──────────────────────────────────────────────────

@pytest.mark.parametrize("spoken,days,hour,minute,goal", [
    ("Every weekday at 9 am check my email and tell me anything urgent", [0, 1, 2, 3, 4], 9, 0,
     "check my email and tell me anything urgent"),
    ("Every morning give me my briefing", list(range(7)), 8, 0, "give me my briefing"),
    ("Every day at 7:30 pm remind me to drink water", list(range(7)), 19, 30, "remind me to drink water"),
    ("Every evening at 9 tell me the news", list(range(7)), 21, 0, "tell me the news"),
    ("Every Monday and Friday at 6 pm check the weather", [0, 4], 18, 0, "check the weather"),
    ("Remind me to take my vitamins every day at 8 am", list(range(7)), 8, 0, "remind me to take my vitamins"),
    ("On Sundays at 10 am read me the news", [6], 10, 0, "read me the news"),
])
def test_parse_routine(spoken, days, hour, minute, goal):
    assert parse_routine(normalize(spoken)) == (days, hour, minute, goal)


def test_next_run():
    r = Routine(id="a", goal="x", days=[0, 1, 2, 3, 4], hour=9, minute=0)
    assert next_run(r, datetime(2026, 11, 19, 8, 0)) == datetime(2026, 11, 19, 9, 0)     # Thursday, later today
    assert next_run(r, datetime(2026, 11, 19, 9, 0)) == datetime(2026, 11, 20, 9, 0)     # Friday
    assert next_run(r, datetime(2026, 11, 20, 10, 0)) == datetime(2026, 11, 23, 9, 0)    # skips the weekend


@pytest.mark.parametrize("text,name", [
    ("Every weekday at 9 am check my email and tell me anything urgent", "routine.add"),
    ("Every day at 7 remind me to drink water", "routine.add"),
    ("What routines do I have?", "routine.list"),
    ("Delete the email routine", "routine.delete"),
    ("Remember that Priya is my manager", "memory.add"),
    ("What do you remember about me?", "memory.list"),
    ("Forget that Priya is my manager", "memory.forget"),
    ("Forget everything", "memory.forget"),
    ("Forget it", "cancel"),
    ("Remind me to call mom in 20 minutes", "reminder.set"),            # still a one-off reminder
])
def test_rules(text, name):
    i = parse(normalize(text))
    assert i and i.name == name, f"{text!r} -> {i}"


# ── routines by voice ────────────────────────────────────────────────────────

def test_create_list_delete(env):
    out = env.say("Every weekday at 9 am check my email and tell me anything urgent")
    assert out == ("Okay. Every weekday at 9 AM, I'll check your email and tell you anything urgent. "
                   "The first time is Friday.")
    [item] = env.sched.list("routine")
    assert datetime.fromtimestamp(item.due) == datetime(2026, 11, 20, 9, 0)
    env.say("Every day at 7:30 pm remind me to drink water")
    assert env.say("What routines do I have?").startswith("You have 2 routines: every weekday at 9 AM")
    assert env.say("Delete the email routine") == "Deleted the routine to check your email and tell you anything urgent."
    assert len(routines_of(env.skills).all()) == 1 and len(env.sched.list("routine")) == 1
    env.say("Every Sunday at 10 am tell me the news")
    assert env.say("Delete all my routines") == "Delete all 2 routines?"
    assert env.say("yes") == "All 2 routines deleted." and env.sched.list("routine") == []


def test_readback_uses_your_side(env):
    assert env.say("Every weekday at 9 am check the weather and tell me if I need an umbrella") == (
        "Okay. Every weekday at 9 AM, I'll check the weather and tell you if you need an umbrella. "
        "The first time is Friday.")


def test_routine_beats_the_agent(env):
    class Always:
        def ready(self): return True
        def start(self, goal): raise AssertionError("the agent must not run a routine request now")
    env.dialog.agent = Always()
    assert env.say("Every weekday at 9 am check my email and then tell me anything urgent").startswith("Okay.")


# ── running routines ─────────────────────────────────────────────────────────

def make_runner(env, replies=None):
    announced = []
    llm = ScriptedLLM(replies or [])
    safe = [t for t in TOOLS if t.risk != "danger"]
    factory = lambda: Agent(env.skills, llm, "qwen2.5:3b", ask=lambda p: None, tools=safe)  # noqa: E731
    return RoutineRunner(routines_of(env.skills), env.skills, factory, announced.append), announced, llm


def test_run_reminder_routine_and_reschedule(env):
    env.say("Every day at 7:30 pm remind me to drink water")
    runner, announced, _ = make_runner(env)
    [item] = env.sched.list("routine")
    env.clock.dt = datetime.fromtimestamp(item.due)            # it's 7:30 PM: the routine is due now
    runner.run(item.label)
    assert announced == ["Your 7:30 PM routine. Reminder: drink water."]
    [nxt] = env.sched.list("routine")                       # still exactly one, for the next day
    assert datetime.fromtimestamp(nxt.due) == datetime(2026, 11, 20, 19, 30)
    assert routines_of(env.skills).all()[0].last_result == "Reminder: drink water."


def test_run_skill_routine(env):
    env.say("Every morning give me the weather")
    runner, announced, llm = make_runner(env)
    runner.run(env.sched.list("routine")[0].label)
    assert announced[0].startswith("Your 8 AM routine. It's 25 degrees in Bengaluru")
    assert llm.seen == []                                   # read-only skills run without the model


def test_run_agent_routine_has_no_dangerous_tools(env):
    env.say("Every weekday at 9 am check my email and tell me anything urgent")
    runner, announced, llm = make_runner(env, [call("check_email"), final("Nothing urgent in your inbox.")])
    runner.run(env.sched.list("routine")[0].label)
    assert announced == ["Your 9 AM routine. Nothing urgent in your inbox."]   # progress lines are not announced
    agent = runner.agent_factory()
    assert "send_email" not in agent.tools and "check_email" in agent.tools


def test_deleted_routine_does_nothing(env):
    runner, announced, _ = make_runner(env)
    assert runner.run("gone") is None and announced == []


def test_missed_routine_runs_if_recent(env):
    env.say("Every day at 7:30 pm remind me to drink water")
    runner, announced, _ = make_runner(env)
    rid = env.sched.list("routine")[0].label
    import time as _t
    runner.run = lambda r: announced.append(("ran", r))
    runner.on_due = lambda item: runner.run(item.label)
    runner.on_missed(Item(id="x", kind="routine", due=_t.time() - 600, label=rid))
    assert announced == [("ran", rid)]
    runner.on_missed(Item(id="y", kind="routine", due=_t.time() - 5 * 3600, label=rid))   # too old: just reschedule
    assert announced == [("ran", rid)] and len(env.sched.list("routine")) == 1


def test_sync_repairs_schedule(env):
    env.say("Every day at 7:30 pm remind me to drink water")
    env.sched.remove([i.id for i in env.sched.list("routine")])     # lost (e.g. ran but crashed before rescheduling)
    env.sched.add("routine", NOW.timestamp() + 60, "deleted-one")    # orphan
    routines_of(env.skills).sync()
    assert [i.label for i in env.sched.list("routine")] == [routines_of(env.skills).all()[0].id]


# ── memory ───────────────────────────────────────────────────────────────────

def test_memory(env):
    assert env.say("What do you remember about me?").startswith("I don't have anything saved")
    assert env.say("Remember that my manager is Priya") == "I'll remember that."
    assert env.say("Remember that my manager is Priya") == "I already knew that."
    env.say("Remember that I prefer tea over coffee")
    assert env.say("What do you remember about me?") == \
        "Here's what I remember: you prefer tea over coffee; your manager is priya."   # newest first
    env.say("Why is the sky blue?")
    assert "my manager is priya" in env.llm.facts                    # chat knows the facts too
    assert env.say("Forget that I prefer tea") == "Forgotten: you prefer tea over coffee."
    assert env.say("Forget everything") == "Forget all 1 things I remember about you?"
    assert env.say("yes").startswith("Done.")


# ── long documents and attachments ───────────────────────────────────────────

@pytest.fixture
def home(env, tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    return tmp_path


def test_read_file_in_parts(env, home):
    doc = home / "long.txt"
    doc.write_text("A" * 4000 + "B" * 3000, encoding="utf-8")
    first = _read_file(env.skills, {"path": str(doc)})
    assert first.startswith("A" * 4000) and "start=4000" in first
    second = _read_file(env.skills, {"path": str(doc), "start": 4000})
    assert second == "B" * 3000


def test_summarize_reads_every_part(env, home):
    doc = home / "big.txt"
    doc.write_text(" ".join(f"Section {i} says fact {i}." for i in range(1, 1200)), encoding="utf-8")
    calls = []

    class SummaryLLM:
        def generate(self, system, prompt, **k):
            calls.append((system, prompt))
            return "notes" if "one part" in system else "Overall summary."
    env.skills.llm = SummaryLLM()
    out = _summarize_file(env.skills, {"path": str(doc)})
    parts = [c for c in calls if "one part" in c[0]]
    assert out == "Summary of the whole document:\nOverall summary."
    assert len(parts) == -(-len(doc.read_text()) // 3500)              # every part was read
    assert "Section 1199" in parts[-1][1]                             # including the end


def test_attachments(env, home):
    pdf = home / "report.pdf"
    pdf.write_bytes(b"%PDF-1.4 tiny")
    assert check_attachment(env.skills, str(pdf)) == (pdf.resolve(), None)
    assert check_attachment(env.skills, r"C:\Windows\win.ini")[1] == "I can only use files inside your user folder."
    big = home / "big.bin"
    big.write_bytes(b"0" * (21 * 1024 * 1024))
    assert "larger than 20 MB" in check_attachment(env.skills, str(big))[1]


def test_mail_builds_attachment(env, home, monkeypatch):
    import smtplib
    from proton.skills.email import Mail
    sent = []

    class FakeSMTP:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def starttls(self): pass
        def login(self, *a): pass
        def send_message(self, msg): sent.append(msg)
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr("proton.skills.email.get_password", lambda a: "pw")
    env.settings.email_address = "me@example.com"
    pdf = home / "report.pdf"
    pdf.write_bytes(b"%PDF-1.4 tiny")
    Mail(env.settings).send("priya@example.com", "Report", "Attached.", attachments=[pdf])
    [msg] = sent
    [att] = list(msg.iter_attachments())
    assert att.get_filename() == "report.pdf" and att.get_content_type() == "application/pdf"
