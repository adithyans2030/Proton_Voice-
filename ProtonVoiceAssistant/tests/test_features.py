"""v2.1: bug fixes found in review, and the new skills (maths, writing, code, Windows controls, news, email...)."""
from datetime import timedelta
from email.message import EmailMessage
from pathlib import Path

import pytest

from proton.nlu.maths import convert, evaluate, to_expression
from proton.nlu.parse import normalize
from proton.nlu.rules import parse
from proton.scheduler import Item
from proton.skills.email import plain_body
from proton.skills.writing import extract_code
from tests.conftest import NOW


def I(text):  # noqa: E743
    i = parse(normalize(text))
    return (i.name, i.slots) if i else None


# ── bugs from the review ─────────────────────────────────────────────────────

@pytest.mark.parametrize("text,name,slots", [
    ("Show me the weather", "weather.get", {}),
    ("Open the weather app", "weather.get", {}),
    ("Set a timer for 5", "timer.set", {"seconds": 300}),
    ("Stop the music", "media.stop", {}),
    ("Open the downloads folder", "app.open", {"name": "downloads folder"}),
    ("Turn on dark mode", "theme.set", {"mode": "dark"}),
    ("Close all windows", "window.desktop", {}),
    ("Snooze", "alarm.snooze", {"minutes": 9}),
    ("Snooze for 5 minutes", "alarm.snooze", {"minutes": 5}),
    ("Read my latest email", "email.read", {}),
    ("Open notepad and write a leave letter", "write.notepad", {"literal": False}),
    ("Open file explorer", "app.open", {"name": "file explorer"}),
])
def test_review_fixes(text, name, slots):
    got = I(text)
    assert got and got[0] == name, f"{text!r} -> {got}"
    for k, v in slots.items():
        assert got[1].get(k) == v, f"{text!r}: {k}={got[1].get(k)!r}"


def test_unanswered_question_expires(env):
    assert env.say("Shut down the computer").startswith("Are you sure")
    env.dialog.clear_pending()                      # follow-up listening timed out
    assert env.say("What time is it?") == "It's 2:00 PM."
    env.say("Restart my PC")
    env.dialog.pending_at -= 31                     # or simply too long ago
    assert env.say("What time is it?") == "It's 2:00 PM."
    assert env.pc.shutdowns == []


# ── new phrasings ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text,name", [
    ("What's 25 times 4?", "calc.math"), ("What is 15% of 2400?", "calc.math"), ("5 + 3", "calc.math"),
    ("Square root of 144", "calc.math"), ("Calculate 2 to the power of 10", "calc.math"),
    ("Convert 5 kilometers to miles", "calc.convert"), ("How many grams in a kilogram", "calc.convert"),
    ("100 dollars to rupees", "calc.currency"), ("What is 100 fahrenheit in celsius?", "calc.convert"),
    ("Flip a coin", "random.coin"), ("Roll a dice", "random.dice"), ("Pick a random number between 1 and 10", "random.number"),
    ("Write a Python script that renames files", "code.write"), ("Create a website for my bakery", "code.write"),
    ("Run it", "code.run"), ("Write a poem about the rain", "write.notepad"),
    ("Write a story about a video game", "write.notepad"), ("Write hello world in notepad", "write.notepad"),
    ("Type hello world", "type.text"), ("Copy that", "clipboard.copy"),
    ("Log off", "power.logoff"), ("Turn off the wifi", "radio.set"), ("Turn on Bluetooth", "radio.set"),
    ("Empty the recycle bin", "recycle.empty"), ("Minimize all windows", "window.desktop"),
    ("Minimize this window", "window.minimize"), ("Maximize", "window.maximize"), ("Switch to Chrome", "window.focus"),
    ("Find my file called resume", "files.find"), ("Where is my presentation about marketing", "files.find"),
    ("What's my IP address?", "net.ip"), ("Am I connected?", "net.status"),
    ("How long has my computer been on?", "system.uptime"), ("What's using my memory?", "system.top"),
    ("What's the news?", "news.get"), ("Latest news about cricket", "news.get"),
    ("Search YouTube for lofi music", "search.youtube"), ("Google best laptops", "search.google"),
    ("Open the BBC website", "web.open"), ("Good morning", "briefing"), ("Brief me", "briefing"),
])
def test_new_phrasings(text, name):
    got = I(text)
    assert got and got[0] == name, f"{text!r} -> {got}"


