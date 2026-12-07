"""Project context instances — the rehydration surface (the backbone).

Each agenda project carries a CODEX (SQLite, contract ``kainos/codex/1``)
— its internal representation: design decisions, constraints, and their
provenance, as ASSERTIONS, not prose. The WORLD project's codex is the
INHERITED layer: the development style and platform invariants, taught
once, visible in every project's context.

``render_context()`` is the ONE document a fresh agent session loads so
it never has to rediscover how a project was done: manifest facts,
inherited style, the project's codex, open work, and the recent ledger.
``markdown_context()`` is the document PROJECTION of the same
representation — docs are rendered from the codex, never hand-maintained
alongside it; the tests are what establish that the code corresponds to
the docs (the docs guarantee intent, not implementation).

Every codification is also a ledger event (``codex_asserted``), so the
audit trail and the knowledge base stay one system.

Layout: codex DBs live beside the agenda DB at ``<data>/codex/``:
``world.sqlite`` (inherited) and ``<project-id>.sqlite`` per project.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from kainos.agenda.store import AgendaStore
from kainos.codex.models import (
    Assertion,
    EpistemicState,
    Provenance,
    Source,
    TermRef,
)
from kainos.codex.sqlite import SqliteCodexStore

__all__ = [
    "CodexError",
    "codex_add",
    "codex_path",
    "make_assertion",
    "markdown_context",
    "render_context",
    "world_codex_path",
]

VALID_STATUSES = tuple(s.value for s in EpistemicState)


class CodexError(ValueError):
    """A named codification failure (bad assertion, missing provenance)."""


def codex_path(db_path: str | Path, project_id: str) -> Path:
    p = Path(project_id)
    if not project_id or p.name != project_id or project_id in (".", ".."):
        raise CodexError(f"unsafe project id for a codex path: {project_id!r}")
    return Path(db_path).parent / "codex" / f"{project_id}.sqlite"


def world_codex_path(db_path: str | Path) -> Path:
    return Path(db_path).parent / "codex" / "world.sqlite"


def _open(path: Path) -> SqliteCodexStore:
    path.parent.mkdir(parents=True, exist_ok=True)
    return SqliteCodexStore(path)


def make_assertion(
    assertion_id: str,
    subject: str,
    relation: str,
    object: str,  # noqa: A002 — the contract's field name
    observer: str,
    status: str = "established",
    source_uri: str | None = None,
    polarity: bool = True,
    context: dict[str, Any] | None = None,
    source_authority: str | None = None,
) -> dict[str, Any]:
    """Build a minimal, valid ``kainos/codex/1`` assertion dict from plain
    strings (the terms become ``concept`` TermRefs). Provenance is
    mandatory (ADR-0008): ``observer`` is required, ``source_uri`` names
    where the fact came from (a file, a URL, a conversation ref)."""

    if not assertion_id:
        raise CodexError("an assertion needs an id")
    if not observer:
        raise CodexError("provenance is mandatory: who observed this?")
    if status not in VALID_STATUSES:
        raise CodexError(f"status {status!r} is not one of {VALID_STATUSES}")
    return {
        "id": assertion_id,
        "subject": {"id": subject, "kind": "concept", "labels": []},
        "relation": {"id": relation, "kind": "concept", "labels": []},
        "object": {"id": object, "kind": "concept", "labels": []},
        "polarity": polarity,
        "context": context or {},
        "status": status,
        "provenance": {
            "source": (
                {"uri": source_uri, "authority": source_authority}
                if source_uri else None
            ),
            "observer": observer,
            "derived": False,
            "verified": False,
            "evidence": [],
        },
    }


def codex_add(
    store: AgendaStore,
    db_path: str | Path,
    project_id: str,
    assertion: dict[str, Any],
) -> str:
    """Codify ONE fact into a project's context instance (world is a
    project too). Validates the assertion (kainos/codex/1), stores it,
    and ledger-events it on the project. Idempotent by id (upsert)."""

    try:
        a = Assertion.from_dict(assertion)  # raises on contract violation
    except (AssertionError, KeyError, TypeError, ValueError) as e:
        raise CodexError(f"assertion contract violation: {e}") from e
    if a.provenance is None or not a.provenance.observer:
        raise CodexError("provenance with an observer is mandatory (ADR-0008)")
    path = codex_path(db_path, project_id) if project_id != "world" \
        else world_codex_path(db_path)
    with _open(path) as cx:
        cx.add(a)
    store.add_event(
        "codex_asserted",
        project_id,
        {
            "assertion": a.id,
            "subject": a.subject.id,
            "relation": a.relation.id,
            "object": a.object.id if isinstance(a.object, TermRef) else str(a.object),
            "status": a.status.value,
            "observer": a.provenance.observer,
        },
    )
    return a.id


def render_context(
    store: AgendaStore,
    db_path: str | Path,
    project_id: str,
    events_limit: int = 50,
) -> dict[str, Any]:
    """The rehydration document for one project: everything a fresh
    session needs, in one fingerprinted dict (see module docstring)."""

    proj = store.get_project(project_id)
    if proj is None:
        raise CodexError(f"no project {project_id!r} in the world tree")

    with _open(world_codex_path(db_path)) as world:
        inherited = [a.to_dict() for a in world.query()]
    with _open(codex_path(db_path, project_id)) as cx:
        codex = [a.to_dict() for a in cx.query()]

    payload: dict[str, Any] = {
        "project": {
            "id": proj.id,
            "name": proj.name,
            "kind": proj.kind,
            "parent_id": proj.parent_id,
            "path": proj.path,
            "remote": proj.remote,
            "head": proj.head,
            "goals": list(proj.goals),
            "constraints": list(proj.constraints),
            "identities": [i.to_dict() if hasattr(i, "to_dict") else i
                           for i in proj.identities],
        },
        "inherited": inherited,   # world codex: the house style, taught once
        "codex": codex,           # this project's decisions
        "tasks": store.list_tasks(project_id),
        "workflows": store.list_workflows(project_id),
        "change_requests": store.list_change_requests(project=project_id),
        "recent_events": [
            {"id": e.id, "name": e.name, "project_id": e.project_id,
             "detail": e.detail, "at": e.at}
            for e in store.events(project_id=project_id, limit=events_limit)
        ],
    }
    fingerprint_src = json.dumps(
        {k: v for k, v in payload.items() if k != "fingerprint"},
        sort_keys=True, ensure_ascii=True)
    payload["fingerprint"] = hashlib.sha256(fingerprint_src.encode()).hexdigest()
    return payload


def markdown_context(ctx: dict[str, Any]) -> str:
    """The document PROJECTION of a context render. Docs are rendered
    from the codex — regenerate, never hand-edit."""

    p = ctx["project"]
    out: list[str] = [f"# {p['name']} — project context", ""]
    out.append(f"_rendered from the codex (fingerprint {ctx['fingerprint'][:12]}); "
               f"the tests establish code↔doc correspondence_")
    out.append("")

    def _assertion_line(a: dict[str, Any]) -> str:
        s = a["subject"]["id"] if isinstance(a.get("subject"), dict) else str(a.get("subject"))
        r = a["relation"]["id"] if isinstance(a.get("relation"), dict) else str(a.get("relation"))
        o = a["object"]["id"] if isinstance(a.get("object"), dict) else str(a.get("object"))
        prov = a.get("provenance") or {}
        src = (prov.get("source") or {}).get("uri") if isinstance(prov, dict) else None
        tail = f" _(a.{a['id']} · {a.get('status', '?')}" + (f" · {src})" if src else ")")
        return f"- **{s}** `{r}` → **{o}**{tail}"

    if p.get("goals"):
        out += ["## Goals", ""] + [f"- {g}" for g in p["goals"]] + [""]
    if p.get("constraints"):
        out += ["## Constraints", ""] + [f"- {c}" for c in p["constraints"]] + [""]
    if ctx.get("inherited"):
        out += ["## Inherited (house style — world codex)", ""]
        out += [_assertion_line(a) for a in ctx["inherited"]] + [""]
    if ctx.get("codex"):
        out += ["## Codex (this project's decisions)", ""]
        out += [_assertion_line(a) for a in ctx["codex"]] + [""]
    if ctx.get("tasks"):
        out += ["## Open work", ""]
        for t in ctx["tasks"]:
            out.append(f"- [{t.get('status', 'open')}] {t.get('title')}")
        out.append("")
    open_cr = [c for c in ctx.get("change_requests", [])
               if c.get("state") not in ("resolved", "rejected")]
    if open_cr:
        out += ["## Open change requests", ""]
        for c in open_cr:
            out.append(f"- CR {c['id']} ({c['state']}, from {c['from_project']}): {c['subject']}")
        out.append("")
    if ctx.get("recent_events"):
        out += ["## Recent ledger", ""]
        for e in ctx["recent_events"]:
            out.append(f"- {e['at']}  {e['name']}  {json.dumps(e['detail'], sort_keys=True)[:120]}")
        out.append("")
    return "\n".join(out)
