"""Camera, PaddleOCR decoding, Silero v6, Nebula's browser, hologram and news briefing. No real camera, screen or web."""
import json
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from proton.browser import Browser, BrowserError, Element, best_match, is_local, outline
from proton.nlu.parse import normalize
from proton.nlu.rules import parse
from proton.paddle_ocr import ctc_decode, join_lines
from proton.vision import CameraError, NAMES, Seen, decode, describe, known_object


@pytest.mark.parametrize("text,name,slots", [
    ("What do you see?", "camera.look", {}),
    ("What can you see through the camera?", "camera.look", {}),
    ("What am I holding?", "camera.look", {}),
    ("Can you see my phone?", "camera.find", {"object": "phone"}),
    ("Is there a cup on the camera?", "camera.find", {"object": "cup"}),
    ("How many people are in the room?", "camera.count", {}),
    ("Read this paper", "camera.read", {}),
    ("Read this with the camera", "camera.read", {}),
    ("Browse to wikipedia", "browser.open", {"site": "wikipedia"}),
    ("Click on Sign up", "browser.click", {"target": "sign up"}),
    ("Click the Learn more link", "browser.click", {"target": "learn more"}),
    ("Type cats into the search box and press enter", "browser.type", {"text": "cats", "field": "search", "submit": True}),
    ("Stop browsing", "browser.close", {}),
    ("Turn my clipboard into audio", "narrate.clipboard", {}),
    ("Make a recording of the text I copied", "narrate.clipboard", {}),
    ("Read my clipboard", "clipboard.read", {}),
    ("Show me the hologram", "ui.hologram", {}),
    ("Close the hologram", "ui.hologram_off", {}),
    ("World news", "news.briefing", {"kind": "world"}),
    ("What are the finance headlines?", "news.briefing", {"kind": "finance"}),
    # still what they were
    ("Read this", "screen.read", {}),
    ("What's on my screen?", "screen.describe", {}),
    ("Type hello world", "type.text", {"text": "hello world"}),
    ("Open the camera", "app.open", {"name": "camera"}),
    ("Close the browser", "app.close", {"name": "browser"}),
    ("Latest news about cricket", "news.get", {"topic": "cricket"}),
    ("Enter space", "ui.console", {}),
])
def test_phrases(text, name, slots):
    i = parse(normalize(text))
    assert i and (i.name, i.slots) == (name, slots), f"{text!r} -> {i}"


@pytest.mark.parametrize("text", ["Can you see a problem with this plan?", "Browse to amazon and search for shoes"])
def test_left_for_chat_or_the_agent(text):
    i = parse(normalize(text))
    assert i is None or not i.name.startswith(("camera.", "browser."))


# ── camera ───────────────────────────────────────────────────────────────────

def test_camera_answers(env):
    env.pc.view = [Seen("person", .9, .5), Seen("person", .8, .2), Seen("cell phone", .7, .9)]
    assert env.say("What do you see?") == "I can see two people and a phone."
    assert env.say("Can you see my phone?") == "Yes, I can see a phone, on your left as you face the camera."
    assert env.say("Can you see my mug?") == "No, I can't see a cup."
    assert env.say("How many people are in the room?") == "I can see two people."
    env.pc.view = []
    assert env.say("What do you see?") == "I don't recognise anything in view."
    assert env.say("Is anyone behind me?") == "I can't see anyone."


def test_camera_problem_is_spoken(env):
    def broken(models_dir):
        raise CameraError("The camera only shows black. Is its privacy cover closed?")
    env.pc.camera_look = broken
    assert env.say("What do you see?") == "The camera only shows black. Is its privacy cover closed?"


def test_camera_reads_paper(env):
    env.pc.paper = ["Dentist", "Monday 10 AM"]
    assert env.say("Read this paper") == "It says: Dentist Monday 10 AM"
    env.pc.paper = []
    assert env.say("Read this paper").startswith("I can't make out any text.")


def test_object_names():
    assert len(NAMES) == 80 and NAMES[0] == "person" and NAMES[79] == "toothbrush" and "traffic light" in NAMES
    assert known_object("mugs") == "cup" and known_object("glasses") == "wine glass" and known_object("idea") is None
    assert describe([Seen("knife", 1, 0)] * 2 + [Seen("apple", 1, 0), Seen("bus", 1, 0)]) == "two knives, an apple and a bus"


def test_overlapping_guesses_are_merged():
    out = np.zeros((84, 4), np.float32)
    out[:4] = np.array([[100, 100, 50, 50], [103, 101, 50, 50], [300, 100, 50, 50], [100, 100, 50, 50]]).T
    out[4, 0], out[4, 1], out[4, 2], out[5, 3] = .9, .8, .7, .1       # same person twice, another one, noise
    kept = decode(out)
    assert [(k[0], k[5]) for k in kept] == [(100, 0), (300, 0)]


