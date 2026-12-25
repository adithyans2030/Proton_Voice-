"""Settings, read from %LOCALAPPDATA%\\Proton\\config.toml (created with defaults on first run).

Personal data (timers, to-dos, notes, calendar, logs, models) lives under the same folder, not in the
repository and not in OneDrive. Override the folder with the PROTON_HOME environment variable.
"""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_CONFIG = """\
# Nebula settings. Restart Nebula after editing.

[assistant]
user_name = "Adi"            # your name (used in documents, and by chat if address is empty)
persona = "butler"           # "butler": composed, courteous, dry wit; "plain": just the facts
address = ""                 # how Nebula addresses you now and then, e.g. "sir", "ma'am", your name; empty = no title
greet_on_start = true        # say a short greeting when Nebula starts
voice = "piper:en_US-lessac-medium"   # natural offline voice; or a Windows voice: David, Zira or Hazel
speech_rate = 1              # -10 (slow) .. 10 (fast)
follow_up_seconds = 15       # after an answer, keep listening this long, so you don't have to say the name again;
                             # speech that doesn't sound like a request is ignored. 0 = always say the name
city = "Bangalore"           # default place for the weather

[memory]
learn = true                 # learn lasting facts about you from conversations (shown as "Remembered: ...")
keep_conversations_days = 90 # conversation history older than this is deleted; facts stay until you say "forget"

[wake_word]
phrase = "nebula, buddy, bud, fred"   # the names it answers to: "Hey Buddy", "Nebula, what time is it?"
                             # any name works; "hey_jarvis" (on its own) uses a model made for it
threshold = 0.5              # hey_jarvis only: 0..1; raise it if it wakes by itself, lower it if it misses you

[speech]
model = "parakeet"           # turns your speech into text: "parakeet" (more accurate) or "whisper-base.en"

[window]
ui = "hologram"              # what you see: "hologram", or "robot" (the old one)

[screen]
ocr = "paddle"               # reads text on screen and camera: "paddle" (more accurate) or "windows" (faster)

[microphone]
device = ""                  # part of the microphone's name; empty = Windows default

[llm]
model = "qwen2.5:3b"         # an Ollama model that fits in your GPU (also used by the agent, so no model swapping)
code_model = ""              # optional bigger model just for writing code (e.g. "llama3.1"); slower, better code
agent_model = "qwen2.5:3b"   # model for multi-step tasks (must support tool calling); "" turns the agent off
url = "http://127.0.0.1:11434"

[email]
# Password is NOT stored here: run  python -m proton set-email-password
# (for Gmail, use an App Password: Google Account -> Security -> App passwords)
address = ""
imap_server = "imap.gmail.com"
smtp_server = "smtp.gmail.com"
smtp_port = 587

[email.contacts]
# who "send an email to <name>" may go to, e.g.
# mom = "someone@example.com"

[smart_home.devices]
# Each device needs an "on" and an "off" URL (an IFTTT webhook, a Home Assistant webhook,
# or a local smart-plug API), e.g.
# "bedroom light" = { on = "https://maker.ifttt.com/trigger/light_on/with/key/KEY", off = "https://..." }

[apps.aliases]
# extra names for apps, e.g.
# browser = "Google Chrome"
"""


