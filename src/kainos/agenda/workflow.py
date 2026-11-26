"""The Project Attack Pattern as a deterministic state machine (02 §2).

proposal → PROJECT MEETING → HITL APPROVAL → goal + milestones →
FULL DECOMPOSITION → per-task SUMMON → milestone meetings → goal close.

The invariants are the point — they are tested, not assumed:

- no task executes before decomposition completes (MRM36's rule: every
  milestone gets tasks before anything runs — that is what keeps
  snippets small enough for fresh contexts);
- no approval without a meeting (workflow or milestone);
- every approval names its approver (the owner seat, ``Ziv``, or a
  pre-declared autonomy rule — the decision is ledgered either way).

Meetings are ledgered events with participants + inputs; the board is
the complete, inspectable history of who decided what and why — and the
transcripts are raw white-matter corpus (04-W2). Every mutation also
appends to the events ledger, so reconnect/resume is ledger
reconstruction (better than MRM36's in-memory state).
"""

from __future__ import annotations

from typing import Any

from kainos.agenda.model import Project
from kainos.agenda.store import AgendaStore

__all__ = [
    "InvalidTransition",
    "approve",
    "decompose",
    "emergency_help",
    "goal_close",
    "hold_meeting",
    "milestone_approve",
    "milestone_meeting",
    "propose",
    "start_task",
    "task_report",
]

# stage ladder (workflow-level)
STAGES = ("proposal", "meeting", "approved", "decomposed", "in_progress", "done")


class InvalidTransition(Exception):
    """A workflow invariant violation — refused, never silently skipped."""


def _wf(store: AgendaStore, wf_id: int) -> dict[str, Any]:
    wf = store.get_workflow(wf_id)
    if wf is None:
        raise InvalidTransition(f"no workflow {wf_id}")
    return wf


def propose(store: AgendaStore, project: Project, title: str, proposer: str) -> int:
    """Stage 0: an owner ask or workstream task becomes a proposal."""
    if not proposer:
        raise InvalidTransition("a proposal needs a proposer identity")
    wf_id = store.create_workflow(project.id, title, proposer)
    store.add_event("workflow_proposed", project.id, {"workflow": wf_id, "title": title, "proposer": proposer})
    return wf_id


def hold_meeting(store: AgendaStore, wf_id: int, participants: list[str], notes: str = "") -> None:
    """A structured round: proposer + evaluator + risk note; the
    participants are ledgered."""
    wf = _wf(store, wf_id)
    if wf["stage"] not in ("proposal", "decomposed", "in_progress"):
        raise InvalidTransition(f"no meeting from stage {wf['stage']!r}")
    if not participants:
        raise InvalidTransition("a meeting needs participants")
    store.update_workflow(wf_id, stage="meeting", detail={"meeting_notes": notes, "participants": participants})
    store.add_event(
        "workflow_meeting",
        wf["project_id"],
        {"workflow": wf_id, "participants": participants, "notes": notes},
    )


def approve(store: AgendaStore, wf_id: int, approver: str) -> None:
    """HITL approval (or a pre-declared autonomy rule — the decision is
    ledgered either way). Requires a meeting; always names its approver."""
    wf = _wf(store, wf_id)
    if wf["stage"] != "meeting":
        raise InvalidTransition("approval requires a meeting first")
    if not approver:
        raise InvalidTransition("every approval names its approver")
    store.update_workflow(wf_id, stage="approved", approver=approver)
    store.add_event("workflow_approved", wf["project_id"], {"workflow": wf_id, "approver": approver})


def decompose(store: AgendaStore, wf_id: int, milestones: dict[str, list[str]]) -> None:
    """Full decomposition: every milestone gets its tasks NOW, before
    anything runs. ``milestones`` maps milestone title -> task titles."""
    wf = _wf(store, wf_id)
    if wf["stage"] != "approved":
        raise InvalidTransition("decomposition requires an approved workflow")
    if not milestones:
        raise InvalidTransition("decomposition needs at least one milestone")
    empty = [m for m, tasks in milestones.items() if not tasks]
    if empty:
        raise InvalidTransition(f"milestones without tasks are not decomposed: {empty}")
    refs: list[str] = []
    for i, (mtitle, tasks) in enumerate(milestones.items(), start=1):
        for t in tasks:
            ref = f"wf-{wf_id}-m{i}-{len(refs) + 1:03d}"
            store.upsert_task(wf["project_id"], t, reference=ref)
            refs.append(ref)
        store.add_event("task_created", wf["project_id"], {"workflow": wf_id, "milestone": mtitle, "tasks": list(tasks)})
    store.update_workflow(
        wf_id,
        stage="decomposed",
        detail={"milestones": {m: list(ts) for m, ts in milestones.items()}},
    )
    store.add_event("workflow_decomposed", wf["project_id"], {"workflow": wf_id, "milestones": list(milestones)})


