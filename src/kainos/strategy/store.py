"""StrategyStore — the argument-strategy board (M3.6).

A **strategy card** is the owner's declared argument move — the kind
that "appeals to common, jury-sensitive issues that transcend legal
doctrine" — a versioned artifact on its OWN board, separate from the
doctrine board (the codex), never merged with it.

The learning loop is the platform's own promotion discipline applied
to rhetoric:

* ``proposed``   — a model proposal (untrusted ingest; the bridge LLM
  may propose, the owner decides — a proposal never leads);
* ``hypothesis`` — declared by the owner, unused;
* ``tested``     — at least one outcome recorded;
* ``promoted``   — only by explicit owner promotion, which requires a
  recorded WIN (promotion without logged evidence is refused);
* ``backfired``  — a recorded backfire (escalated fees, triggered a
  counterclaim): learned AGAINST, which is what makes the learning
  honest instead of sycophantic.

Outcomes are ledgered forever (used_when, against, result) — the
evidence a promotion stands on. No wall clock: every date is the
caller's as_of.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS strategies (
  id TEXT PRIMARY KEY,
  situation_class TEXT NOT NULL,
  move TEXT NOT NULL,
  principle_tags TEXT NOT NULL,
  doctrine_refs TEXT NOT NULL,
  target_tribunal TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'hypothesis',
  source TEXT NOT NULL DEFAULT 'owner',
  declared TEXT NOT NULL,
  updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS outcomes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  strategy TEXT NOT NULL REFERENCES strategies(id),
  used_when TEXT NOT NULL,
  against TEXT NOT NULL,
  result TEXT NOT NULL CHECK (result IN
    ('win', 'loss', 'backfire', 'inconclusive')),
  note TEXT,
  recorded TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_outcomes_strategy ON outcomes(strategy);
"""

_STATUSES = ("proposed", "hypothesis", "tested", "promoted", "backfired")
_RESULTS = ("win", "loss", "backfire", "inconclusive")
_SLUG_RE = re.compile(r"[^a-z0-9]+")


class StrategyError(ValueError):
    """A named, recoverable error at the strategy boundary."""


def strategy_id(situation_class: str, move: str,
                explicit: str | None = None) -> str:
    if explicit:
        return explicit if explicit.startswith("strategy:") \
            else f"strategy:{explicit}"
    s = _SLUG_RE.sub("-", (situation_class + "|" + move).lower()).strip("-")
    if not s:
        raise StrategyError("strategy id does not slug to anything")
    return f"strategy:{s[:80]}"


class StrategyStore:
    """The strategy-card ledger (SQLite, WAL, thread-safe)."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(self.path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA busy_timeout=5000")
        self._db.executescript(_SCHEMA)
        self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._db.execute(sql, params)
            self._db.commit()
            return cur

    def _query(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    # ── cards ──────────────────────────────────────────────────────
    def add_strategy(self, situation_class: str, move: str,
                     principle_tags: list[str], doctrine_refs: list[str],
                     target_tribunal: str, source: str,
                     declared: str, explicit_id: str | None = None,
                     status: str = "hypothesis") -> dict[str, Any]:
        if status not in _STATUSES:
            raise StrategyError(f"bad status: {status!r}")
        sid = strategy_id(situation_class, move, explicit_id)
        exists = self._query("SELECT id FROM strategies WHERE id=?", (sid,))
        if exists:
            raise StrategyError(f"strategy already exists: {sid}")
        self._execute(
            "INSERT INTO strategies (id, situation_class, move, "
            "principle_tags, doctrine_refs, target_tribunal, status,"
            " source, declared, updated) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (sid, situation_class, move, json.dumps(principle_tags),
             json.dumps(doctrine_refs), target_tribunal, status, source,
             declared, declared))
        return self.get_strategy(sid)

    def get_strategy(self, sid: str) -> dict[str, Any]:
        rows = self._query("SELECT * FROM strategies WHERE id=?", (sid,))
        if not rows:
            raise StrategyError(f"no such strategy: {sid}")
        r = rows[0]
        r["principle_tags"] = json.loads(r["principle_tags"])
        r["doctrine_refs"] = json.loads(r["doctrine_refs"])
        return r

    def _get_or_raise(self, sid: str) -> dict[str, Any]:
        rows = self._query("SELECT * FROM strategies WHERE id=?", (sid,))
        if not rows:
            raise StrategyError(f"no such strategy: {sid}")
        return rows[0]

    def set_status(self, sid: str, status: str, now: str) -> dict[str, Any]:
        if status not in _STATUSES:
            raise StrategyError(f"bad status: {status!r}")
        self._get_or_raise(sid)
        self._execute("UPDATE strategies SET status=?, updated=? WHERE id=?",
                      (status, now, sid))
        return self.get_strategy(sid)

    def list_strategies(self) -> list[dict[str, Any]]:
        rows = self._query(
            "SELECT id, situation_class, move, target_tribunal, status,"
            " source, declared FROM strategies ORDER BY id")
        return rows

    # ── outcomes (the promotion evidence) ──────────────────────────
    def record_outcome(self, sid: str, used_when: str, against: str,
                       result: str, note: str | None,
                       recorded: str) -> dict[str, Any]:
        if result not in _RESULTS:
            raise StrategyError(f"bad result: {result!r}")
        card = self._get_or_raise(sid)
        cur = self._execute(
            "INSERT INTO outcomes (strategy, used_when, against, result,"
            " note, recorded) VALUES (?,?,?,?,?,?)",
            (sid, used_when, against, result, note, recorded))
        # the status transition the outcome earns, by itself:
        status = card["status"]
        if result == "backfire":
            status = "backfired"  # learned against
        elif status in ("proposed", "hypothesis"):
            status = "tested"
        # promotion is NEVER automatic — a win makes it available,
        # the owner's promote call makes it real (evidence required)
        self._execute("UPDATE strategies SET status=?, updated=? WHERE id=?",
                      (status, recorded, sid))
        rows = self._query("SELECT * FROM outcomes WHERE id=?",
                           (cur.lastrowid,))
        return rows[0]

    def outcomes(self, sid: str) -> list[dict[str, Any]]:
        self._get_or_raise(sid)
        return self._query("SELECT * FROM outcomes WHERE strategy=? "
                           "ORDER BY id", (sid,))

    def card(self, sid: str) -> dict[str, Any]:
        """The full card — doctrine and strategy NEVER conflated:
        doctrine_refs are the codex citations the move leans on (T1,
        verified there); the move itself is the owner's rhetoric,
        proven by outcomes. The card labels which is which."""
        c = self.get_strategy(sid)
        return {
            "card": c,
            "outcomes": self.outcomes(sid),
            "doctrine": {
                "board": "codex (leddom) — T1, span-locked",
                "refs": c["doctrine_refs"],
            },
            "strategy": {
                "board": "strategy (this module) — owner-proven by "
                         "outcomes",
                "move": c["move"],
            },
            "separation": "doctrine says what the law says; strategy "
                          "says what lands with humans — different "
                          "kinds of fact, never merged in an answer",
        }