@pytest.mark.parametrize("text", ["What is the capital of France?", "What's the weather?", "What time is it?",
                                  "5 minute timer", "What is love?"])
def test_not_maths(text):
    assert I(text) is None or I(text)[0] != "calc.math"


# ── maths ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("spoken,value", [
    ("25 times 4", 100), ("15 percent of 2400", 360), ("square root of 144", 12), ("2 to the power of 10", 1024),
    ("10 divided by 4", 2.5), ("7 squared", 49), ("100 minus 1 point 5", 98.5), ("factorial of 5", 120),
    ("12 into 3", 36), ("negative 5 plus 2", -3),
])
def test_maths(spoken, value):
    assert evaluate(to_expression(normalize(spoken))) == pytest.approx(value)


def test_maths_is_safe():
    for evil in ["__import__('os').system('calc')", "open('x')", "2 ** 99999999"]:
        expr = to_expression(evil)
        if expr is not None:
            with pytest.raises(ValueError):
                evaluate(expr)


def test_conversions():
    assert convert(5, "kilometers", "miles") == pytest.approx(3.10686, rel=1e-4)
    assert convert(100, "fahrenheit", "celsius") == pytest.approx(37.7778, rel=1e-4)
    assert convert(1, "gb", "mb") == 1024
    with pytest.raises(ValueError):
        convert(1, "kg", "miles")


# ── new skills end to end (fake PC / network / LLM) ──────────────────────────

def test_calc_skill(env):
    assert env.say("What's 25 times 4?") == "That's 100."
    assert env.say("What is 10 divided by 0?") == "You can't divide by zero."
    assert env.say("Convert 5 kilometers to miles") == "5 kilometres is 3.1069 miles."


def test_write_document(env):
    out = env.say("Write a leave letter to my manager")
    assert out.startswith("On it. Done. It's open in Notepad")
    kind, path = env.pc.opened[-1]
    assert kind == "notepad" and Path(path).read_text(encoding="utf-8").startswith("Dear Manager")
    assert "leave letter" in env.llm.generated[1]


def test_write_literal_keeps_case(env):
    env.say("Write Hello World in Notepad")
    _, path = env.pc.opened[-1]
    assert Path(path).read_text(encoding="utf-8").strip() == "Hello World"


def test_code_write_and_run_needs_yes(env):
    out = env.say("Write a Python script that renames files")
    assert "Done." in out and "say run it" in out
    kind, path = env.pc.opened[-1]
    assert kind == "editor" and Path(path).suffix == ".py"
    assert Path(path).read_text(encoding="utf-8") == "import os\nprint('renaming')\n"
    assert env.say("Run it").startswith("This runs")
    assert not hasattr(env.pc, "ran")
    assert env.say("yes") == "Running it in a new window."
    assert env.pc.ran[0] == ["py", Path(path).name]


def test_extract_code():
    assert extract_code("text\n```js\nconsole.log(1)\n```\nmore") == "console.log(1)\n"
    assert extract_code("print(1)") == "print(1)\n"


def test_type_and_copy(env):
    env.say("Type Dear Sir, thank you.")
    assert env.pc.typed == "Dear Sir, thank you."
    env.say("What time is it?")
    env.say("Copy that")
    assert env.pc.clip == "It's 2:00 PM."