# ── PaddleOCR ────────────────────────────────────────────────────────────────

def test_ctc_and_reading_order():
    probs = np.eye(4)[[0, 1, 1, 0, 1, 2, 2, 3]]
    assert ctc_decode(probs, ["", "a", "b", " "]) == ("aab ", 1.0)
    assert ctc_decode(np.eye(4)[[0, 0]], ["", "a", "b", " "]) == ("", 0.0)

    def box(x, y, w, h=20):
        return np.array([[x, y], [x + w, y], [x + w, y + h], [x, y + h]], float)
    items = [(box(10, 50, 90), "second line"), (box(65, 11, 40), "world"), (box(10, 10, 50), "Hello"), (box(400, 10, 60), "far away")]
    assert join_lines(items) == ["Hello world", "far away", "second line"]


def test_ocr_falls_back_to_windows(monkeypatch, tmp_path):
    from proton import paddle_ocr, screen
    monkeypatch.setattr(screen, "windows_ocr", lambda img: ["from windows"])
    screen.choose_ocr("paddle", tmp_path)                        # models not installed
    assert screen.ocr(None) == ["from windows"]
    monkeypatch.setattr(paddle_ocr, "available", lambda d: True)
    monkeypatch.setattr(paddle_ocr, "read", lambda img, d: ["from paddle"])
    screen.choose_ocr("paddle", tmp_path)
    assert screen.ocr(None) == ["from paddle"]
    monkeypatch.setattr(paddle_ocr, "read", lambda img, d: 1 / 0)
    assert screen.ocr(None) == ["from windows"]
    screen.choose_ocr("windows", tmp_path)
    assert screen.ocr(None) == ["from windows"]


# ── Silero v6 ────────────────────────────────────────────────────────────────

def test_vad_feeds_every_sample_once():
    from proton.audio import VAD
    seen = []

    def run(_, inputs):
        seen.append(inputs["input"][0])
        return np.array([[0.75]], np.float32), inputs["state"]
    vad = VAD.__new__(VAD)
    vad._old, vad._session = None, SimpleNamespace(run=run)
    vad.reset()
    pcm = np.arange(1280 * 4, dtype=np.int16)
    assert [vad.prob(f) for f in pcm.reshape(4, 1280)] == [0.75] * 4
    assert len(seen) == 10 and all(len(x) == 64 + 512 for x in seen)                 # 5120 samples / 512
    assert np.array_equal(np.concatenate([x[64:] for x in seen]) * 32768, pcm)
    assert np.array_equal(seen[1][:64], seen[0][-64:])                               # context from the chunk before
    vad.reset()
    assert not vad._context.any() and not len(vad._carry)


def test_closing_the_microphone_ends_quietly(monkeypatch):
    import queue
    from proton.audio import Mic
    mic = Mic.__new__(Mic)

    class Closed:
        def get(self, timeout): raise queue.Empty

    def is_active(): raise OSError("Stream not open")
    mic._q, mic._stream = Closed(), SimpleNamespace(is_active=is_active)
    assert list(mic.frames()) == []


# ── the browser ──────────────────────────────────────────────────────────────

SNAPSHOT = """- generic [active] [ref=e1]:
  - heading "Example Shop" [level=1] [ref=e2]
  - searchbox "Search products" [ref=e3]
  - link "Sign in" [ref=e4] [cursor=pointer]:
    - /url: /login
  - link "Sign up for free" [ref=e5]
  - button "Buy \\"now\\"" [ref=e6]
  - paragraph [ref=e7]: Free delivery over 500 rupees.
"""


def test_outline_and_matching():
    elements, text = outline(SNAPSHOT)
    assert [(e.role, e.name, e.ref) for e in elements] == [
        ("searchbox", "Search products", "e3"), ("link", "Sign in", "e4"), ("link", "Sign up for free", "e5"),
        ("button", 'Buy "now"', "e6")]
    assert "Example Shop" in text and "Free delivery over 500 rupees." in text
    roles = {"link", "button"}
    assert best_match(elements, "sign up", roles).ref == "e5"
    assert best_match(elements, "sign in", roles).ref == "e4"
    assert best_match(elements, "buy now", roles).ref == "e6"
    assert best_match(elements, "delete account", roles) is None
    pages = [Element("link", "Messier 43", "a"), Element("link", "Continue", "b")]
    assert best_match(pages, "Messier 42", roles) is None             # found live: it clicked 43
    assert best_match(pages, "continu", roles).ref == "b"
    assert best_match(elements, "sign up", roles, exact=True) is None  # the agent clicks only what you approved
    assert best_match([Element("textbox", "Sign up", "x")], "sign up", roles) is None


