"""The cases -> agenda deadline seam (M3.4).

Matters carry deadline facts (ISO dates + basis); the agenda module is
what alerts on deadline facts (the ``deadline_at_risk`` cards, the day
plan's first windows). This bridge copies each matter deadline row
into the agenda store, idempotently, under a labeled reference that
marks its origin:

    cases:<matter-slug>:<label>   due = the ISO date at midnight UTC

The copy is a FACT transfer, not a re-derivation: the cases store is
the home of the matter's deadline (its basis, its history); the agenda
store is the home of *scheduling and alerting*. Both stay true:
changing the date on the cases side re-syncs (a new due is a new row,
the old one closes); the agenda's risk cards fire exactly once per
(labeled, due) row — the S1c exactly-once rule, unchanged.

No wall clock: ``as_of`` (an ISO date) is the recorded creation date,
passed in by the caller.
"""
from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from ..cases.store import CasesStore
from .store import AgendaStore


def _iso_to_epoch(iso: str) -> float:
    """An ISO date (or datetime) at midnight UTC -> epoch seconds."""
    s = iso.strip()
    if "T" in s:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.timestamp()
    d = date.fromisoformat(s[:10])
    return datetime(d.year, d.month, d.day, tzinfo=UTC).timestamp()


def _matter_slug(matter_id: str) -> str:
    # matter:benefits-gate-ssi-and-the-24k-holding -> benefits-gate-...
    return matter_id.split(":", 1)[1] if ":" in matter_id else matter_id


def sync_cases_deadlines(
    agenda: AgendaStore,
    cases_db: str | Path,
    project_id: str,
    as_of: str,
) -> dict[str, Any]:
    """Copy open matter deadline rows into the agenda store.

    Idempotent: a row already present (any status) with the same
    (project, label, due) is not re-added. Returns the sync report
    (copied / unchanged / closed).
    """
    cases = CasesStore(cases_db)
    copied: list[dict[str, Any]] = []
    unchanged: list[str] = []
    closed: list[str] = []
    try:
        existing = {(d["label"], d["due"]) for d in agenda.deadlines()}
        open_refs = {d["label"] for d in agenda.deadlines(status="open")}
        for m in cases.list_matters():
            for d in cases.deadlines(m["id"]):
                if not d["due"]:
                    continue  # watch-only rows have no date to schedule
                label = f"cases:{_matter_slug(m['id'])}:{d['label']}"
                due = _iso_to_epoch(str(d["due"]))
                if (label, due) in existing:
                    unchanged.append(label)
                    continue
                agenda.deadline_add(project_id, label, due, created=as_of)
                copied.append({"label": label, "due": due,
                               "basis": d["basis"],
                               "matter": m["id"]})
                # supersede: a newer due for the same label closes the
                # older open row (a rescheduled deadline is a new fact)
                for old in agenda.deadlines(project_id=project_id,
                                            status="open"):
                    if old["label"] == label and old["due"] != due:
                        agenda.deadline_close(old["id"], "superseded")
                        closed.append(old["label"])
                        open_refs.discard(old["label"])
    finally:
        cases.close()
    return {"copied": copied, "unchanged": unchanged, "closed": closed}
