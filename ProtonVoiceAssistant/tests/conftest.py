from datetime import datetime
from types import SimpleNamespace

import pytest

from proton.config import load_settings
from proton.dialog import Dialog
from proton.scheduler import Scheduler
from proton.skills.base import Skills, load_all

load_all()
NOW = datetime(2026, 11, 19, 14, 0)


class FakePC:
    def __init__(self, docs=None):
        self.docs, self.files, self.bin = docs, [], 3
        self.volume, self.muted, self.brightness = 50, False, 60
        self.keys, self.opened, self.urls, self.closed = [], [], [], []
        self.locked = self.slept = False
        self.shutdowns = []

    def get_volume(self): return self.volume
    def set_volume(self, v): self.volume = max(0, min(100, v)); return self.volume
    def set_mute(self, m): self.muted = m
    def get_brightness(self): return self.brightness
    def set_brightness(self, v): self.brightness = max(0, min(100, v)); return self.brightness
    def media_key(self, k): self.keys.append(k)
    def open_app(self, name):
        if name in ("chrome", "notepad", "youtube"):
            self.opened.append(name)
            return name
        return None
    def open_url(self, url): self.urls.append(url)
    def close_app(self, name): self.closed.append(name); return [name or "active"]
    def active_window(self): return "Report.docx - Word"
    def clipboard(self): return "copied text"
    def camera_look(self, models_dir): return self.view
    def camera_read(self): return self.paper
    def screenshot(self): return "shot.png"
    def lock(self): self.locked = True
    def sleep(self): self.slept = True
    def shutdown(self, restart=False, delay=30): self.shutdowns.append((restart, delay))
    def abort_shutdown(self): return bool(self.shutdowns)
    def battery(self): return SimpleNamespace(percent=81.4, power_plugged=True, secsleft=-2)
    def stats(self): return {"cpu": 12, "ram": 55, "disk_free_gb": 120.4, "disk_pct": 60}
    # newer abilities
    def logoff(self): self.shutdowns.append("logoff")
    def uptime_seconds(self): return 3 * 86400 + 4 * 3600 + 5 * 60
    def top_processes(self, n=3): return [("chrome", 2150.0), ("Code", 900.0), ("ollama", 512.0)][:n]
    def local_ip(self): return "192.168.1.20"
    def wifi_name(self): return "HomeNet"
    def type_text(self, text): self.typed = getattr(self, "typed", "") + text
    def set_clipboard(self, text): self.clip = text
    def documents_dir(self): return self.docs
    def open_in_notepad(self, path): self.opened.append(("notepad", path))
    def open_in_editor(self, path): self.opened.append(("editor", path)); return "VS Code"
    def open_file(self, path): self.opened.append(("file", path))
    def reveal(self, path): self.opened.append(("reveal", path))
    def run_in_terminal(self, args, cwd): self.ran = (args, cwd)
    def find_files(self, query, kind="file", limit=5, seconds=5.0):
        return [p for p in self.files if query in p.name.lower()][:limit]
    def set_theme(self, dark): self.dark = dark
    def radio(self, kind, state): self.radios = (kind, state); return "Allowed"
    def recycle_bin_count(self): return self.bin
    def empty_recycle_bin(self): self.bin = 0
    def show_desktop(self): self.keys.append("win+d")
    def window_action(self, action): self.keys.append(action); return "Report.docx - Word"
    def focus_window(self, name): return "Google Chrome" if name == "chrome" else None


class FakeNet:
    def __init__(self):
        self.calls = []

    def get_json(self, url, params=None):
        self.calls.append(url)
        if "geocoding" in url:
            return {"results": [{"name": "Bengaluru", "latitude": 12.97, "longitude": 77.59}]}
        if "forecast" in url:
            return {"current": {"temperature_2m": 24.6, "apparent_temperature": 25, "weather_code": 2},
                    "daily": {"weather_code": [2, 61], "temperature_2m_max": [28.2, 27], "temperature_2m_min": [19.1, 18],
                              "precipitation_probability_max": [10, 70]}}
        raise AssertionError(url)

    def get_text(self, url, params=None, browser=False):
        self.calls.append(url)
        return '{"videoId":"abcdefghijk"}'

    def get_status(self, url):
        self.calls.append(url)
        return 200


class FakeLLM:
    def __init__(self, rewrites=None, answer="Because of Rayleigh scattering. Blue light scatters more."):
        self.rewrites = rewrites or {}
        self.answer = answer
        self.chats = []

    def rewrite(self, text):
        return self.rewrites.get(text, ("question", ""))

    def structured(self, system, prompt, schema, model=None, num_predict=300, timeout=60):
        self.structured_calls = getattr(self, "structured_calls", []) + [prompt]
        return self.learned.pop(0) if getattr(self, "learned", None) else {"facts": []}

    def generate(self, system, prompt, num_predict=800, model=None, timeout=180, temperature=0.3):
        self.generated = (system, prompt)
        if "programmer" in system:
            return "Here you go:\n```python\nimport os\nprint('renaming')\n```\nEnjoy!"
        if "Summarise" in system:
            return "Priya wants the report by Friday. Reply to confirm."
        return "Dear Manager,\n\nI request leave tomorrow.\n\nRegards"

    def chat_stream(self, history, user_name="", now=None, facts=None, persona=""):
        self.facts, self.persona = facts, persona
        self.chats.append(list(history))
        yield from self.answer.split(". ")


class Clock:
    def __init__(self, dt):
        self.dt = dt

    def __call__(self):
        return self.dt


@pytest.fixture
def env(tmp_path):
    settings = load_settings(tmp_path)
    settings.follow_up_seconds = 0      # tests/test_conversation.py turns the conversation on
    settings.persona = "plain"      # exact wording in tests; the butler manner has its own tests
    clock = Clock(NOW)
    fired = []
    sched = Scheduler(settings.data_dir / "schedule.json", on_due=fired.append, clock=lambda: clock.dt.timestamp())
    pc, net, llm = FakePC(docs=tmp_path / "Documents"), FakeNet(), FakeLLM()
    from proton.memory.store import MemoryStore
    memory = MemoryStore(settings.data_dir / "memory.db", embedder=None, now=clock)
    skills = Skills(settings=settings, scheduler=sched, pc=pc, net=net, now=clock, llm=llm, memory=memory)
    dialog = Dialog(skills, llm)
    return SimpleNamespace(settings=settings, clock=clock, sched=sched, fired=fired, pc=pc, net=net, llm=llm,
                           skills=skills, dialog=dialog, say=lambda t: text_of(dialog.handle(t)))


def text_of(reply):
    if reply.sentences is not None:
        return " ".join(reply.sentences)
    return reply.text