def test_local_addresses():
    for url in ("http://localhost:3000", "http://192.168.1.1/admin", "http://127.0.0.1", "http://router.lan", "http://[::1]/",
                "http://nas/", "http://169.254.1.1"):
        assert is_local(url), url
    for url in ("https://example.com", "http://8.8.8.8/"):
        assert not is_local(url), url


FAKE_SERVER = r"""
import json, sys
snap = json.loads(sys.argv[1])
def say(o): print(json.dumps(o), flush=True)
for line in sys.stdin:
    m = json.loads(line)
    if "id" not in m: continue
    if m["method"] == "initialize": say({"jsonrpc": "2.0", "id": m["id"], "result": {}}); continue
    tool, args = m["params"]["name"], m["params"]["arguments"]
    say({"jsonrpc": "2.0", "method": "notifications/message", "params": {}})
    if tool == "browser_navigate" and "missing" in args["url"]:
        r = {"isError": True, "content": [{"type": "text", "text": "### Error\nError: net::ERR_NAME_NOT_RESOLVED"}]}
    elif tool == "browser_navigate" and "crash" in args["url"]: sys.exit(1)
    elif tool == "browser_snapshot":
        r = {"content": [{"type": "text", "text": "- Page URL: https://shop.example/\n- Page Title: Shop\n```yaml\n" + snap + "```"}]}
    else:
        print(tool, json.dumps(args), file=open("calls.txt", "a"))
        r = {"content": []}
    say({"jsonrpc": "2.0", "id": m["id"], "result": r})
"""


@pytest.fixture
def shop(env, tmp_path):
    (tmp_path / "server.py").write_text(FAKE_SERVER)
    env.skills.browser = Browser(tmp_path, [sys.executable, str(tmp_path / "server.py"), json.dumps(SNAPSHOT)])
    env.calls = lambda: [line.split(" ", 1) for line in (tmp_path / "calls.txt").read_text().splitlines()]
    yield env
    env.skills.browser.close()


def test_browsing_by_voice(shop):
    assert shop.say("Click on sign up") == "I don't have a page open. Ask me to browse to a site first."
    assert shop.say("Browse to shop.example.com/Deals") == "Shop is open."
    assert shop.say("Click on sign up") == "Clicked Sign up for free."
    assert shop.say("Type Red Shoes into the search box and press enter") == "Typed it into Search products and pressed Enter."
    assert shop.say("Click on delete account") == "I can't find anything called delete account on this page."
    calls = [(name, json.loads(args)) for name, args in shop.calls()]
    assert calls[0] == ("browser_navigate", {"url": "https://shop.example.com/Deals"})
    assert calls[1][1]["target"] == "e5"
    assert calls[2][1] == {"element": "Search products", "target": "e3", "text": "Red Shoes", "submit": True}
    assert shop.say("Stop browsing") == "Closed my browser."
    assert not shop.skills.browser.running


def test_browser_errors_and_restart(shop):
    b = shop.skills.browser
    with pytest.raises(BrowserError, match="ERR_NAME_NOT_RESOLVED"):
        b.open("https://missing.example")
    with pytest.raises(BrowserError, match="only open web addresses"):
        b.open("file:///C:/Windows/win.ini")
    with pytest.raises(BrowserError, match="stopped working"):
        b.open("https://crash.example")
    assert b.open("https://shop.example")[0] == "Shop"          # starts a fresh helper


def test_agent_must_ask_before_acting_on_a_page(shop):
    from proton.agent.tools import BY_NAME
    assert BY_NAME["browser_open"].risk == "read"
    assert BY_NAME["browser_click"].risk == BY_NAME["browser_type"].risk == "danger"
    assert "click Buy now" in BY_NAME["browser_click"].describe({"name": "Buy now"})
    assert "home network" in BY_NAME["browser_open"].run(shop.skills, {"url": "http://192.168.1.1"})
    out = BY_NAME["browser_open"].run(shop.skills, {"url": "shop.example.com"})
    assert "link 'Sign in'" in out and "Free delivery" in out


