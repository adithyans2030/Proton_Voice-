"""Local LLM (Ollama) for two jobs: rewriting unusual requests into a command the rules understand,
and answering questions / chatting, streamed sentence by sentence so speech can start early.

The LLM never runs anything itself: a rewritten command still goes through the rules and the
normal skills (risky ones still ask for confirmation). Measured on gemma2:2b: it picks the right
*kind* of action well but gets numbers wrong when asked for raw values (20 minutes -> 20 seconds,
"quieter, 30 percent" -> 70), so it is asked for an English command instead, which the rules parse.
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Iterator

import requests

log = logging.getLogger("proton.llm")
DETACHED = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP   # keeps running if Proton exits

REWRITE_SYSTEM = """You turn a spoken request into ONE short command for a voice assistant, or say it is a question.
Use exactly these command phrasings (fill in the parts in angle brackets):
set a timer for <N> minutes | set an alarm for <time> | set an alarm in <N> minutes
remind me to <thing> in <N> minutes | remind me to <thing> at <time>
add <item> to my to do list | what's on my to do list | take a note <text>
volume up | volume down | set the volume to <N> percent | mute | unmute
brightness up | brightness down | set brightness to <N> | next song | previous song | pause
play <song or artist> | open <app or website> | close <app> | take a screenshot
lock the computer | shut down the computer | restart the computer
battery | system status | what's the weather | what's the weather in <place> tomorrow
search for <query> | check my email | send an email to <name> saying <text>
what's on my calendar today | add <event> to my calendar on <day> at <time>
turn on the <device> | turn off the <device> | tell me a joke | what time is it
what is <maths> | convert <N> <unit> to <unit> | write <document> in notepad | write a python script that <task>
type <text> | turn on dark mode | turn off wifi | turn on bluetooth | empty the recycle bin | show the desktop
switch to <app> | find my file called <name> | what's my ip address | what's the news | read my latest email
good morning | log off | snooze | search youtube for <query> | google <query>
Rules: keep numbers exactly as the user meant them (twenty minutes -> 20 minutes; "quieter, thirty percent" -> set the volume to 30 percent).
If the user asks a question, wants information, an explanation, advice or just chats, answer kind "question".
Reply with JSON only."""

REWRITE_EXAMPLES = [
    ("could you wake me up from my nap in like twenty minutes", {"kind": "command", "command": "set an alarm in 20 minutes"}),
    ("it's way too loud, put it at thirty", {"kind": "command", "command": "set the volume to 30 percent"}),
    ("fire up spotify", {"kind": "command", "command": "open spotify"}),
    ("i need to remember to buy eggs", {"kind": "command", "command": "add eggs to my to do list"}),
    ("why is the sky blue", {"kind": "question", "command": ""}),
    ("i'm bored", {"kind": "question", "command": ""}),
]

REWRITE_SCHEMA = {
    "type": "object",
    "properties": {"kind": {"type": "string", "enum": ["command", "question"]}, "command": {"type": "string"}},
    "required": ["kind", "command"],
}


def chat_system_prompt(user_name: str, now: datetime, facts: list[str] | None = None, persona: str = "") -> str:
    who = f"You are talking to {user_name}. " if user_name else ""
    if facts:
        who += ("What you remember about the user and your past conversations (use it only when it is relevant, "
                "and never mention this list): " + "; ".join(facts[:14]) + ". ")
    manner = (persona + " ") if persona else "Calm, precise, a touch of dry wit, never rude. "
    return (
        "You are Nebula, a voice assistant running entirely on the user's own PC. " + who + manner +
        "Your words are spoken aloud, so: answer in one to three "
        "short sentences, plain spoken English, no markdown, no lists, no emojis, no asterisks. "
        "If you are not sure of a fact, say so briefly instead of guessing. You cannot browse the internet in "
        "this mode; for current events suggest saying 'search for' followed by the topic. "
        f"It is {now.strftime('%A, %d %B %Y, %I:%M %p')}."
    )


_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'])")


def clean_for_speech(text: str) -> str:
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"[*_#`>|~]+", "", text)
    text = re.sub(r"^\s*[-•]\s+", "", text, flags=re.M)
    text = re.sub(r"\[(.*?)\]\(.*?\)", r"\1", text)
    return re.sub(r"\s+", " ", text).strip()


# Models that "think" before answering by default. Thinking adds seconds to every spoken reply, so it is off.
THINKING_MODELS = ("qwen3", "deepseek-r1", "magistral", "gpt-oss")


def no_think(model: str) -> dict:
    return {"think": False} if model and model.lower().startswith(THINKING_MODELS) else {}


class RewriteFailed(ValueError):
    """The model answered, but not with a usable command, even after a retry."""


class OllamaBroken(RuntimeError):
    """Ollama answers but can't run models: its install is damaged (seen after a failed auto-update)."""


