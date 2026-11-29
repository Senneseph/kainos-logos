"""SQLite store for ``kainos.agenda`` (ADR-0031) — the board of record.

The store is the record; Kanboard is a mirror. The events table is the
ledger: replaying it rebuilds the board identically, which is what makes
"it tracks what it is doing" verifiable instead of asserted.

Tables:
- ``projects``  — one row per world-tree node (manifest as canonical JSON)
- ``events``    — the append-only ledger (the ground truth)
- ``tasks``     — work items; ``reference`` is the stable cross-system id
- ``sync``      — reconciliation state for the Kanboard mirror, keyed on
  (mirror, kind, local_id) with a fingerprint so re-syncs are no-ops
"""

from __future__ import annotations

import functools
import json
import sqlite3
import threading
from datetime import UTC, datetime
from typing import Any

from kainos.agenda.model import AgendaEvent, Project, fingerprint

__all__ = ["AgendaStore"]

_DDL = """
CREATE TABLE IF NOT EXISTS projects (
  id TEXT PRIMARY KEY,
  source TEXT NOT NULL DEFAULT '',
  data TEXT NOT NULL,
  fingerprint TEXT NOT NULL,
  stale INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  project_id TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '{}',
  at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_project ON events(project_id, name);
CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id TEXT NOT NULL,
  reference TEXT UNIQUE,
  title TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open',
  source TEXT NOT NULL DEFAULT 'module',
  kb_id INTEGER,
  created TEXT NOT NULL,
  updated TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tasks_project ON tasks(project_id, status);
CREATE TABLE IF NOT EXISTS workflows (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id TEXT NOT NULL,
  title TEXT NOT NULL,
  stage TEXT NOT NULL,
  proposer TEXT NOT NULL,
  approver TEXT,
  detail TEXT NOT NULL DEFAULT '{}',
  created TEXT NOT NULL,
  updated TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wf_project ON workflows(project_id, stage);
CREATE TABLE IF NOT EXISTS change_requests (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  from_project TEXT NOT NULL,
  to_project TEXT NOT NULL,
  subject TEXT NOT NULL,
  body TEXT NOT NULL DEFAULT '',
  refs TEXT NOT NULL DEFAULT '[]',
  state TEXT NOT NULL DEFAULT 'filed',
  created TEXT NOT NULL,
  updated TEXT NOT NULL,
  decided_by TEXT,
  decision_note TEXT,
  resolution_ref TEXT,
  hitl_card_id INTEGER
);
CREATE INDEX IF NOT EXISTS idx_cr_state ON change_requests(state);
CREATE TABLE IF NOT EXISTS sync (
  mirror TEXT NOT NULL,
  kind TEXT NOT NULL,
  local_id TEXT NOT NULL,
  remote_id TEXT,
  fingerprint TEXT NOT NULL,
  PRIMARY KEY (mirror, kind, local_id)
);
CREATE TABLE IF NOT EXISTS hitl_cards (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id TEXT NOT NULL,
  what TEXT NOT NULL,
  options TEXT NOT NULL, -- JSON list
  context TEXT NOT NULL,
  card_class TEXT NOT NULL,
  key TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open',
  decision TEXT,
  decided_by TEXT,
  created TEXT NOT NULL,
  decided TEXT
);
CREATE INDEX IF NOT EXISTS idx_hitl_open ON hitl_cards(project_id, status);
CREATE TABLE IF NOT EXISTS activities (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id TEXT NOT NULL,
  task_ref TEXT NOT NULL,
  identity TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'running',
  started REAL NOT NULL,
  duration INTEGER NOT NULL,
  alerted INTEGER NOT NULL DEFAULT 0,
  window INTEGER NOT NULL DEFAULT 1,
  how TEXT
);
CREATE INDEX IF NOT EXISTS idx_act_status ON activities(status);
CREATE TABLE IF NOT EXISTS deadlines (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id TEXT NOT NULL,
  label TEXT NOT NULL,
  due REAL NOT NULL,
  effort_s INTEGER NOT NULL DEFAULT 3600,
  status TEXT NOT NULL DEFAULT 'open',
  created TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_dl_project ON deadlines(project_id, status);
"""


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write(fn):
    """Serialize mutations. The store is shared across the service's
    request threads and the tick thread (SQLite connection opened with
    check_same_thread=False), so every write holds the store lock;
    reads are left unguarded (WAL + short transactions keep them safe
    against committed state)."""

    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return fn(self, *args, **kwargs)

    return wrapper