@dataclass
class Settings:
    home: Path
    user_name: str = "Adi"
    persona: str = "butler"
    address: str = ""
    greet_on_start: bool = True
    voice: str = "piper:en_US-lessac-medium"
    speech_rate: int = 1
    follow_up_seconds: float = 0.0
    city: str = "Bangalore"
    wake_threshold: float = 0.5
    wake_phrase: str = "nebula"
    stt_model: str = "parakeet"
    ui: str = "hologram"
    mic_device: str = ""
    ocr: str = "paddle"
    llm_model: str = "qwen2.5:3b"
    llm_url: str = "http://127.0.0.1:11434"
    code_model: str | None = None
    agent_model: str = "qwen2.5:3b"
    memory_learn: bool = True
    memory_days: int = 90
    email_address: str = ""
    imap_server: str = "imap.gmail.com"
    smtp_server: str = "smtp.gmail.com"
    smtp_port: int = 587
    contacts: dict[str, str] = field(default_factory=dict)
    devices: dict[str, dict[str, str]] = field(default_factory=dict)
    app_aliases: dict[str, str] = field(default_factory=dict)

    @property
    def wake_words(self) -> str:
        """What to tell people to say, e.g. "Hey Nebula"."""
        p = self.wake_phrase.split(",")[0].strip().lower().replace("_", " ")
        if p in ("hey jarvis", "jarvis"):
            return "Hey Jarvis"
        return "Hey " + p.title()

    @property
    def models_dir(self) -> Path:
        return self.home / "models"

    @property
    def data_dir(self) -> Path:
        return self.home / "data"

    @property
    def logs_dir(self) -> Path:
        return self.home / "logs"

    @property
    def config_path(self) -> Path:
        return self.home / "config.toml"

    def ensure_dirs(self) -> None:
        for d in (self.home, self.models_dir, self.data_dir, self.logs_dir):
            d.mkdir(parents=True, exist_ok=True)


def default_home() -> Path:
    env = os.environ.get("PROTON_HOME")
    if env:
        return Path(env)
    return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Proton"


def load_settings(home: Path | None = None) -> Settings:
    home = Path(home) if home else default_home()
    settings = Settings(home=home)
    settings.ensure_dirs()
    if not settings.config_path.exists():
        settings.config_path.write_text(DEFAULT_CONFIG, encoding="utf-8")
    raw = tomllib.loads(settings.config_path.read_text(encoding="utf-8"))

    a = raw.get("assistant", {})
    settings.user_name = str(a.get("user_name", settings.user_name))
    settings.persona = str(a.get("persona", settings.persona)).strip().lower() or "butler"
    settings.address = str(a.get("address", settings.address)).strip()
    settings.greet_on_start = bool(a.get("greet_on_start", settings.greet_on_start))
    settings.voice = str(a.get("voice", settings.voice))
    settings.speech_rate = int(a.get("speech_rate", settings.speech_rate))
    settings.follow_up_seconds = float(a.get("follow_up_seconds", settings.follow_up_seconds))
    settings.city = str(a.get("city", settings.city))
    settings.wake_threshold = float(raw.get("wake_word", {}).get("threshold", settings.wake_threshold))
    settings.wake_phrase = str(raw.get("wake_word", {}).get("phrase", settings.wake_phrase)).strip() or "nebula"
    settings.mic_device = str(raw.get("microphone", {}).get("device", ""))
    settings.stt_model = str(raw.get("speech", {}).get("model", settings.stt_model)).strip().lower()
    settings.ui = str(raw.get("window", {}).get("ui", settings.ui)).strip().lower()
    settings.ocr = str(raw.get("screen", {}).get("ocr", settings.ocr)).strip().lower()
    llm = raw.get("llm", {})
    settings.llm_model = str(llm.get("model", settings.llm_model))
    settings.llm_url = str(llm.get("url", settings.llm_url)).rstrip("/")
    settings.code_model = str(llm.get("code_model", "")).strip() or None
    settings.agent_model = str(llm.get("agent_model", settings.agent_model)).strip()
    mem = raw.get("memory", {})
    settings.memory_learn = bool(mem.get("learn", settings.memory_learn))
    settings.memory_days = max(1, int(mem.get("keep_conversations_days", settings.memory_days)))
    em = raw.get("email", {})
    settings.email_address = str(em.get("address", ""))
    settings.imap_server = str(em.get("imap_server", settings.imap_server))
    settings.smtp_server = str(em.get("smtp_server", settings.smtp_server))
    settings.smtp_port = int(em.get("smtp_port", settings.smtp_port))
    settings.contacts = {k.lower(): str(v) for k, v in em.get("contacts", {}).items()}
    devices = raw.get("smart_home", {}).get("devices", {})
    settings.devices = {k.lower(): {"on": str(v.get("on", "")), "off": str(v.get("off", ""))}
                        for k, v in devices.items() if isinstance(v, dict)}
    settings.app_aliases = {k.lower(): str(v) for k, v in raw.get("apps", {}).get("aliases", {}).items()}
    return settings