def ollama_installer_running() -> bool:
    """An Ollama update/installer is running; starting Ollama now would lock files it is replacing."""
    try:
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, timeout=10,
                             creationflags=subprocess.CREATE_NO_WINDOW).stdout.lower()
    except (OSError, subprocess.TimeoutExpired):
        return False
    return '"ollamasetup' in out        # OllamaSetup.exe and its OllamaSetup.tmp helper


def find_ollama_app() -> Path | None:
    """The Ollama tray app (it runs the server and restarts it if it crashes)."""
    for p in (Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama app.exe",
              Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Ollama" / "ollama app.exe"):
        if p.exists():
            return p
    return None


class LLM:
    def __init__(self, url: str, model: str, timeout: float = 60):
        self.url, self.model, self.timeout = url.rstrip("/"), model, timeout
        self._last_start_try = 0.0
        self._start_lock = threading.Lock()

    def server_up(self) -> bool:
        try:
            return requests.get(f"{self.url}/api/version", timeout=2).ok
        except requests.RequestException:
            return False

    def ensure_running(self, wait: float = 30.0) -> bool:
        """Start Ollama if it isn't running (after a crash, an update, or waking from sleep).
        Tries at most once a minute so a broken install doesn't slow every request."""
        if self.server_up():
            return True
        if "127.0.0.1" not in self.url and "localhost" not in self.url:
            return False                          # a remote Ollama is not ours to start
        with self._start_lock:
            if self.server_up():
                return True
            if time.monotonic() - self._last_start_try < 60:
                return False
            self._last_start_try = time.monotonic()
            if ollama_installer_running():
                log.info("an Ollama update is installing; not starting Ollama until it finishes")
                return False
            app = find_ollama_app()
            if app is None:
                log.warning("Ollama is not running and its app was not found")
                return False
            log.info("starting Ollama: %s", app)
            subprocess.Popen([str(app)], cwd=str(app.parent), creationflags=DETACHED,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            end = time.monotonic() + wait
            while time.monotonic() < end:
                if self.server_up():
                    log.info("Ollama is up")
                    return True
                time.sleep(0.5)
            log.warning("Ollama did not come up within %.0f s", wait)
            return False

    def _post(self, path: str, **kwargs) -> requests.Response:
        """POST to Ollama; if it isn't running, start it once and retry."""
        try:
            r = requests.post(f"{self.url}{path}", **kwargs)
        except requests.ConnectionError:
            if not self.ensure_running():
                raise
            r = requests.post(f"{self.url}{path}", **kwargs)
        if r.status_code >= 500 and "binary not found" in r.text:
            log.error("Ollama cannot run models: %s", r.text[:300])
            raise OllamaBroken("Ollama's installation is damaged, probably by a failed update, so it can't run "
                               "models. Reinstall Ollama from ollama dot com.")
        return r

    def available(self) -> bool:
        try:
            tags = requests.get(f"{self.url}/api/tags", timeout=2).json()
            return any(m.get("name", "").split(":")[0] == self.model.split(":")[0] for m in tags.get("models", []))
        except requests.RequestException:
            return False

    def warm(self) -> None:
        """Load the model into memory so the first real question is not slow."""
        try:
            requests.post(f"{self.url}/api/generate", json={"model": self.model, "prompt": "", "keep_alive": "30m"},
                          timeout=self.timeout)
        except requests.RequestException as exc:
            log.warning("LLM warm-up failed: %s", exc)

    def rewrite(self, utterance: str, attempts: int = 2) -> tuple[str, str]:
        """('command', 'set a timer for 20 minutes') or ('question', '').
        Unusable output (bad JSON, missing fields, wrong kind) is retried once, a little less deterministically;
        after that RewriteFailed is raised (the dialog then answers as chat). Connection problems raise as-is."""
        messages = [{"role": "system", "content": REWRITE_SYSTEM}]
        for q, a in REWRITE_EXAMPLES:
            messages += [{"role": "user", "content": q}, {"role": "assistant", "content": json.dumps(a)}]
        messages.append({"role": "user", "content": utterance})
        problem = ""
        for attempt in range(attempts):
            r = self._post("/api/chat", timeout=self.timeout, json={
                "model": self.model, "stream": False, "format": REWRITE_SCHEMA, "keep_alive": "30m", **no_think(self.model),
                "options": {"temperature": 0 if attempt == 0 else 0.3, "num_predict": 60}, "messages": messages})
            r.raise_for_status()
            try:
                data = json.loads(r.json()["message"]["content"])
                kind, command = data["kind"], str(data.get("command", "")).strip()
                if kind not in ("command", "question") or (kind == "command" and not command):
                    raise ValueError(f"unusable rewrite {data!r}")
                return kind, command
            except (ValueError, KeyError, TypeError) as exc:
                problem = str(exc)[:120]
                log.warning("rewrite attempt %d unusable: %s", attempt + 1, problem)
        raise RewriteFailed(problem)

    def has_model(self, model: str) -> bool:
        try:
            tags = requests.get(f"{self.url}/api/tags", timeout=3).json()
        except requests.RequestException:
            return False
        names = {m.get("name", "") for m in tags.get("models", [])}
        return model in names or f"{model}:latest" in names

    def chat_tools(self, messages: list[dict], tools: list[dict], model: str, timeout: float = 120) -> dict:
        """One agent step using Ollama's native tool calling. Returns the assistant message
        (with "tool_calls" when the model wants to use a tool)."""
        r = self._post("/api/chat", timeout=timeout, json={
            "model": model, "stream": False, "keep_alive": "30m", "messages": messages, "tools": tools, **no_think(model),
            "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 600}})
        r.raise_for_status()
        return r.json()["message"]

    def structured(self, system: str, prompt: str, schema: dict, model: str | None = None,
                   num_predict: int = 300, timeout: float = 60) -> dict:
        """A JSON answer that follows `schema` (Ollama structured output)."""
        r = self._post("/api/chat", timeout=timeout, json={
            "model": model or self.model, "stream": False, "format": schema, "keep_alive": "30m", **no_think(model or self.model),
            "options": {"temperature": 0, "num_predict": num_predict},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]})
        r.raise_for_status()
        return json.loads(r.json()["message"]["content"])

    def generate(self, system: str, prompt: str, num_predict: int = 800, model: str | None = None,
                 timeout: float = 180, temperature: float = 0.3) -> str:
        """One complete answer (for documents, code and summaries)."""
        r = self._post("/api/chat", timeout=timeout, json={
            "model": model or self.model, "stream": False, "keep_alive": "30m", **no_think(model or self.model),
            "options": {"temperature": temperature, "num_predict": num_predict, "num_ctx": 4096},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]})
        r.raise_for_status()
        return r.json()["message"]["content"].strip()

    def chat_stream(self, history: list[dict], user_name: str = "", now: datetime | None = None,
                    facts: list[str] | None = None, persona: str = "") -> Iterator[str]:
        """Yield the answer one sentence at a time."""
        system = chat_system_prompt(user_name, now or datetime.now(), facts, persona)
        messages = [{"role": "system", "content": system}] + history
        with self._post("/api/chat", stream=True, timeout=self.timeout, json={
                "model": self.model, "stream": True, "keep_alive": "30m", "messages": messages, **no_think(self.model),
                "options": {"temperature": 0.4, "num_predict": 220}}) as r:
            r.raise_for_status()
            buf = ""
            for line in r.iter_lines():
                if not line:
                    continue
                chunk = json.loads(line)
                buf += chunk.get("message", {}).get("content", "")
                parts = _SENTENCE_END.split(buf)
                for sentence in parts[:-1]:
                    s = clean_for_speech(sentence)
                    if s:
                        yield s
                buf = parts[-1]
                if chunk.get("done"):
                    break
            s = clean_for_speech(buf)
            if s:
                yield s
