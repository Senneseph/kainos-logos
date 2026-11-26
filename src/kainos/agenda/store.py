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

import json
import sqlite3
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
CREATE TABLE IF NOT EXISTS sync (
  mirror TEXT NOT NULL,
  kind TEXT NOT NULL,
  local_id TEXT NOT NULL,
  remote_id TEXT,
  fingerprint TEXT NOT NULL,
  PRIMARY KEY (mirror, kind, local_id)
);
"""


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _canonical(d: dict[str, Any]) -> str:
    return json.dumps(d, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


class AgendaStore:
    """Durable board + ledger for the agenda module."""

    def __init__(self, path: str | None = None) -> None:
        self._db = sqlite3.connect(":memory:" if path is None else path)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(_DDL)

    def close(self) -> None:
        self._db.close()

    # ------------------------------------------------------------- projects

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

    def set_task_kb(self, task_id: int, kb_id: int) -> None:
        self._db.execute("UPDATE tasks SET kb_id = ?, updated = ? WHERE id = ?", (kb_id, _now(), task_id))
        self._db.commit()

    # ------------------------------------------------------------ workflows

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

    def _next_task_no(self, project_id: str) -> int:
        row = self._db.execute("SELECT COUNT(*) AS n FROM tasks WHERE project_id = ?", (project_id,)).fetchone()
        return int(row["n"]) + 1

    # ---------------------------------------------------------------- events

    def _event(self, name: str, project_id: str, detail: dict[str, Any]) -> None:
        self._db.execute(
            "INSERT INTO events (name, project_id, detail, at) VALUES (?, ?, ?, ?)",
            (name, project_id, _canonical(detail), _now()),
        )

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

    # ------------------------------------------------------------------ sync

    def sync_get(self, mirror: str, kind: str, local_id: str) -> tuple[str, str] | None:
        row = self._db.execute(
            "SELECT remote_id, fingerprint FROM sync WHERE mirror = ? AND kind = ? AND local_id = ?",
            (mirror, kind, local_id),
        ).fetchone()
        return (row["remote_id"], row["fingerprint"]) if row else None

    def sync_put(self, mirror: str, kind: str, local_id: str, remote_id: str, fp: str) -> None:
        self._db.execute(
            "INSERT INTO sync (mirror, kind, local_id, remote_id, fingerprint) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(mirror, kind, local_id) DO UPDATE SET remote_id = excluded.remote_id, fingerprint = excluded.fingerprint",
            (mirror, kind, local_id, remote_id, fp),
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
