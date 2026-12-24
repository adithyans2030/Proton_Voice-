"""Turn copied text into an audio file with CosyVoice (github.com/QwenAudio/CosyVoice, Apache-2.0).

CosyVoice is not Nebula's speaking voice: on this laptop it needs about 9 s before the first word (Piper: under
half a second) and a minute to load. For a file you listen to later that doesn't matter. It is optional
(scripts/setup_cosyvoice.ps1, about 8 GB) and runs in an environment and process of its own.
"""
from __future__ import annotations

import logging
import subprocess
import threading
from pathlib import Path

from proton.reply import Reply
from proton.skills.base import skill

log = logging.getLogger("proton.skills.narrate")
WORKER = Path(__file__).resolve().parents[2] / "scripts" / "cosyvoice_worker.py"
VOICE = "英文男"            # its built-in English male voice ("英文女" is the female one)
MAX_CHARS = 5000            # about six minutes of speech, which takes roughly 20 minutes to make


NEEDS_MB = 3000            # it uses a little over 2 GB; with less free, the whole PC crawls


def free_memory_mb() -> int:
    import psutil
    return psutil.virtual_memory().available // 10**6


def command(home: Path, out: Path) -> list[str] | None:
    python = home / "cosyvoice" / "venv" / "Scripts" / "python.exe"
    repo, model = home / "repos" / "CosyVoice", home / "cosyvoice" / "CosyVoice-300M-SFT"
    if not (python.exists() and repo.exists() and (model / "llm.pt").exists()):
        return None
    return [str(python), "-W", "ignore", str(WORKER), str(repo), str(model), str(out), VOICE]


def _make(s, args: list[str], text: str, out: Path) -> None:
    try:
        done = subprocess.run(args, input=text.encode("utf-8"), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                              timeout=3600, creationflags=getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
                              | getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if done.returncode == 0 and out.exists():
            log.info("narration ready: %s", out)
            s.pc.open_file(out)
        else:
            log.error("narration failed: %s", done.stderr.decode("utf-8", "replace")[-1500:])
    except Exception:
        log.exception("narration failed")
    finally:
        s.state.pop("narrating", None)


@skill("narrate.clipboard")
def narrate(s, intent):
    if s.state.get("narrating"):
        return Reply("I'm still working on the last recording.")
    text = (s.pc.clipboard() or "").strip()
    if not text:
        return Reply("Copy some text first, then ask me again.")
    from proton.skills.writing import _folder, _unique
    out = _unique(_folder(s, "Recordings"), "recording", ".wav")
    args = command(s.settings.home, out)
    if args is None:
        return Reply("My recording voice isn't installed. Run the CosyVoice setup script first.")
    if free_memory_mb() < NEEDS_MB:
        return Reply("There isn't enough free memory for that right now. Close some programs, such as the browser, "
                     "and ask me again.")
    s.state["narrating"] = True
    threading.Thread(target=_make, args=(s, args, text[:MAX_CHARS], out), name="narrate", daemon=True).start()
    cut = " It's long, so I'll record only the first part." if len(text) > MAX_CHARS else ""
    minutes = max(1, round((60 + 3 * min(len(text), MAX_CHARS) / 14) / 60))
    return Reply(f"I'm making the recording.{cut} It will take about {minutes} minute{'s' if minutes > 1 else ''}, "
                 "and I'll open it when it's ready.")