def test_windows_controls(env):
    assert env.say("Turn on dark mode") == "Dark mode on." and env.pc.dark is True
    assert env.say("Turn off the wifi") == "Wi-Fi is off." and env.pc.radios == ("wifi", "off")
    assert env.say("Empty the recycle bin").startswith("Permanently delete the 3 items")
    assert env.say("no") == "Okay, I won't." and env.pc.bin == 3
    env.say("Empty the recycle bin")
    assert env.say("yes") == "Recycle bin emptied." and env.pc.bin == 0
    assert env.say("Empty the recycle bin") == "The recycle bin is already empty."
    assert env.say("Log off").startswith("Sign out of Windows?")
    env.say("Minimize all windows")
    assert "win+d" in env.pc.keys
    assert env.say("Switch to Chrome") == ""
    assert env.say("Switch to notepad") == "Notepad wasn't open, so I've started it."


def test_find_files(env, tmp_path):
    env.pc.files = [tmp_path / "Resume 2026.pdf", tmp_path / "resume_tool.exe"]
    assert env.say("Find my file called resume").startswith("Opening Resume 2026.pdf")
    env.pc.files = [tmp_path / "resume_tool.exe"]
    assert "showed it in File Explorer" in env.say("Find my file called resume")
    assert env.pc.opened[-1][0] == "reveal"            # programs are never started by voice


def test_system_info(env):
    assert env.say("What's my IP address?") == "Your local IP address is 192 dot 168 dot 1 dot 20."
    assert env.say("How long has my computer been on?") == "Your PC has been on for 3 days, 4 hours and 5 minutes."
    assert env.say("What's using my memory?") == \
        "The biggest memory users are chrome with 2.1 gigabytes, Code with 900 megabytes and ollama with 512 megabytes."
    assert env.say("Am I connected?") == "You're online on HomeNet."


def test_news(env):
    env.net.get_text = lambda url, params=None, browser=False: (
        "<rss><channel><item><title>Rain expected in city - The Hindu</title></item>"
        "<item><title>Team wins final - ESPN</title></item></channel></rss>")
    assert env.say("What's the news?") == "The top headlines: Rain expected in city. ... Team wins final."


def test_web_searches(env):
    env.say("Search YouTube for lofi music")
    env.say("Google best laptops")
    assert env.pc.urls == ["https://www.youtube.com/results?search_query=lofi%20music",
                           "https://www.google.com/search?q=best%20laptops"]


def test_snooze(env):
    assert env.say("Snooze") == "There's nothing to snooze."
    import time
    env.skills.state["last_rang"] = (Item(id="a", kind="alarm", due=0), time.time())
    assert env.say("Snooze") == "Snoozed for 9 minutes."
    [a] = env.sched.list("alarm")
    assert a.due == (NOW + timedelta(minutes=9)).timestamp()


def test_briefing(env):
    env.say("Add milk to my shopping list")
    env.say("Remind me to call mom in 2 hours")
    out = env.say("Good morning")
    assert out.startswith("Good afternoon, Adi. It's 2:00 PM on Thursday. It's 25 degrees in Bengaluru")
    assert "Your calendar is clear today." in out and "1 reminder today" in out and "1 thing on your to-do list" in out


def test_plain_body():
    msg = EmailMessage()
    msg.set_content("Hi,\nPlease send the report.\n\nOn Mon, Priya wrote:\n> old stuff")
    assert plain_body(msg) == "Hi, Please send the report."
    html = EmailMessage()
    html.set_content("<html><style>p{}</style><p>Meeting at <b>5</b></p></html>", subtype="html")
    assert plain_body(html) == "Meeting at 5"


def test_email_read(env):
    class FakeMail:
        def configured(self): return True
        def latest(self): return ("Priya", "Report", "Hi Adi, " + "please send the quarterly report soon. " * 20)
    env.skills.mail = FakeMail()
    assert env.say("Read my latest email") == \
        "From Priya, subject: Report. Priya wants the report by Friday. Reply to confirm."
