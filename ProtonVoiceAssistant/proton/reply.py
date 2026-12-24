"""What a skill hands back to the dialog manager."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterator


@dataclass
class Pending:
    """Something Proton asked and is waiting to hear back about (so the mic reopens without the wake word)."""
    kind: str                                   # "confirm" (yes/no) or "slot" (any answer)
    prompt: str
    on_yes: Callable[[], "Reply"] | None = None
    on_no: str = "Okay, I won't."
    fill: Callable[[str, str], "Reply"] | None = None  # (raw text, normalized text) -> Reply
    retries: int = 1


@dataclass
class Reply:
    text: str = ""
    sentences: Iterator[str] | None = None      # streamed answer (spoken as it arrives)
    pending: Pending | None = None
    action: str | None = None                   # "sleep" (mic off) | "stop" (silence speech and alarms)
                                                # | "console" / "compact" (switch the robot window's view)
                                                # | "hologram" / "hologram_off" (the orb: full screen / small)
                                                # | "holo.<in, out, spin, reset, gestures_on, ...>"
    kind: str = "skill"                         # "chat" when the LLM answered

    @property
    def expects_answer(self) -> bool:
        return self.pending is not None


def ask(prompt: str, fill: Callable[[str, str], Reply]) -> Reply:
    return Reply(prompt, pending=Pending("slot", prompt, fill=fill))


def confirm(prompt: str, on_yes: Callable[[], Reply], on_no: str = "Okay, I won't.") -> Reply:
    return Reply(prompt, pending=Pending("confirm", prompt, on_yes=on_yes, on_no=on_no))
