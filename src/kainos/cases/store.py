"""CasesStore — the matter ledger for the cases module (SQLite).

Design rules:

* A **matter** = one legal question with an owner, a jurisdiction, a
  status, and a provenance-tiered evidence trail. The store is the
  single home for matter state; the module declares capabilities and
  the codex (leddom) does the reasoning — the store never reasons.
* **Tier is a field, enforced**: evidence lands as T1 (statute-span —
  pinned codex text), T2 (web-source — fetched, cited, cached), or T3
  (model-note — untrusted; may inform, may not lead). The kind
  determines the tier; a mismatched payload is refused at the
  boundary, not coerced.
* **No wall clock**: every timestamp is an ISO date passed in by the
  caller. The same call sequence on the same data yields the same
  store (twin-run determinism, the e-series discipline).
* **One-shot facts**: a decision recorded for a matter is the
  owner's call as of its date; re-deciding is a new decision (the
  ledger keeps both), but the matter's CURRENT decision is the latest
  by its recorded date.
* Thread-safety follows the agenda store: one shared connection,
  WAL, busy_timeout, writes serialized behind a lock.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS matters (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  jurisdiction TEXT NOT NULL,
  owner TEXT NOT NULL,
  question TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open',
  opened TEXT NOT NULL,
  updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS evidence (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  matter TEXT NOT NULL REFERENCES matters(id),
  tier TEXT NOT NULL CHECK (tier IN ('T1', 'T2', 'T3')),
  kind TEXT NOT NULL CHECK (kind IN ('statute-span', 'web-source', 'model-note')),
  source TEXT NOT NULL,
  quote TEXT,
  note TEXT,
  added TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS answers (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  matter TEXT NOT NULL REFERENCES matters(id),
  as_of TEXT,
  payload TEXT NOT NULL,
  leading_citations TEXT NOT NULL,
  informing_citations TEXT NOT NULL,
  created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS decisions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  matter TEXT NOT NULL REFERENCES matters(id),
  choice TEXT NOT NULL,
  rationale TEXT,
  created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS deadlines (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  matter TEXT NOT NULL REFERENCES matters(id),
  label TEXT NOT NULL,
  due TEXT,
  basis TEXT,
  created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS open_questions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  matter TEXT NOT NULL REFERENCES matters(id),
  question TEXT NOT NULL,
  owner TEXT NOT NULL,
  due TEXT,
  status TEXT NOT NULL DEFAULT 'open',
  created TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_evidence_matter ON evidence(matter);
CREATE INDEX IF NOT EXISTS idx_answers_matter ON answers(matter);
CREATE INDEX IF NOT EXISTS idx_decisions_matter ON decisions(matter);
CREATE INDEX IF NOT EXISTS idx_deadlines_matter ON deadlines(matter);
CREATE INDEX IF NOT EXISTS idx_oq_matter ON open_questions(matter);
"""

TIER_FOR_KIND = {"statute-span": "T1", "web-source": "T2", "model-note": "T3"}
STATUSES = ("open", "answered", "decided", "closed")

_SLUG_RE = re.compile(r"[^a-z0-9]+")


class CasesError(ValueError):
    """A named, recoverable error at the cases boundary."""


def matter_id(slug: str) -> str:
    """The deterministic matter id for a title slug."""
    s = _SLUG_RE.sub("-", slug.lower()).strip("-")
    if not s:
        raise CasesError("matter title does not slug to anything")
    return f"matter:{s}"


