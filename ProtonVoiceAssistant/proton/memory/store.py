"""Proton's long-term memory: facts about you, and a log of past conversations, in one local SQLite file
(%LOCALAPPDATA%\\Proton\\data\\memory.db). Never leaves the PC.

Recall is by meaning (bge-small embeddings, offline on the CPU): "when is Anu's birthday?" finds
"My sister Anu's birthday is in March" even though they share few words. If the embedding model can't
load, recall falls back to word overlap, so memory keeps working, just less cleverly.
"""
from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

log = logging.getLogger("proton.memory")

SCHEMA = """
CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY, text TEXT NOT NULL UNIQUE COLLATE NOCASE, source TEXT NOT NULL,
    created TEXT NOT NULL, updated TEXT NOT NULL, uses INTEGER NOT NULL DEFAULT 0, emb BLOB);
CREATE TABLE IF NOT EXISTS turns (
    id INTEGER PRIMARY KEY, ts TEXT NOT NULL, user TEXT NOT NULL, reply TEXT NOT NULL,
    kind TEXT NOT NULL, actions TEXT NOT NULL DEFAULT '', emb BLOB);
CREATE INDEX IF NOT EXISTS turns_ts ON turns(ts);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS shortcuts (
    phrase TEXT PRIMARY KEY, command TEXT NOT NULL, source TEXT NOT NULL,
    created TEXT NOT NULL, uses INTEGER NOT NULL DEFAULT 0);
"""
MAX_SHORTCUTS = 500
MAX_FACTS = 1000
DUPLICATE = 0.92        # this similar to an existing fact = the same fact
_STOP = set("a an the is are was were am i my me you your to of in on at for and or it this that what when "
            "who how do did does be with about from have has had will would can could".split())


class Embedder:
    """bge-small-en-v1.5 via fastembed (ONNX, CPU), loaded on first use. Vectors are unit length."""

    def __init__(self, models_dir: Path):
        self.models_dir = models_dir
        self._model = None
        self._lock = threading.Lock()
        self.failed = False

    def embed(self, texts: list[str]) -> np.ndarray | None:
        if self.failed or not texts:
            return None
        with self._lock:
            try:
                if self._model is None:
                    os.environ.setdefault("HF_HUB_OFFLINE", "1")     # use the local copy; never phone home
                    from fastembed import TextEmbedding
                    self._model = TextEmbedding("BAAI/bge-small-en-v1.5", cache_dir=str(self.models_dir), threads=2)
                return np.asarray(list(self._model.embed(texts)), dtype=np.float32)
            except Exception:
                log.exception("embedding model unavailable; memory falls back to word matching")
                self.failed = True
                return None


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9']+", text.lower()) if w not in _STOP and len(w) > 1}


def _overlap(a: str, b: str) -> float:
    wa, wb = _words(a), _words(b)
    return len(wa & wb) / max(1, min(len(wa), len(wb))) if wa and wb else 0.0


