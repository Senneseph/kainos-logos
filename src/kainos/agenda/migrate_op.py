"""One-time OpenProject migration (02 §5): OpenProject is the migration
SOURCE only — existing tickets are imported into the world tree once,
then OpenProject is read-only/retired.

OpenProject was not running at deploy (2026-11-26), so this talks the
public REST v3 API (``Authorization: Token <key>``) and degrades to a
handled ``OpError`` when the server is unreachable — the operator starts
OpenProject and re-runs; nothing here is lossy (import is additive and
idempotent by reference ``op-<task_id>``).
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from kainos.agenda.model import Project
from kainos.agenda.store import AgendaStore

__all__ = ["OpClient", "OpError", "migrate_op"]


class OpError(Exception):
    """A handled OpenProject failure (unreachable, bad response)."""


class OpClient:
    def __init__(self, base_url: str, token: str, timeout: float = 10.0) -> None:
        self.base = base_url.rstrip("/")
        self.token = token
        self._timeout = timeout

    def _get(self, path: str) -> Any:
        req = urllib.request.Request(
            f"{self.base}/api/v3{path}",
            headers={"Authorization": f"Token {self.token}", "User-Agent": "kainos-agenda"},
        )
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, OSError, json.JSONDecodeError) as e:
            raise OpError(f"OpenProject {path} failed: {e}") from e

    def projects(self) -> list[dict[str, Any]]:
        return self._get("/projects") or []

    def tasks(self, project_id: int) -> list[dict[str, Any]]:
        return self._get(f"/projects/{project_id}/tasks") or []


def migrate_op(store: AgendaStore, client: OpClient) -> dict[str, int]:
    """Import OpenProject projects + tasks into the world tree.

    Idempotent: projects upsert by id, tasks by reference ``op-<id>``;
    re-running after no OP-side change emits no new events."""
    counts = {"projects": 0, "tasks": 0, "skipped": 0}
    for proj in sorted(client.projects(), key=lambda p: p.get("id", 0)):
        pid = proj.get("id")
        if not isinstance(pid, int):
            counts["skipped"] += 1
            continue
        name = proj.get("name", f"project-{pid}")
        p = Project(
            id=f"op-{pid}",
            name=name,
            kind="remote",
            url=f"{client.base}/projects/{pid}",
            parent_id="world",
        )
        ev = store.upsert_project(p, "openproject")
        counts["projects"] += 1 if ev == "project_registered" else 0
        for t in sorted(client.tasks(pid), key=lambda t: t.get("id", 0)):
            ref = f"op-{t.get('id')}"
            title = t.get("subject") or "(untitled)"
            closed = (t.get("status") or {}).get("name", "").lower() in {"closed", "resolved", "done"}
            if store.get_task_by_reference(ref) is not None:
                counts["skipped"] += 1
                continue
            store.upsert_task(
                f"op-{pid}",
                title,
                reference=ref,
                status="closed" if closed else "open",
                source="openproject",
            )
            store.add_event("task_created", f"op-{pid}", {"reference": ref, "title": title, "by": "openproject"})
            counts["tasks"] += 1
    store.add_event("op_migrated", "world", {"source": "openproject", **counts})
    return counts
