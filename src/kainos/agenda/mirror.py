"""The Kanboard mirror (02 §5): module → board one-way, human edits pulled
back idempotently.

Push: every live project becomes a board (created once, updated only on
fingerprint drift); every goal in the project manifest becomes a task
with a stable reference. Sync state lives in the store's ``sync`` table
keyed on (mirror, kind, local_id) with a fingerprint — a re-sync with no
drift changes nothing (the gate test asserts exactly that).

Pull: tasks on the board we do not know about (no reference) are human
creations → registered ``source=humanside`` + ``task_created_humanside``;
known tasks whose status changed on the board (closed/reopened) →
``task_closed_humanside`` / ``task_updated``. A second pull is a no-op.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from kainos.agenda.kanboard import KanboardClient
from kainos.agenda.store import AgendaStore

__all__ = ["pull", "push", "safe_identifier"]

MIRROR = "kanboard"

# Kanboard task status ids
KB_STATUS_OPEN = 1
KB_STATUS_CLOSED = 3


def safe_identifier(project_id: str, used: set[str]) -> str:
    """A v1.2.58-legal board identifier from a kebab project id.

    Verified at deploy: **dashes are rejected** (createProject silently
    returns false), dots/spaces in the identifier are rejected too;
    11-char alphanumerics pass. So: first 4 alphanumerics of the id + a
    6-char hash (10 chars total), collision-resolved deterministically
    against the already-used set."""
    core = re.sub(r"[^a-z0-9]", "", project_id.lower())[:4] or "prj"
    ident = core + hashlib.sha1(project_id.encode("utf-8")).hexdigest()[:6]
    while ident in used:
        ident = core + hashlib.sha1((ident + "!").encode("utf-8")).hexdigest()[:6]
    used.add(ident)
    return ident


def _goal_ref(project_id: str, goal: str) -> str:
    h = hashlib.sha1(goal.encode("utf-8")).hexdigest()[:8]
    return f"{project_id}:{h}"


def _unique_names(projects: list[Any]) -> dict[str, str]:
    """Board names: project names, with a "(remote)" suffix on
    local/remote collisions (board names must be unique)."""
    counts: dict[str, int] = {}
    for p in projects:
        counts[p.name] = counts.get(p.name, 0) + 1
    out: dict[str, str] = {}
    for p in projects:
        if counts[p.name] > 1 and p.kind == "remote":
            out[p.id] = f"{p.name} (remote)"
        else:
            out[p.id] = p.name
    return out


def push(store: AgendaStore, client: KanboardClient) -> dict[str, int]:
    """Module → Kanboard. Idempotent: only drift creates/updates."""
    projects = [p for p in store.list_projects(include_stale=False)]
    names = _unique_names(projects)
    used_ids = {str(b.get("identifier", "")) for b in client.all_projects()}
    counts = {"boards_created": 0, "boards_updated": 0, "tasks_created": 0, "tasks_updated": 0, "unchanged": 0}
    for p in projects:
        name = names[p.id]
        fp = f"{name}|{p.kind}|{p.remote}|{p.head}"
        prev = store.sync_get(MIRROR, "project", p.id)
        kb = client.get_project_by_name(name)
        if kb is None:
            kb_id = client.create_project(
                name,
                description=f"Agenda mirror of {p.id} (kind: {p.kind})",
                identifier=safe_identifier(p.id, used_ids),
            )
            store.sync_put(MIRROR, "project", p.id, str(kb_id), fp)
            counts["boards_created"] += 1
        elif prev is None:
            store.sync_put(MIRROR, "project", p.id, str(kb["id"]), fp)
            counts["boards_updated"] += 1
        elif prev[1] != fp:
            client.update_project(int(kb["id"]), name=name)
            store.sync_put(MIRROR, "project", p.id, str(kb["id"]), fp)
            counts["boards_updated"] += 1
        else:
            kb_id = int(kb["id"])
            counts["unchanged"] += 1
        # goals -> tasks
        for goal in p.goals:
            ref = _goal_ref(p.id, goal)
            tid = store.upsert_task(p.id, goal, reference=ref)
            task = next(t for t in store.list_tasks(p.id) if t["id"] == tid)
            if task.get("kb_id") is None:
                kb_tid = client.create_task(kb_id, goal, reference=ref)
                store.set_task_kb(tid, kb_tid)
                counts["tasks_created"] += 1
            elif task["title"] != goal:
                client.update_task(task["kb_id"], title=goal)
                store.upsert_task(p.id, goal, reference=ref)
                counts["tasks_updated"] += 1
    store.add_event("mirror_pushed", "world", {"mirror": MIRROR, **counts})
    return counts


def pull(store: AgendaStore, client: KanboardClient) -> dict[str, int]:
    """Kanboard → module for human edits. Idempotent: a second pull with
    no board-side changes emits nothing.

    Humanside creations: board tasks with no known reference (or no
    reference at all) are registered ``source=humanside`` and ledgered
    ``task_created_humanside``. Closed board tasks that are still open
    locally become ``task_closed_humanside``; a closed-local task that
    the human reopened on the board is ``task_updated``."""
    counts = {"imported": 0, "status_changed": 0, "unchanged": 0}
    projects = store.list_projects(include_stale=False)
    for p in projects:
        prev = store.sync_get(MIRROR, "project", p.id)
        if prev is None:
            continue
        kb_id = int(prev[0])
        all_local = store.list_tasks(p.id)
        local = {t["reference"]: t for t in all_local if t.get("reference")}
        local_by_kb = {t["kb_id"]: t for t in all_local if t.get("kb_id")}
        for status in (KB_STATUS_OPEN, KB_STATUS_CLOSED):
            for t in client.all_tasks(kb_id, status) or []:
                ref = t.get("reference") or ""
                known = local.get(ref) or local_by_kb.get(t.get("id"))
                if known is None:
                    store.upsert_task(p.id, t.get("title", "(untitled)"), reference=ref or None, source="humanside", kb_id=t.get("id"))
                    store.add_event("task_created_humanside", p.id, {"kb_task": t.get("id"), "title": t.get("title", "")})
                    counts["imported"] += 1
                elif status == KB_STATUS_CLOSED and known["status"] != "closed":
                    store.upsert_task(p.id, known["title"], reference=ref, status="closed")
                    store.add_event("task_closed_humanside", p.id, {"kb_task": t.get("id"), "reference": ref})
                    counts["status_changed"] += 1
                elif status == KB_STATUS_OPEN and known["status"] == "closed":
                    store.upsert_task(p.id, known["title"], reference=ref, status="open")
                    store.add_event("task_updated", p.id, {"reference": ref, "by": "humanside", "change": "reopened"})
                    counts["status_changed"] += 1
        counts["unchanged"] += 1
    store.add_event("mirror_pulled", "world", {"mirror": MIRROR, **counts})
    return counts
