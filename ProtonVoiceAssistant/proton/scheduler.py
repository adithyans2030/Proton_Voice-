"""Timers, alarms and reminders that survive restarts.

Items are saved to schedule.json. A background thread fires each one when it is due by calling
``on_due(item)``. Items that came due while Proton was not running are handed to ``on_missed``
at start-up (reminders are still worth hearing; an alarm from three hours ago is not worth ringing).
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

from proton.store import JsonStore

log = logging.getLogger("proton.scheduler")
LATE_GRACE_SECONDS = 120  # due less than this long ago at start-up: still fire it normally


@dataclass
class Item:
    id: str
    kind: str          # timer | alarm | reminder
    due: float         # epoch seconds
    label: str = ""    # timer label, or reminder text
    created: float = 0.0
    duration: float = 0.0  # timers only: original length in seconds


class Scheduler:
    def __init__(self, path: Path, on_due: Callable[[Item], None], on_missed: Callable[[list[Item]], None] | None = None,
                 clock: Callable[[], float] = time.time):
        self._store = JsonStore(path, {"items": []})
        self._on_due, self._on_missed, self._clock = on_due, on_missed, clock
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ── CRUD ──────────────────────────────────────────────────────────────────

    def _items(self) -> list[Item]:
        return [Item(**d) for d in self._store.load()["items"]]

    def _save(self, items: list[Item]) -> None:
        self._store.save({"items": [asdict(i) for i in sorted(items, key=lambda i: i.due)]})

    def add(self, kind: str, due: float, label: str = "", duration: float = 0.0) -> Item:
        with self._lock:
            item = Item(id=uuid.uuid4().hex[:8], kind=kind, due=due, label=label or "", created=self._clock(),
                        duration=duration)
            items = self._items()
            items.append(item)
            self._save(items)
        self._wake.set()
        return item

    def list(self, kind: str | None = None) -> list[Item]:
        with self._lock:
            return [i for i in sorted(self._items(), key=lambda i: i.due) if kind is None or i.kind == kind]

    def remove(self, ids: list[str]) -> int:
        with self._lock:
            items = self._items()
            keep = [i for i in items if i.id not in set(ids)]
            self._save(keep)
            return len(items) - len(keep)

    # ── Firing ────────────────────────────────────────────────────────────────

    def start(self) -> None:
        self.check_missed()
        self._thread = threading.Thread(target=self._run, name="scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def check_missed(self) -> None:
        now = self._clock()
        missed = [i for i in self.list() if i.due < now - LATE_GRACE_SECONDS]
        if missed:
            self.remove([i.id for i in missed])
            log.info("%d item(s) came due while Proton was off", len(missed))
            if self._on_missed:
                self._on_missed(missed)

    def tick(self) -> float:
        """Fire everything that is due. Returns seconds until the next item (capped at 1 s)."""
        now = self._clock()
        with self._lock:
            due = [i for i in self._items() if i.due <= now]
            if due:
                self.remove([i.id for i in due])
            upcoming = [i.due for i in self._items()]
        for item in due:
            try:
                self._on_due(item)
            except Exception:
                log.exception("on_due failed for %s", item)
        return max(0.05, min(1.0, (min(upcoming) - now) if upcoming else 1.0))

    def _run(self) -> None:
        while not self._stop.is_set():
            wait = self.tick()
            self._wake.wait(wait)
            self._wake.clear()