class MemoryStore:
    def __init__(self, path: Path, embedder=None, retention_days: int = 90, now=datetime.now):
        self.path, self.embedder, self.retention_days, self.now = Path(path), embedder, retention_days, now
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with self._con() as con:
            con.executescript(SCHEMA)

    def _con(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path, timeout=10)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        return con

    def _vec(self, text: str) -> bytes | None:
        v = self.embedder.embed([text]) if self.embedder else None
        return v[0].tobytes() if v is not None else None

    def _ts(self) -> str:
        return self.now().isoformat(timespec="seconds")

    # ── pause ("don't remember this") ─────────────────────────────────────────

    @property
    def paused(self) -> bool:
        with self._con() as con:
            row = con.execute("SELECT value FROM meta WHERE key='paused'").fetchone()
        return bool(row and row["value"] == "1")

    def set_paused(self, paused: bool) -> None:
        with self._lock, self._con() as con:
            con.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('paused', ?)", ("1" if paused else "0",))

    # ── facts ─────────────────────────────────────────────────────────────────

    def add_fact(self, text: str, source: str = "told") -> tuple[int, bool]:
        """(id, True) if new; (id of the existing one, False) if it is already known (word for word or in meaning)."""
        text = re.sub(r"\s+", " ", text).strip().rstrip(".")
        with self._lock:
            same = self.similar_facts(text, k=1)
            if same and same[0][2] >= DUPLICATE:
                return same[0][0], False
            with self._con() as con:
                row = con.execute("SELECT id FROM facts WHERE text = ?", (text,)).fetchone()
                if row:
                    return row["id"], False
                ts = self._ts()
                cur = con.execute("INSERT INTO facts(text, source, created, updated, emb) VALUES(?,?,?,?,?)",
                                  (text, source, ts, ts, self._vec(text)))
                con.execute("DELETE FROM facts WHERE id IN (SELECT id FROM facts ORDER BY updated DESC LIMIT -1 OFFSET ?)",
                            (MAX_FACTS,))
                return cur.lastrowid, True

    def update_fact(self, fact_id: int, text: str) -> None:
        text = re.sub(r"\s+", " ", text).strip().rstrip(".")
        with self._lock, self._con() as con:
            con.execute("UPDATE OR REPLACE facts SET text=?, updated=?, emb=? WHERE id=?",
                        (text, self._ts(), self._vec(text), fact_id))

    def delete_fact(self, fact_id: int) -> None:
        with self._lock, self._con() as con:
            con.execute("DELETE FROM facts WHERE id=?", (fact_id,))

    def clear_facts(self) -> None:
        with self._lock, self._con() as con:
            con.execute("DELETE FROM facts")

    def facts(self, limit: int | None = None, source: str | None = None) -> list[sqlite3.Row]:
        q = "SELECT * FROM facts" + (" WHERE source=?" if source else "") + " ORDER BY updated DESC, id DESC"
        args = (source,) if source else ()
        if limit:
            q += f" LIMIT {int(limit)}"
        with self._con() as con:
            return con.execute(q, args).fetchall()

    def similar_facts(self, query: str, k: int = 8) -> list[tuple[int, str, float]]:
        """[(id, text, score)] most related to the query, best first."""
        rows = self.facts()
        if not rows:
            return []
        qv = self.embedder.embed([query]) if self.embedder else None
        scored = []
        for r in rows:
            if qv is not None and r["emb"] is not None:
                score = float(np.frombuffer(r["emb"], dtype=np.float32) @ qv[0])
            else:
                score = _overlap(query, r["text"])
            scored.append((r["id"], r["text"], score))
        return sorted(scored, key=lambda x: -x[2])[:k]

    def closeness(self, a: str, b: str) -> float:
        """How related two sentences are in meaning (0..1); word overlap if the embedding model is unavailable."""
        v = self.embedder.embed([a, b]) if self.embedder else None
        if v is None:
            return _overlap(a, b)
        return float(v[0] @ v[1])

    def relevant_facts(self, query: str, k: int = 8, min_score: float = 0.55) -> list[str]:
        """Facts worth showing the model for this request (always includes the newest few)."""
        hits = [t for _, t, s in self.similar_facts(query, k) if s >= (min_score if self.embedder and not
                                                                         getattr(self.embedder, "failed", False) else 0.34)]
        newest = [r["text"] for r in self.facts(limit=3)]
        out = list(dict.fromkeys(hits + newest))
        if out:
            with self._lock, self._con() as con:
                con.executemany("UPDATE facts SET uses = uses + 1 WHERE text = ?", [(t,) for t in hits])
        return out

    # ── shortcuts: "when I say X I mean Y", learned or taught ──────────────────

    def add_shortcut(self, phrase: str, command: str, source: str) -> None:
        """phrase and command are normalized text. source: 'learned' (the AI worked it out and it ran),
        'corrected' ("no, I meant ..."), or 'taught' ("when I say X, I mean Y")."""
        if self.paused or not phrase or not command or phrase == command:
            return
        with self._lock, self._con() as con:
            con.execute("INSERT OR REPLACE INTO shortcuts(phrase, command, source, created, uses) VALUES(?,?,?,?,0)",
                        (phrase, command, source, self._ts()))
            con.execute("DELETE FROM shortcuts WHERE phrase IN (SELECT phrase FROM shortcuts ORDER BY created DESC "
                        "LIMIT -1 OFFSET ?)", (MAX_SHORTCUTS,))

    def shortcut(self, phrase: str) -> str | None:
        with self._lock, self._con() as con:
            row = con.execute("SELECT command FROM shortcuts WHERE phrase = ?", (phrase,)).fetchone()
            if row:
                con.execute("UPDATE shortcuts SET uses = uses + 1 WHERE phrase = ?", (phrase,))
        return row["command"] if row else None

    def shortcuts(self) -> list[sqlite3.Row]:
        with self._con() as con:
            return con.execute("SELECT * FROM shortcuts ORDER BY created DESC").fetchall()

    def delete_shortcut(self, phrase: str) -> str | None:
        """Remove the shortcut whose phrase best matches; returns its phrase."""
        rows = self.shortcuts()
        if not rows:
            return None
        best = max(rows, key=lambda r: _overlap(phrase, r["phrase"]) + (1 if r["phrase"] == phrase else 0))
        if _overlap(phrase, best["phrase"]) < 0.5 and best["phrase"] != phrase:
            return None
        with self._lock, self._con() as con:
            con.execute("DELETE FROM shortcuts WHERE phrase = ?", (best["phrase"],))
        return best["phrase"]

    # ── conversation log ──────────────────────────────────────────────────────

    def log_turn(self, user: str, reply: str, kind: str, actions: str = "") -> None:
        if self.paused or not user.strip():
            return
        text = f"{user}\n{reply}"
        with self._lock, self._con() as con:
            con.execute("INSERT INTO turns(ts, user, reply, kind, actions, emb) VALUES(?,?,?,?,?,?)",
                        (self._ts(), user.strip(), reply.strip(), kind, actions, self._vec(text[:1000])))

    def turns(self, since: datetime | None = None, until: datetime | None = None, limit: int = 50) -> list[sqlite3.Row]:
        q, args = "SELECT * FROM turns WHERE 1=1", []
        if since:
            q += " AND ts >= ?"; args.append(since.isoformat(timespec="seconds"))
        if until:
            q += " AND ts < ?"; args.append(until.isoformat(timespec="seconds"))
        q += f" ORDER BY ts DESC, id DESC LIMIT {int(limit)}"
        with self._con() as con:
            return con.execute(q, args).fetchall()

    def search_turns(self, query: str, since=None, until=None, k: int = 5, min_score: float = 0.5) -> list[sqlite3.Row]:
        rows = self.turns(since, until, limit=2000)
        if not query.strip():
            return rows[:k]
        qv = self.embedder.embed([query]) if self.embedder else None
        scored = []
        for r in rows:
            if qv is not None and r["emb"] is not None:
                score = float(np.frombuffer(r["emb"], dtype=np.float32) @ qv[0])
                threshold = min_score
            else:
                score, threshold = _overlap(query, r["user"] + " " + r["reply"]), 0.3
            if score >= threshold:
                scored.append((score, r))
        return [r for _, r in sorted(scored, key=lambda x: -x[0])[:k]]

    def prune(self) -> int:
        """Delete conversations older than the retention period. Facts are kept until you forget them."""
        cutoff = (self.now() - timedelta(days=self.retention_days)).isoformat(timespec="seconds")
        with self._lock, self._con() as con:
            return con.execute("DELETE FROM turns WHERE ts < ?", (cutoff,)).rowcount

    def import_json_facts(self, path: Path) -> int:
        """One-time move of facts from the older memory.json."""
        if not path.exists():
            return 0
        try:
            facts = json.loads(path.read_text(encoding="utf-8")).get("facts", [])
        except (OSError, json.JSONDecodeError):
            return 0
        n = sum(1 for f in facts if self.add_fact(f, "told")[1])
        path.replace(path.with_suffix(".imported.json"))
        return n