def _canonical(d: dict[str, Any]) -> str:
    return json.dumps(d, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


class AgendaStore:
    """Durable board + ledger for the agenda module."""

    def __init__(self, path: str | None = None) -> None:
        self._lock = threading.RLock()
        self._db = sqlite3.connect(
            ":memory:" if path is None else path, check_same_thread=False
        )
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA busy_timeout=5000")
        with self._lock:
            self._db.executescript(_DDL)

    def close(self) -> None:
        self._db.close()

    # ------------------------------------------------------------- projects

    @_write
    def upsert_project(self, p: Project, source: str = "") -> str:
        """Insert or update a project; returns the event name emitted
        (``project_registered`` | ``project_updated`` | re-activation).
        No event on no-op (the idempotency contract). ``source`` tags the
        scan that saw the project (staleness is per-source)."""
        fp = fingerprint(p)
        row = self._db.execute(
            "SELECT data, fingerprint, stale FROM projects WHERE id = ?", (p.id,)
        ).fetchone()
        if row is None:
            self._db.execute(
                "INSERT INTO projects (id, source, data, fingerprint, stale) VALUES (?, ?, ?, ?, 0)",
                (p.id, source, _canonical(p.to_dict()), fp),
            )
            self._event("project_registered", p.id, {"fingerprint": fp, "source": source})
            self._db.commit()
            return "project_registered"
        if row["stale"]:
            self._db.execute(
                "UPDATE projects SET data = ?, fingerprint = ?, stale = 0 WHERE id = ?",
                (_canonical(p.to_dict()), fp, p.id),
            )
            self._event("project_registered", p.id, {"reactivated": True, "fingerprint": fp})
            self._db.commit()
            return "project_registered"
        if row["fingerprint"] == fp:
            # Fingerprint unchanged (no scan noise, no event — the
            # idempotency contract) — but the data may still have drifted:
            # a manifest-only edit (goals/constraints/identities) does not
            # change the scan-relevant fingerprint. Converge the data
            # silently; the ledger stays quiet.
            new = _canonical(p.to_dict())
            if new != row["data"]:
                self._db.execute("UPDATE projects SET data = ? WHERE id = ?", (new, p.id))
                self._db.commit()
            return ""
        self._db.execute(
            "UPDATE projects SET data = ?, fingerprint = ? WHERE id = ?", (_canonical(p.to_dict()), fp, p.id)
        )
        detail = {"changed": _diff_fields(row, p)}
        self._event("project_updated", p.id, detail)
        self._db.commit()
        return "project_updated"

    def get_project(self, project_id: str) -> Project | None:
        row = self._db.execute("SELECT data FROM projects WHERE id = ?", (project_id,)).fetchone()
        return Project.from_dict(json.loads(row["data"])) if row else None

    def list_projects(self, include_stale: bool = True) -> list[Project]:
        rows = self._db.execute(
            "SELECT data, stale FROM projects" + ("" if include_stale else " WHERE stale = 0") + " ORDER BY id"
        ).fetchall()
        return [Project.from_dict(json.loads(r["data"])) for r in rows]

    def stale_ids(self, source: str = "") -> set[str]:
        if source:
            return {r["id"] for r in self._db.execute("SELECT id FROM projects WHERE stale = 0 AND source = ?", (source,)).fetchall()}
        return {r["id"] for r in self._db.execute("SELECT id FROM projects WHERE stale = 0").fetchall()}

    @_write
    def mark_stale(self, seen_ids: set[str], source: str = "") -> list[str]:
        """Mark projects of ``source`` not in ``seen_ids`` as stale (never
        deleted); returns the newly-staled ids. ``source=''`` matches all.
        Staleness is per-source: a local re-scan must not stale the
        GitHub projects and vice versa."""
        if source:
            known = {r["id"]: r["stale"] for r in self._db.execute("SELECT id, stale FROM projects WHERE source = ?", (source,)).fetchall()}
        else:
            known = {r["id"]: r["stale"] for r in self._db.execute("SELECT id, stale FROM projects").fetchall()}
        staled: list[str] = []
        for pid, was in sorted(known.items()):
            if pid not in seen_ids and not was:
                self._db.execute("UPDATE projects SET stale = 1 WHERE id = ?", (pid,))
                self._event("project_stale", pid, {})
                staled.append(pid)
        if staled:
            self._db.commit()
        return staled

    # ---------------------------------------------------------------- tasks

    @_write
    def upsert_task(
        self,
        project_id: str,
        title: str,
        reference: str | None = None,
        status: str = "open",
        source: str = "module",
        kb_id: int | None = None,
    ) -> int:
        now = _now()
        ref = reference or f"{project_id.upper()}-{self._next_task_no(project_id)}"
        row = self._db.execute("SELECT id FROM tasks WHERE reference = ?", (ref,)).fetchone()
        if row is None:
            cur = self._db.execute(
                "INSERT INTO tasks (project_id, reference, title, status, source, kb_id, created, updated) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (project_id, ref, title, status, source, kb_id, now, now),
            )
            self._db.commit()
            assert cur.lastrowid is not None
            return int(cur.lastrowid)
        self._db.execute(
            "UPDATE tasks SET title = ?, status = ?, kb_id = COALESCE(?, kb_id), updated = ? WHERE id = ?",
            (title, status, kb_id, now, row["id"]),
        )
        self._db.commit()
        return int(row["id"])

    def list_tasks(self, project_id: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
        q = "SELECT * FROM tasks"
        conds: list[str] = []
        args: list[Any] = []
        if project_id:
            conds.append("project_id = ?")
            args.append(project_id)
        if status:
            conds.append("status = ?")
            args.append(status)
        if conds:
            q += " WHERE " + " AND ".join(conds)
        q += " ORDER BY id"
        return [dict(r) for r in self._db.execute(q, args).fetchall()]

    @_write
    def set_task_kb(self, task_id: int, kb_id: int) -> None:
        self._db.execute("UPDATE tasks SET kb_id = ?, updated = ? WHERE id = ?", (kb_id, _now(), task_id))
        self._db.commit()

    # ------------------------------------------------------------ workflows

    @_write
    def create_workflow(self, project_id: str, title: str, proposer: str) -> int:
        now = _now()
        cur = self._db.execute(
            "INSERT INTO workflows (project_id, title, stage, proposer, approver, detail, created, updated)"
            " VALUES (?, ?, 'proposal', ?, NULL, '{}', ?, ?)",
            (project_id, title, proposer, now, now),
        )
        self._db.commit()
        assert cur.lastrowid is not None
        return int(cur.lastrowid)

    def get_workflow(self, wf_id: int) -> dict[str, Any] | None:
        row = self._db.execute("SELECT * FROM workflows WHERE id = ?", (wf_id,)).fetchone()
        if row is None:
            return None
        d = dict(row)
        d["detail"] = json.loads(d["detail"])
        return d

    def list_workflows(self, project_id: str | None = None, stage: str | None = None) -> list[dict[str, Any]]:
        q = "SELECT * FROM workflows"
        conds: list[str] = []
        args: list[Any] = []
        if project_id:
            conds.append("project_id = ?")
            args.append(project_id)
        if stage:
            conds.append("stage = ?")
            args.append(stage)
        if conds:
            q += " WHERE " + " AND ".join(conds)
        q += " ORDER BY id"
        out = []
        for r in self._db.execute(q, args).fetchall():
            d = dict(r)
            d["detail"] = json.loads(d["detail"])
            out.append(d)
        return out

    @_write
    def update_workflow(
        self,
        wf_id: int,
        stage: str | None = None,
        approver: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        """Set stage/approver and merge detail (dict merge; lists replace)."""
        wf = self.get_workflow(wf_id)
        if wf is None:
            raise KeyError(f"no workflow {wf_id}")
        if detail is not None:
            merged = {**wf["detail"], **detail}
            wf["detail"] = merged
        self._db.execute(
            "UPDATE workflows SET stage = COALESCE(?, stage), approver = COALESCE(?, approver),"
            " detail = ?, updated = ? WHERE id = ?",
            (stage, approver, _canonical(wf["detail"]), _now(), wf_id),
        )
        self._db.commit()

    def get_task_by_reference(self, reference: str) -> dict[str, Any] | None:
        row = self._db.execute("SELECT * FROM tasks WHERE reference = ?", (reference,)).fetchone()
        return dict(row) if row else None

    # ------------------------------------------------- change requests

    @_write
    def add_change_request(
        self,
        from_project: str,
        to_project: str,
        subject: str,
        body: str = "",
        refs: list[str] | tuple[str, ...] = (),
    ) -> int:
        cur = self._db.execute(
            "INSERT INTO change_requests (from_project, to_project, subject, body, refs,"
            " state, created, updated) VALUES (?, ?, ?, ?, ?, 'filed', ?, ?)",
            (from_project, to_project, subject, body, _canonical(list(refs)), _now(), _now()),
        )
        self._db.commit()
        assert cur.lastrowid is not None
        return int(cur.lastrowid)

    def get_change_request(self, cr_id: int) -> dict[str, Any] | None:
        row = self._db.execute("SELECT * FROM change_requests WHERE id = ?", (cr_id,)).fetchone()
        if row is None:
            return None
        d = dict(row)
        d["refs"] = json.loads(d["refs"])
        return d

    def list_change_requests(self, state: str | None = None, project: str | None = None) -> list[dict[str, Any]]:
        q = "SELECT * FROM change_requests"
        conds: list[str] = []
        args: list[Any] = []
        if state:
            conds.append("state = ?")
            args.append(state)
        if project:
            conds.append("(from_project = ? OR to_project = ?)")
            args += [project, project]
        if conds:
            q += " WHERE " + " AND ".join(conds)
        q += " ORDER BY id"
        out = []
        for r in self._db.execute(q, args).fetchall():
            d = dict(r)
            d["refs"] = json.loads(d["refs"])
            out.append(d)
        return out

    @_write
    def set_change_request(
        self,
        cr_id: int,
        state: str | None = None,
        decided_by: str | None = None,
        decision_note: str | None = None,
        resolution_ref: str | None = None,
        hitl_card_id: int | None = None,
    ) -> None:
        self._db.execute(
            "UPDATE change_requests SET state = COALESCE(?, state), decided_by = COALESCE(?, decided_by),"
            " decision_note = COALESCE(?, decision_note), resolution_ref = COALESCE(?, resolution_ref),"
            " hitl_card_id = COALESCE(?, hitl_card_id), updated = ? WHERE id = ?",
            (state, decided_by, decision_note, resolution_ref, hitl_card_id, _now(), cr_id),
        )
        self._db.commit()

    def _next_task_no(self, project_id: str) -> int:
        row = self._db.execute("SELECT COUNT(*) AS n FROM tasks WHERE project_id = ?", (project_id,)).fetchone()
        return int(row["n"]) + 1

    # ---------------------------------------------------------------- events

    def _event(self, name: str, project_id: str, detail: dict[str, Any]) -> None:
        self._db.execute(
            "INSERT INTO events (name, project_id, detail, at) VALUES (?, ?, ?, ?)",
            (name, project_id, _canonical(detail), _now()),
        )

    @_write
    def add_event(self, name: str, project_id: str, detail: dict[str, Any]) -> int:
        cur = self._db.execute(
            "INSERT INTO events (name, project_id, detail, at) VALUES (?, ?, ?, ?)",
            (name, project_id, _canonical(detail), _now()),
        )
        self._db.commit()
        assert cur.lastrowid is not None
        return int(cur.lastrowid)

    def events(self, project_id: str | None = None, name: str | None = None, limit: int = 200) -> list[AgendaEvent]:
        q = "SELECT * FROM events"
        conds: list[str] = []
        args: list[Any] = []
        if project_id:
            conds.append("project_id = ?")
            args.append(project_id)
        if name:
            conds.append("name = ?")
            args.append(name)
        if conds:
            q += " WHERE " + " AND ".join(conds)
        q += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        return [
            AgendaEvent(
                id=r["id"],
                name=r["name"],
                project_id=r["project_id"],
                detail=json.loads(r["detail"]),
                at=r["at"],
            )
            for r in self._db.execute(q, args).fetchall()
        ]

    def events_since(
        self,
        after_id: int,
        limit: int = 1000,
        project_id: str | None = None,
        name: str | None = None,
    ) -> list[AgendaEvent]:
        """Events newer than ``after_id``, oldest first (the CardSync
        cursor / the ``/api/events`` stream). Optional project/name
        filters for scoped streams."""
        q = "SELECT * FROM events WHERE id > ?"
        args: list[Any] = [after_id]
        if project_id:
            q += " AND project_id = ?"
            args.append(project_id)
        if name:
            q += " AND name = ?"
            args.append(name)
        q += " ORDER BY id LIMIT ?"
        args.append(limit)
        rows = self._db.execute(q, args).fetchall()
        return [
            AgendaEvent(
                id=r["id"],
                name=r["name"],
                project_id=r["project_id"],
                detail=json.loads(r["detail"]),
                at=r["at"],
            )
            for r in rows
        ]

    # ------------------------------------------------------------------ sync

    def sync_get(self, mirror: str, kind: str, local_id: str) -> tuple[str, str] | None:
        row = self._db.execute(
            "SELECT remote_id, fingerprint FROM sync WHERE mirror = ? AND kind = ? AND local_id = ?",
            (mirror, kind, local_id),
        ).fetchone()
        return (row["remote_id"], row["fingerprint"]) if row else None

    @_write
    def sync_put(self, mirror: str, kind: str, local_id: str, remote_id: str, fp: str) -> None:
        self._db.execute(
            "INSERT INTO sync (mirror, kind, local_id, remote_id, fingerprint) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(mirror, kind, local_id) DO UPDATE SET remote_id = excluded.remote_id, fingerprint = excluded.fingerprint",
            (mirror, kind, local_id, remote_id, fp),
        )
        self._db.commit()

    # ------------------------------------------------------------- HITL cards

    @_write
    def hitl_open(
        self,
        project_id: str,
        what: str,
        options: list[str],
        context: str,
        card_class: str,
        key: str,
    ) -> int:
        cur = self._db.execute(
            "INSERT INTO hitl_cards (project_id, what, options, context, card_class, key, status, created)"
            " VALUES (?, ?, ?, ?, ?, ?, 'open', ?)",
            (project_id, what, json.dumps(options, ensure_ascii=True), context, card_class, key, _now()),
        )
        self._db.commit()
        assert cur.lastrowid is not None
        return int(cur.lastrowid)

    def hitl_get(self, card_id: int) -> dict[str, Any] | None:
        row = self._db.execute("SELECT * FROM hitl_cards WHERE id = ?", (card_id,)).fetchone()
        if row is None:
            return None
        d = dict(row)
        d["options"] = json.loads(d["options"])
        return d

    @_write
    def hitl_decide(self, card_id: int, decision: str, by: str) -> None:
        self._db.execute(
            "UPDATE hitl_cards SET status = 'decided', decision = ?, decided_by = ?, decided = ? WHERE id = ?",
            (decision, by, _now(), card_id),
        )
        self._db.commit()

    def hitl_cards(self, project_id: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
        q = "SELECT * FROM hitl_cards"
        conds: list[str] = []
        args: list[Any] = []
        if project_id:
            conds.append("project_id = ?")
            args.append(project_id)
        if status:
            conds.append("status = ?")
            args.append(status)
        if conds:
            q += " WHERE " + " AND ".join(conds)
        q += " ORDER BY id"
        out = []
        for r in self._db.execute(q, args).fetchall():
            d = dict(r)
            d["options"] = json.loads(d["options"])
            out.append(d)
        return out

    # ------------------------------------------------------------- activities

    @_write
    def activity_open(self, project_id: str, task_ref: str, identity: str, started: float, duration: int) -> int:
        cur = self._db.execute(
            "INSERT INTO activities (project_id, task_ref, identity, status, started, duration) VALUES (?, ?, ?, 'running', ?, ?)",
            (project_id, task_ref, identity, started, duration),
        )
        self._db.commit()
        assert cur.lastrowid is not None
        return int(cur.lastrowid)

    def activity_get(self, activity_id: int) -> dict[str, Any] | None:
        row = self._db.execute("SELECT * FROM activities WHERE id = ?", (activity_id,)).fetchone()
        return dict(row) if row else None

    def activities(self, status: str | None = None) -> list[dict[str, Any]]:
        q = "SELECT * FROM activities"
        args: list[Any] = []
        if status:
            q += " WHERE status = ?"
            args.append(status)
        q += " ORDER BY id"
        return [dict(r) for r in self._db.execute(q, args).fetchall()]

    @_write
    def activity_alert(self, activity_id: int) -> None:
        self._db.execute("UPDATE activities SET alerted = 1 WHERE id = ?", (activity_id,))
        self._db.commit()

    @_write
    def activity_extend(self, activity_id: int, now: float) -> None:
        self._db.execute(
            "UPDATE activities SET started = ?, alerted = 0, window = window + 1 WHERE id = ?",
            (now, activity_id),
        )
        self._db.commit()

    @_write
    def activity_reschedule(self, activity_id: int, at: float) -> None:
        self._db.execute(
            "UPDATE activities SET started = ?, alerted = 0, window = window + 1 WHERE id = ?",
            (at, activity_id),
        )
        self._db.commit()

    @_write
    def activity_close(self, activity_id: int, how: str) -> None:
        self._db.execute("UPDATE activities SET status = 'closed', how = ? WHERE id = ?", (how, activity_id))
        self._db.commit()

    # ------------------------------------------------------------- deadlines

    @_write
    def deadline_add(self, project_id: str, label: str, due: float,
                     effort_s: int = 3600, created: str | None = None) -> int:
        """created may be an explicit ISO date (no wall clock); the
        bridge (cases -> agenda) passes its as_of."""
        cur = self._db.execute(
            "INSERT INTO deadlines (project_id, label, due, effort_s, status, created) VALUES (?, ?, ?, ?, 'open', ?)",
            (project_id, label, due, effort_s, created or _now()),
        )
        self._db.commit()
        assert cur.lastrowid is not None
        return int(cur.lastrowid)

    def deadlines(self, project_id: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
        q = "SELECT * FROM deadlines"
        conds: list[str] = []
        args: list[Any] = []
        if project_id:
            conds.append("project_id = ?")
            args.append(project_id)
        if status:
            conds.append("status = ?")
            args.append(status)
        if conds:
            q += " WHERE " + " AND ".join(conds)
        q += " ORDER BY due, id"
        return [dict(r) for r in self._db.execute(q, args).fetchall()]

    @_write
    def deadline_close(self, deadline_id: int, how: str = "done") -> None:
        self._db.execute(
            "UPDATE deadlines SET status = ? WHERE id = ?", (how, deadline_id)
        )
        self._db.commit()


def _diff_fields(row: sqlite3.Row, p: Project) -> list[str]:
    """Which scan fields actually changed (the project_updated detail)."""
    old = json.loads(row["data"])
    changed = []
    for k in ("name", "kind", "path", "url", "remote", "head", "workstream_ref"):
        if old.get(k, "") != getattr(p, k):
            changed.append(k)
    for k in ("goals", "constraints", "autonomy_rules"):
        if old.get(k, []) != list(getattr(p, k)):
            changed.append(k)
    if changed:
        return changed
    return ["(fingerprint)"]
