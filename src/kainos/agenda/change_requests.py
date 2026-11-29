"""Inter-project change requests — FOSS-style, ledgered (02 §4).

One project's agent asks another project to make a change ("add a
priority field to acquire()", "expose the WebAX registry over
/v1"). The **recipient** decides — within its autonomy rules (its
manifest's standing permissions). A decision it cannot make on its
own standing is **escalated** to the owner seat as a HITL card; the
owner's card decision then decides the request. Ambiguity is never
resolved by guessing (P11): a named escalation is the only other
exit.

Every transition is a ledger event (``cr_*``), so the whole
negotiation is inspectable on the ``/api/events`` stream like any
other fact of the world — and every consumer (PWA, Kanboard mirror,
projectors, monitors) sees the same history.

States::

    filed ──> acknowledged ──> accepted ──> resolved(ref)
                       │  └────> rejected   (terminal)
                       │  └────> deferred   (terminal)
    (filed|acknowledged|escalated) ──> escalated ──(owner card)──>
                                       accepted | rejected | deferred
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from kainos.agenda.store import AgendaStore

__all__ = [
    "CR_DECISIONS",
    "CR_STATES",
    "InvalidTransition",
    "acknowledge",
    "decide",
    "escalate",
    "file",
    "get",
    "list_requests",
    "owner_decided",
    "resolve",
]

CR_STATES = ("filed", "acknowledged", "accepted", "rejected", "deferred", "escalated", "resolved")
CR_DECISIONS = ("accepted", "rejected", "deferred")

#: who may move the request from each state (to-state -> allowed from-states)
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "acknowledged": ("filed",),
    "accepted": ("acknowledged", "escalated"),
    "rejected": ("acknowledged", "escalated"),
    "deferred": ("acknowledged", "escalated"),
    "resolved": ("accepted",),
    "escalated": ("filed", "acknowledged"),
}

_OPEN_CARD = Callable[
    [str, str, list[str], str, str, str],
    int | None,
]  # (project, what, options, context, card_class, key) -> card_id | None


class InvalidTransition(Exception):
    """A change-request invariant violation — refused, never silently
    skipped (the recipient's autonomy rules are the only other
    authority)."""


def _cr(store: AgendaStore, cr_id: int) -> dict[str, Any]:
    cr = store.get_change_request(cr_id)
    if cr is None:
        raise InvalidTransition(f"no change request {cr_id}")
    return cr


def file(
    store: AgendaStore,
    from_project: str,
    to_project: str,
    subject: str,
    body: str = "",
    refs: list[str] | tuple[str, ...] = (),
) -> int:
    """A sender agent files a request against another project. The
    request names both projects — the ledger row is the audit record."""
    if not from_project or from_project == to_project:
        raise InvalidTransition("a change request crosses a project boundary")
    if not to_project:
        raise InvalidTransition("a change request names its target project")
    if not subject:
        raise InvalidTransition("a change request needs a subject")
    cr_id = store.add_change_request(from_project, to_project, subject, body, list(refs))
    store.add_event(
        "cr_filed",
        to_project,
        {"cr": cr_id, "from": from_project, "subject": subject, "refs": list(refs)},
    )
    return cr_id


def acknowledge(store: AgendaStore, cr_id: int, by: str) -> None:
    """The recipient agent takes the request up (a named identity)."""
    cr = _cr(store, cr_id)
    if cr["state"] not in _TRANSITIONS["acknowledged"]:
        raise InvalidTransition(f"cannot acknowledge a {cr['state']} request")
    if not by:
        raise InvalidTransition("an acknowledgement names its identity")
    store.set_change_request(cr_id, state="acknowledged")
    store.add_event("cr_acknowledged", cr["to_project"], {"cr": cr_id, "by": by})


def decide(store: AgendaStore, cr_id: int, decision: str, note: str = "", by: str = "") -> None:
    """The recipient decides — on its own standing permissions
    (from ``acknowledged``) or via an owner-escalation decision
    (from ``escalated``). Every decision names its decider."""
    if decision not in CR_DECISIONS:
        raise InvalidTransition(f"decision {decision!r} is not one of {CR_DECISIONS}")
    cr = _cr(store, cr_id)
    if cr["state"] not in _TRANSITIONS[decision]:
        raise InvalidTransition(f"cannot {decision} a {cr['state']} request")
    if not by:
        raise InvalidTransition("every decision names its decider")
    store.set_change_request(cr_id, state=decision, decided_by=by, decision_note=note)
    store.add_event(
        f"cr_decided",
        cr["to_project"],
        {"cr": cr_id, "decision": decision, "note": note, "by": by},
    )


def resolve(store: AgendaStore, cr_id: int, ref: str, by: str = "") -> None:
    """An accepted request is closed by the change that implements it
    (a commit, a task, a workflow — a named ref, never a bare claim)."""
    cr = _cr(store, cr_id)
    if cr["state"] not in _TRANSITIONS["resolved"]:
        raise InvalidTransition(f"cannot resolve a {cr['state']} request")
    if not ref:
        raise InvalidTransition("a resolution names the change that made it so")
    if not by:
        raise InvalidTransition("a resolution names its closer")
    store.set_change_request(cr_id, state="resolved", resolution_ref=ref)
    store.add_event("cr_resolved", cr["to_project"], {"cr": cr_id, "ref": ref, "by": by})


def escalate(
    store: AgendaStore,
    cr_id: int,
    reason: str,
    by: str,
    open_card: _OPEN_CARD,
) -> int | None:
    """The recipient cannot decide within its autonomy rules — a named
    escalation to the owner seat. Opens a HITL card (the owner's queue,
    every surface sees it); the card's options ARE the decisions.
    Returns the card id (None when the once-rule already holds a card
    for this key)."""
    cr = _cr(store, cr_id)
    if cr["state"] not in _TRANSITIONS["escalated"]:
        raise InvalidTransition(f"cannot escalate a {cr['state']} request")
    if not reason:
        raise InvalidTransition("an escalation names its reason (a named gap, not a guess)")
    if not by:
        raise InvalidTransition("an escalation names its escalator")
    card_id = open_card(
        cr["to_project"],
        f"CR {cr_id}: {cr['subject']} (from {cr['from_project']})",
        list(CR_DECISIONS),
        f"change request escalated: {reason}\n\n{cr['body']}",
        "cr_escalation",
        f"cr-{cr_id}",
    )
    store.set_change_request(cr_id, state="escalated", hitl_card_id=card_id)
    store.add_event(
        "cr_escalated",
        cr["to_project"],
        {"cr": cr_id, "reason": reason, "by": by, "hitl_card": card_id},
    )
    return card_id


def owner_decided(store: AgendaStore, cr_id: int, option: str, by: str) -> None:
    """The owner decided the escalation card (via the normal
    ``/api/alerts/<id>/decide`` surface) — that decision IS the
    decision on the request."""
    cr = _cr(store, cr_id)
    if cr["state"] != "escalated":
        raise InvalidTransition(f"no owner decision on a {cr['state']} request")
    if option not in CR_DECISIONS:
        raise InvalidTransition(f"card option {option!r} is not a decision")
    store.set_change_request(cr_id, state=option, decided_by=by, decision_note=f"owner card {cr['hitl_card_id']}")
    store.add_event(
        "cr_decided",
        cr["to_project"],
        {"cr": cr_id, "decision": option, "note": f"owner card {cr['hitl_card_id']}", "by": by},
    )


def get(store: AgendaStore, cr_id: int) -> dict[str, Any] | None:
    return store.get_change_request(cr_id)


def list_requests(store: AgendaStore, state: str | None = None, project: str | None = None) -> list[dict[str, Any]]:
    return store.list_change_requests(state=state, project=project)
