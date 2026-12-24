"""Skill registry and the services every skill can use."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

from proton.config import Settings
from proton.nlu.rules import Intent
from proton.reply import Reply
from proton.scheduler import Scheduler
from proton.store import JsonStore

log = logging.getLogger("proton.skills")

REGISTRY: dict[str, Callable[["Skills", Intent], Reply]] = {}


def skill(*names: str):
    def register(fn):
        for n in names:
            REGISTRY[n] = fn
        return fn
    return register


@dataclass
class Skills:
    settings: Settings
    scheduler: Scheduler
    pc: object                      # proton.windows.WindowsPC (or a fake in tests)
    net: object                     # proton.skills.web.Net (or a fake in tests)
    now: Callable[[], datetime] = datetime.now
    mail: object | None = None      # proton.skills.email.Mail
    llm: object | None = None       # proton.llm.LLM, for skills that write (documents, code, summaries)
    memory: object | None = None    # proton.memory.store.MemoryStore (facts + conversation history)
    learner: object | None = None   # proton.memory.learner.Learner
    browser: object | None = None   # proton.browser.Browser, made when first used
    stores: dict[str, JsonStore] = field(default_factory=dict)
    state: dict = field(default_factory=dict)   # short-term memory: last answer, last code file, last alarm

    def store(self, name: str, default) -> JsonStore:
        if name not in self.stores:
            self.stores[name] = JsonStore(self.settings.data_dir / f"{name}.json", default)
        return self.stores[name]

    def run(self, intent: Intent) -> Reply:
        handler = REGISTRY.get(intent.name)
        if handler is None:
            return Reply("I know what you mean, but I can't do that yet.")
        try:
            return handler(self, intent)
        except Exception:
            log.exception("skill %s failed", intent.name)
            return Reply("Sorry, something went wrong while doing that. It's in the log.")


def load_all() -> None:
    """Import every skill module so their @skill handlers register."""
    from proton.skills import (browse, calc, calendar, camera, core, email, home, lists, memory, narrate, pc, routines,  # noqa: F401
                               screen, system, timers, web, writing)