def start_task(store: AgendaStore, wf_id: int, task_ref: str) -> None:
    """Per-task work begins — only after decomposition is complete."""
    wf = _wf(store, wf_id)
    if wf["stage"] not in ("decomposed", "in_progress"):
        raise InvalidTransition("no task executes before decomposition completes")
    task = store.get_task_by_reference(task_ref)
    if task is None or task["project_id"] != wf["project_id"]:
        raise InvalidTransition(f"task {task_ref!r} is not part of this workflow")
    store.update_workflow(wf_id, stage="in_progress")
    store.add_event("task_work", wf["project_id"], {"workflow": wf_id, "task": task_ref})


def task_report(store: AgendaStore, wf_id: int, task_ref: str, ok: bool, detail: str = "") -> None:
    """The identity reports back (snippet result as a ledgered fact)."""
    wf = _wf(store, wf_id)
    if wf["stage"] != "in_progress":
        raise InvalidTransition("task reports require an in-progress workflow")
    status = "closed" if ok else "open"
    task = store.get_task_by_reference(task_ref)
    title = task["title"] if task else task_ref
    store.upsert_task(wf["project_id"], title, reference=task_ref, status=status)
    store.add_event(
        "task_updated",
        wf["project_id"],
        {"workflow": wf_id, "task": task_ref, "ok": ok, "detail": detail, "by": "snippet"},
    )


def milestone_meeting(store: AgendaStore, wf_id: int, milestone: str, participants: list[str]) -> None:
    wf = _wf(store, wf_id)
    if wf["stage"] != "in_progress":
        raise InvalidTransition("milestone meetings happen during in_progress")
    if milestone not in wf["detail"].get("milestones", {}):
        raise InvalidTransition(f"unknown milestone {milestone!r}")
    store.add_event(
        "milestone_meeting",
        wf["project_id"],
        {"workflow": wf_id, "milestone": milestone, "participants": participants},
    )


def milestone_approve(store: AgendaStore, wf_id: int, milestone: str, approver: str) -> None:
    """Milestone approval: requires the milestone meeting; names its
    approver. Records which milestones are approved in the workflow."""
    wf = _wf(store, wf_id)
    approved: list[str] = wf["detail"].setdefault("milestones_approved", [])
    if milestone in approved:
        return  # idempotent
    evs = store.events(project_id=wf["project_id"], name="milestone_meeting", limit=500)
    met = any(e.detail.get("workflow") == wf_id and e.detail.get("milestone") == milestone for e in evs)
    if not met:
        raise InvalidTransition("milestone approval requires the milestone meeting")
    if not approver:
        raise InvalidTransition("every approval names its approver")
    approved.append(milestone)
    store.update_workflow(wf_id, detail={"milestones_approved": approved})
    store.add_event(
        "milestone_approved",
        wf["project_id"],
        {"workflow": wf_id, "milestone": milestone, "approver": approver},
    )


def goal_close(store: AgendaStore, wf_id: int, approver: str, narrative: str) -> None:
    """Goal done: every milestone approved, then the Narrator closes it
    with the narrative (ledgered)."""
    wf = _wf(store, wf_id)
    if wf["stage"] != "in_progress":
        raise InvalidTransition("the goal closes from in_progress")
    milestones = wf["detail"].get("milestones", {})
    approved = wf["detail"].get("milestones_approved", [])
    missing = [m for m in milestones if m not in approved]
    if missing:
        raise InvalidTransition(f"unapproved milestones block the goal: {missing}")
    if not approver:
        raise InvalidTransition("every approval names its approver")
    store.update_workflow(wf_id, stage="done", approver=approver, detail={"narrative": narrative})
    store.add_event(
        "goal_approved",
        wf["project_id"],
        {"workflow": wf_id, "approver": approver, "narrative": narrative},
    )


def emergency_help(store: AgendaStore, wf_id: int, identity: str, reason: str) -> None:
    """Any identity may raise an owner-help meeting at any time
    (priority HITL card) — MRM36's 'Worker asks for help', first-class."""
    wf = _wf(store, wf_id)
    if not identity:
        raise InvalidTransition("the help request needs the raising identity")
    store.add_event(
        "emergency_help_requested",
        wf["project_id"],
        {"workflow": wf_id, "identity": identity, "reason": reason},
    )
