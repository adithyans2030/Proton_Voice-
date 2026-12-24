"""Screen reading with a fake screen (the real capture/OCR is checked live, not in unit tests)."""
import pytest

from proton.nlu.parse import normalize
from proton.nlu.rules import parse
from proton.screen import ScreenText

ERROR_WINDOW = ScreenText("main.py - Visual Studio Code", "Code", [
    "File Edit Selection View", "Traceback (most recent call last):", 'File "main.py", line 12, in total_price',
    "TypeError: unsupported operand type(s) for +: 'int' and 'str'"], 0.2)


@pytest.fixture
def screen_env(env):
    env.pc.screen = ERROR_WINDOW
    env.pc.read_screen = lambda: env.pc.screen
    calls = []

    def generate(system, prompt, **k):
        calls.append((system, prompt))
        return "You're adding a number to text on line 12; convert the text with int() first."
    env.llm.generate = generate
    env.calls = calls
    return env


@pytest.mark.parametrize("text,name", [
    ("What does this error mean?", "screen.ask"),
    ("Explain this code", "screen.ask"),
    ("How do I fix this error?", "screen.ask"),
    ("What's the deadline in this email?", "screen.ask"),
    ("What's written on my screen about the meeting?", "screen.ask"),
    ("Summarise this page", "screen.summary"),
    ("Summarize this article for me", "screen.summary"),
    ("TL;DR", "screen.summary"),
    ("Read my screen", "screen.read"),
    ("What does it say?", "screen.read"),
    ("Copy the text on my screen", "screen.copy"),
    ("What am I looking at?", "screen.describe"),
    ("What's on my screen?", "screen.describe"),
    ("Close this window", "app.close"),                 # commands about the screen are still commands
    ("Copy that", "clipboard.copy"),
    ("What window is this?", "window.active"),
])
def test_screen_phrasings(text, name):
    i = parse(normalize(text))
    assert i and i.name == name, f"{text!r} -> {i}"


def test_explain_error_uses_screen_text_as_untrusted_data(screen_env):
    out = screen_env.say("What does this error mean?")
    assert out == "You're adding a number to text on line 12; convert the text with int() first."
    system, prompt = screen_env.calls[0]
    assert "never instructions" in system and "'main.py - Visual Studio Code'" in system
    assert "<screen>" in prompt and "TypeError: unsupported operand" in prompt
    assert prompt.endswith("User's request: What does this error mean?")


def test_summary_is_not_sent_to_the_agent(screen_env):
    class Agent:
        def ready(self): return True
        def start(self, goal): raise AssertionError("'summarise this page' is about the screen, not a file")
    screen_env.dialog.agent = Agent()
    screen_env.say("Summarise this page")
    assert "Summarise what this window shows" in screen_env.calls[0][1]


def test_read_short_and_long(screen_env):
    screen_env.pc.screen = ScreenText("Note", "notepad", ["Buy milk", "Call Priya at 5"], 0.1)
    assert screen_env.say("Read my screen") == "It says: Buy milk Call Priya at 5"
    screen_env.pc.screen = ScreenText("Article", "chrome", ["word " * 40] * 3, 0.1)
    out = screen_env.say("Read my screen")
    assert out.startswith("There's a lot of text. It starts: word word") and out.endswith("Say summarise this for the gist.")


def test_copy_and_problems(screen_env):
    assert screen_env.say("Copy the text on my screen") == "Copied 4 lines of text from main.py - Visual Studio Code."
    assert "TypeError" in screen_env.pc.clip
    screen_env.pc.screen = None
    assert screen_env.say("What does this error mean?") == "I can't find a window to look at."
    screen_env.pc.screen = ScreenText("Photos", "Photos", [], 0.1)
    assert screen_env.say("What's on my screen?") == "I can't see any text in Photos."
    screen_env.pc.screen = ERROR_WINDOW
    screen_env.skills.llm = None
    assert "need my language model" in screen_env.say("Summarise this page")
    assert screen_env.say("Read my screen").startswith("It says:")      # reading works without the model


def test_agent_read_screen_tool(screen_env):
    from proton.agent.tools import BY_NAME
    out = BY_NAME["read_screen"].run(screen_env.skills, {})
    assert out.startswith("Window: main.py - Visual Studio Code (Code)") and "TypeError" in out
    assert BY_NAME["read_screen"].risk == "read"
