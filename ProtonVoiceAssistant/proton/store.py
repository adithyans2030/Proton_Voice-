"""Tiny JSON-file store with atomic writes (a crash mid-write never leaves a half-written file)."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any


class JsonStore:
    def __init__(self, path: Path, default: Any):
        self.path = Path(path)
        self._default = default
        self._lock = threading.RLock()

    def load(self) -> Any:
        with self._lock:
            try:
                return json.loads(self.path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                return json.loads(json.dumps(self._default))
            except json.JSONDecodeError:
                # keep the damaged file for inspection rather than silently overwriting it
                self.path.replace(self.path.with_suffix(".corrupt.json"))
                return json.loads(json.dumps(self._default))

    def save(self, data: Any) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)

    def update(self, fn):
        """Load, let fn mutate/return the data, save. Returns fn's result."""
        with self._lock:
            data = self.load()
            result = fn(data)
            self.save(data)
            return result