def test_browser_tools_only_for_browsing(env):
    from proton.agent.loop import Agent
    offered = []

    def chat_tools(messages, schemas, model=None):
        offered.append({s["function"]["name"] for s in schemas})
        return {"content": "Okay."}
    env.llm.chat_tools = chat_tools
    agent = Agent(env.skills, env.llm, "m", ask=lambda p: None)
    for goal in ("Check my calendar and then set a reminder at 5 pm", "Open example.com and then click Learn more"):
        list(agent.start(goal).sentences)
    assert "browser_click" not in offered[0] and "set_reminder" in offered[0]
    assert "browser_click" in offered[1]


def test_camera_waits_until_it_is_awake(monkeypatch):
    cv2 = pytest.importorskip("cv2")
    from proton import vision
    frames = [(False, None)] + [(True, np.zeros((4, 4, 3), np.uint8))] * 15 + [(True, np.full((4, 4, 3), 90, np.uint8))] * 20
    released = []
    cam = SimpleNamespace(isOpened=lambda: True, set=lambda *a: None, read=lambda: frames.pop(0),
                          release=lambda: released.append(True))
    monkeypatch.setattr(cv2, "VideoCapture", lambda *a: cam)
    assert vision.take_picture().mean() == 90 and released


def test_recording_the_clipboard(env, monkeypatch, tmp_path):
    import threading
    from proton.skills import narrate
    assert "isn't installed" in env.say("Turn my clipboard into audio")
    go = threading.Event()

    def run(args, input, **k):
        go.wait(5)
        assert input == b"copied text"
        open(args[1], "wb").close()
        return SimpleNamespace(returncode=0, stderr=b"")
    monkeypatch.setattr(narrate, "command", lambda home, out: ["x", str(out)])
    monkeypatch.setattr(narrate.subprocess, "run", run)
    monkeypatch.setattr(narrate, "free_memory_mb", lambda: 900)
    assert "enough free memory" in env.say("Turn my clipboard into audio") and "narrating" not in env.skills.state
    monkeypatch.setattr(narrate, "free_memory_mb", lambda: 5000)
    assert env.say("Turn my clipboard into audio").startswith("I'm making the recording. It will take about 1 minute,")
    assert env.say("Turn my clipboard into audio") == "I'm still working on the last recording."
    go.set()
    for t in threading.enumerate():
        if t.name == "narrate":
            t.join(5)
    assert env.pc.opened[-1][0] == "file" and env.pc.opened[-1][1].suffix == ".wav" and "narrating" not in env.skills.state
    env.pc.clipboard = lambda: ""
    assert env.say("Turn my clipboard into audio") == "Copy some text first, then ask me again."


# ── hologram and news ────────────────────────────────────────────────────────

def test_hologram_window(monkeypatch, tmp_path):
    from ui import hologram
    started = []

    class Proc:
        ended = None
        def __init__(self, args): started.append(args)
        def poll(self): return self.ended
        def terminate(self): self.ended = 0
    monkeypatch.setattr(hologram.subprocess, "Popen", Proc)
    monkeypatch.setattr(hologram, "find_browser", lambda: "msedge.exe")
    monkeypatch.setattr(hologram, "PORT", 0)
    monkeypatch.setattr(hologram, "serve", lambda hands, real=hologram.serve: real(hands, 0))
    h = hologram.Hologram(tmp_path, tmp_path)
    assert h.show() and h.show() and len(started) == 1 and h.showing       # a second "show" opens nothing new
    assert started[0][1].startswith("--app=http://127.0.0.1:")
    import requests
    url = started[0][1].removeprefix("--app=")
    (tmp_path / "hand_landmarker.task").write_bytes(b"model")
    (tmp_path / "private.txt").write_text("no")
    page = requests.get(url, timeout=5)
    assert "N.E.B.U.L.A." in page.text and "GESTURES OFF" in page.text
    assert requests.get(url + "orb.js", timeout=5).headers["Content-Type"] == "text/javascript"
    assert requests.get(url + "hands/hand_landmarker.task", timeout=5).content == b"model"
    for bad in ("hands/private.txt", "hands/..%2f..%2findex.html", "src/main.ts"):
        assert requests.get(url + bad, timeout=5).status_code == 404
    h.hide()
    assert not h.showing
    with pytest.raises(requests.ConnectionError):          # the page is served only while it is open
        requests.get(url, timeout=5)
    monkeypatch.setattr(hologram, "find_browser", lambda: None)
    assert not h.show()


def test_news_briefing(env):
    def feed(url, **k):
        if "aljazeera" in url:
            import requests
            raise requests.ConnectionError
        return f"<rss><channel><title>x</title><item><title>Story from {url.split('/')[2]}.</title></item></channel></rss>"
    env.net.get_text = feed
    assert env.say("World news") == ("The world headlines. BBC: Story from feeds.bbci.co.uk. ... "
                                     "New York Times: Story from rss.nytimes.com.")