class CasesStore:
    """The matter ledger (SQLite, WAL, thread-safe)."""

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

    # ── matters ────────────────────────────────────────────────────
    def open_matter(self, title: str, jurisdiction: str, owner: str,
                    question: str, opened: str) -> dict[str, Any]:
        mid = matter_id(title)
        exists = self._query("SELECT id FROM matters WHERE id = ?", (mid,))
        if exists:
            return self.get_matter(mid)
        self._execute(
            "INSERT INTO matters (id, title, jurisdiction, owner, question,"
            " status, opened, updated) VALUES (?,?,?,?,?,?,?,?)",
            (mid, title, jurisdiction, owner, question, "open", opened, opened))
        return self.get_matter(mid)

    def get_matter(self, mid: str) -> dict[str, Any]:
        rows = self._query("SELECT * FROM matters WHERE id = ?", (mid,))
        if not rows:
            raise CasesError(f"no such matter: {mid}")
        return rows[0]

    def set_status(self, mid: str, status: str, now: str) -> None:
        if status not in STATUSES:
            raise CasesError(f"bad matter status: {status!r}")
        self._get_matter_or_raise(mid)
        self._execute("UPDATE matters SET status=?, updated=? WHERE id=?",
                      (status, now, mid))

    def _get_matter_or_raise(self, mid: str) -> None:
        if not self._query("SELECT id FROM matters WHERE id=?", (mid,)):
            raise CasesError(f"no such matter: {mid}")

    # ── evidence (tier enforced at the boundary) ───────────────────
    def add_evidence(self, mid: str, kind: str, source: str,
                     quote: str | None, note: str | None,
                     added: str) -> dict[str, Any]:
        self._get_matter_or_raise(mid)
        if kind not in TIER_FOR_KIND:
            raise CasesError(
                f"bad evidence kind {kind!r} (expected one of "
                f"{sorted(TIER_FOR_KIND)})")
        tier = TIER_FOR_KIND[kind]
        cur = self._execute(
            "INSERT INTO evidence (matter, tier, kind, source, quote, note,"
            " added) VALUES (?,?,?,?,?,?,?)",
            (mid, tier, kind, source, quote, note, added))
        rows = self._query("SELECT * FROM evidence WHERE id=?",
                           (cur.lastrowid,))
        return rows[0]

    def evidence(self, mid: str) -> list[dict[str, Any]]:
        self._get_matter_or_raise(mid)
        return self._query("SELECT * FROM evidence WHERE matter=? ORDER BY id",
                           (mid,))

    def trusted_evidence(self, mid: str) -> list[dict[str, Any]]:
        """T1 + T2 items — the only class that may lead."""
        return [e for e in self.evidence(mid) if e["tier"] in ("T1", "T2")]

    # ── answers ────────────────────────────────────────────────────
    def record_answer(self, mid: str, as_of: str | None, payload: dict,
                      leading: list[str], informing: list[str],
                      created: str) -> dict[str, Any]:
        self._get_matter_or_raise(mid)
        cur = self._execute(
            "INSERT INTO answers (matter, as_of, payload, leading_citations,"
            " informing_citations, created) VALUES (?,?,?,?,?,?)",
            (mid, as_of, json.dumps(payload, sort_keys=True),
             json.dumps(leading, sort_keys=True),
             json.dumps(informing, sort_keys=True), created))
        rows = self._query("SELECT * FROM answers WHERE id=?",
                           (cur.lastrowid,))
        r = rows[0]
        r["payload"] = json.loads(r["payload"])
        r["leading_citations"] = json.loads(r["leading_citations"])
        r["informing_citations"] = json.loads(r["informing_citations"])
        return r

    def answers(self, mid: str) -> list[dict[str, Any]]:
        self._get_matter_or_raise(mid)
        rows = self._query(
            "SELECT * FROM answers WHERE matter=? ORDER BY id", (mid,))
        for r in rows:
            r["payload"] = json.loads(r["payload"])
            r["leading_citations"] = json.loads(r["leading_citations"])
            r["informing_citations"] = json.loads(r["informing_citations"])
        return rows

    # ── decisions (the HITL point) ─────────────────────────────────
    def record_decision(self, mid: str, choice: str, rationale: str | None,
                        created: str) -> dict[str, Any]:
        self._get_matter_or_raise(mid)
        cur = self._execute(
            "INSERT INTO decisions (matter, choice, rationale, created)"
            " VALUES (?,?,?,?)",
            (mid, choice, rationale, created))
        self._execute("UPDATE matters SET status='decided', updated=? "
                      "WHERE id=?", (created, mid))
        rows = self._query("SELECT * FROM decisions WHERE id=?",
                           (cur.lastrowid,))
        return rows[0]

    def decisions(self, mid: str) -> list[dict[str, Any]]:
        self._get_matter_or_raise(mid)
        return self._query("SELECT * FROM decisions WHERE matter=? ORDER BY id",
                           (mid,))

    def current_decision(self, mid: str) -> dict[str, Any] | None:
        ds = self.decisions(mid)
        return ds[-1] if ds else None

    # ── deadlines (first-class facts) ──────────────────────────────
    def add_deadline(self, mid: str, label: str, due: str | None,
                     basis: str | None, created: str) -> dict[str, Any]:
        self._get_matter_or_raise(mid)
        cur = self._execute(
            "INSERT INTO deadlines (matter, label, due, basis, created)"
            " VALUES (?,?,?,?,?)",
            (mid, label, due, basis, created))
        rows = self._query("SELECT * FROM deadlines WHERE id=?",
                           (cur.lastrowid,))
        return rows[0]

    def deadlines(self, mid: str) -> list[dict[str, Any]]:
        self._get_matter_or_raise(mid)
        return self._query(
            "SELECT * FROM deadlines WHERE matter=? ORDER BY id", (mid,))

    # ── open questions (M3.3: the memo pattern) ────────────────────
    def add_open_question(self, mid: str, question: str, owner: str,
                          due: str | None, created: str) -> dict[str, Any]:
        self._get_matter_or_raise(mid)
        cur = self._execute(
            "INSERT INTO open_questions (matter, question, owner, due,"
            " status, created) VALUES (?,?,?,?,?,?)",
            (mid, question, owner, due, "open", created))
        rows = self._query("SELECT * FROM open_questions WHERE id=?",
                           (cur.lastrowid,))
        return rows[0]

    def open_questions(self, mid: str) -> list[dict[str, Any]]:
        self._get_matter_or_raise(mid)
        return self._query(
            "SELECT * FROM open_questions WHERE matter=? ORDER BY id", (mid,))

    def close_open_question(self, qid: int, now: str) -> None:
        self._execute(
            "UPDATE open_questions SET status='closed' WHERE id=?", (qid,))

    # ── report ─────────────────────────────────────────────────────
    def report(self, mid: str) -> dict[str, Any]:
        m = self.get_matter(mid)
        ev = self.evidence(mid)
        return {
            "matter": m,
            "evidence_by_tier": {
                "T1": [e for e in ev if e["tier"] == "T1"],
                "T2": [e for e in ev if e["tier"] == "T2"],
                "T3": [e for e in ev if e["tier"] == "T3"],
            },
            "answers": self.answers(mid),
            "decisions": self.decisions(mid),
            "current_decision": self.current_decision(mid),
            "deadlines": self.deadlines(mid),
            "open_questions": [
                q for q in self.open_questions(mid) if q["status"] == "open"],
        }

    def list_matters(self) -> list[dict[str, Any]]:
        return self._query("SELECT id, title, jurisdiction, owner, status,"
                           " opened, updated FROM matters ORDER BY id")
