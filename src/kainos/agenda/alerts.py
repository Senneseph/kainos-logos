"""HITL cards + the Pomodoro activity layer (02 §6).

**The HITL card contract:** ``{what, options[], context}`` — a card means
action is required; no card means nothing is. Five alert classes:

- ``proposal_approval`` — a workflow proposal awaiting the owner seat
- ``emergency_meeting`` — an identity raised owner-help (priority)
- ``activity_overrun`` — a Pomodoro window elapsed: finish / extend /
  reschedule
- ``milestone_complete`` — a milestone is approved and awaiting review
- ``deadline_at_risk`` — a deadline (from the cases workstream) is
  approaching

**The rule the bench tests:** every class fires **exactly once** per
fixture and never twice — the failure mode is a *missed* alert (or a
duplicate that trains the owner to ignore the phone). Firing is
idempotent by a stable key per (project, class, subject): re-ticking,
re-proposing, and re-emitting the same condition open no second card.
Decisions are ledgered and one-shot: a decided card cannot be decided
again.

The clock is injected (``now()``), so the whole layer is deterministic
and testable; the server (``agenda serve``) supplies the real clock.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from kainos.agenda.model import AgendaEvent
from kainos.agenda.store import AgendaStore

__all__ = [
    "ALERT_CLASSES",
    "ActivityEngine",
    "AlertEngine",
    "AlertError",
    "CardSync",
    "HitlCard",
]

ALERT_CLASSES = (
    "proposal_approval",
    "emergency_meeting",
    "activity_overrun",
    "milestone_complete",
    "deadline_at_risk",
    "cr_escalation",  # an escalated inter-project change request (02 §4)
)

POMODORO_SECONDS = 25 * 60


class AlertError(Exception):
    """A handled alert-layer violation (double decision, unknown card)."""


@dataclass(frozen=True)
class HitlCard:
    what: str
    options: tuple[str, ...]
    context: str
    card_class: str
    key: str = ""
    project_id: str = ""


class AlertEngine:
    """Opens/decides HITL cards over the ledger. ``now`` is injected."""

    def __init__(self, store: AgendaStore, now: Callable[[], float] | None = None) -> None:
        self._store = store
        self._now = now or (lambda: 0.0)

    # -------------------------------------------------------------- cards

    def open_card(
        self,
        project_id: str,
        what: str,
        options: list[str] | tuple[str, ...],
        context: str,
        card_class: str,
        key: str,
    ) -> int | None:
        """Open a card unless a card with the same (project, class, key)
        exists in ANY state (open OR decided) — then return None. This is
        the once rule: a key fires exactly once, ever, so restarts
        reconcile without re-alerting."""
        if card_class not in ALERT_CLASSES:
            raise AlertError(f"unknown alert class {card_class!r}")
        if not options:
            raise AlertError("a card needs options")
        for c in self._store.hitl_cards(project_id=project_id):
            if c["card_class"] == card_class and c["key"] == key:
                return None
        cid = self._store.hitl_open(project_id, what, list(options), context, card_class, key)
        self._store.add_event(
            "hitl_card_opened",
            project_id,
            {"card": cid, "class": card_class, "key": key, "what": what, "options": list(options)},
        )
        return cid

    def decide(self, card_id: int, option: str, by: str) -> None:
        card = self._store.hitl_get(card_id)
        if card is None:
            raise AlertError(f"no card {card_id}")
        if card["status"] != "open":
            raise AlertError(f"card {card_id} already decided")
        if option not in card["options"]:
            raise AlertError(f"option {option!r} not on the card")
        if not by:
            raise AlertError("a decision names its decider")
        # escalation cards decide their change request first (the request
        # is the primary fact; the card is its queue entry). Propagation
        # runs here — the single choke point for card decisions — so every
        # surface (HTTP, future CLI) gets the same behavior.
        if card["card_class"] == "cr_escalation":
            import re as _re

            m = _re.match(r"cr-(\d+)$", card["key"])
            if m:
                from kainos.agenda.change_requests import owner_decided as _cr_owner_decided

                _cr_owner_decided(self._store, int(m.group(1)), option, by)
        self._store.hitl_decide(card_id, option, by)
        self._store.add_event(
            "hitl_card_decided",
            card["project_id"],
            {"card": card_id, "class": card["card_class"], "key": card["key"], "decision": option, "by": by},
        )

    def open_cards(self, project_id: str | None = None) -> list[dict[str, Any]]:
        return self._store.hitl_cards(project_id=project_id, status="open")


class ActivityEngine:
    """Pomodoro-style activity windows over tasks. ``now`` is injected
    (epoch seconds); ``tick`` is idempotent — each window fires its
    overrun card exactly once."""

    def __init__(
        self,
        store: AgendaStore,
        alerts: AlertEngine,
        now: Callable[[], float] | None = None,
        duration: int = POMODORO_SECONDS,
    ) -> None:
        self._store = store
        self._alerts = alerts
        self._now = now or (lambda: 0.0)
        self._duration = duration

    def start(self, project_id: str, task_ref: str, identity: str, at: float | None = None) -> int:
        started = self._now() if at is None else at
        aid = self._store.activity_open(project_id, task_ref, identity, started, self._duration)
        self._store.add_event(
            "activity_started",
            project_id,
            {"activity": aid, "task": task_ref, "identity": identity, "started": started, "duration": self._duration},
        )
        return aid

    def tick(self) -> list[int]:
        """Fire overrun cards for every running window that has elapsed
        and not yet alerted. Returns the newly opened card ids (empty on
        a repeat tick — the once rule)."""
        now = self._now()
        opened: list[int] = []
        for a in self._store.activities(status="running"):
            if a["alerted"] or now < a["started"] + a["duration"]:
                continue
            self._store.activity_alert(a["id"])
            cid = self._alerts.open_card(
                a["project_id"],
                f"activity overrun: {a['task_ref']} ({a['identity']})",
                ["finish", "extend", "reschedule"],
                f"window: {a['duration']}s from {a['started']}; now {now}; pick finish / extend / reschedule",
                "activity_overrun",
                key=f"activity:{a['id']}:w{a['window']}",
            )
            self._store.add_event(
                "activity_alerted",
                a["project_id"],
                {"activity": a["id"], "task": a["task_ref"], "card": cid, "window": a["window"]},
            )
            if cid is not None:
                opened.append(cid)
        return opened

    def resolve(self, card_id: int, option: str, by: str, reschedule_at: float | None = None) -> None:
        """finish -> the window closes; extend -> a new window starts now
        (it may alert once, for itself); reschedule -> a new window starts
        at ``reschedule_at``."""
        card = self._store.hitl_get(card_id)
        if card is None or card["card_class"] != "activity_overrun":
            raise AlertError(f"card {card_id} is not an activity card")
        aid = int(card["key"].split(":")[1])
        a = self._store.activity_get(aid)
        if a is None:
            raise AlertError(f"no activity {aid}")
        self._alerts.decide(card_id, option, by)
        now = self._now()
        if option == "finish":
            self._store.activity_close(aid, "finished")
            self._store.add_event("activity_finished", a["project_id"], {"activity": aid, "task": a["task_ref"], "by": by})
        elif option == "extend":
            self._store.activity_extend(aid, now)
            self._store.add_event(
                "activity_extended",
                a["project_id"],
                {"activity": aid, "task": a["task_ref"], "window": a["window"] + 1, "by": by},
            )
        elif option == "reschedule":
            at = self._now() if reschedule_at is None else reschedule_at
            self._store.activity_reschedule(aid, at)
            self._store.add_event(
                "activity_rescheduled",
                a["project_id"],
                {"activity": aid, "task": a["task_ref"], "at": at, "window": a["window"] + 1, "by": by},
            )
        else:
            raise AlertError(f"unknown option {option!r}")


class CardSync:
    """Event-driven card opening: new ledger events become HITL cards.

    This is where the once rule lives for the event classes — each event
    opens at most one card, keyed by the event's own identity:

    - ``workflow_proposed``      -> ``proposal_approval``
      (key ``wf:<id>:proposal`` — one card per workflow, ever)
    - ``emergency_help_requested`` -> ``emergency_meeting``
      (key ``wf:<id>:help:<event-id>`` — one card per help event)
    - ``milestone_approved``     -> ``milestone_complete``
      (key ``wf:<id>:ms:<milestone>`` — one card per milestone)
    - ``activity_overrun``       -> handled by :class:`ActivityEngine.tick`
    - ``deadline_at_risk``       -> opened via :meth:`deadline_card` (the
      cases workstream feeds deadlines; the key is the deadline itself)

    ``sync`` is idempotent: the same event never opens a second card
    (the key exists in the ledger), and a restart reopens nothing that
    already has a card — reconciliation from the ledger, not a cursor
    that can be lost."""

    def __init__(self, store: AgendaStore, alerts: AlertEngine) -> None:
        self._store = store
        self._alerts = alerts
        # The cursor starts at 0: the FIRST sync() is a full reconcile
        # from the ledger (restart-safe — cards for events that predate
        # this instance are opened now); later sync() calls are
        # incremental only. The once rule itself comes from the key
        # check in open_card, so a reconcile never double-alerts.
        self._last = 0

    def _candidates(self, after_id: int = 0) -> list[AgendaEvent]:
        """Ledger events that can open a card, oldest first."""
        out = []
        for name in ("workflow_proposed", "emergency_help_requested", "milestone_approved"):
            for e in self._store.events(name=name, limit=2000):
                if e.id > after_id:
                    out.append(e)
        out.sort(key=lambda e: e.id)
        return out

    def _open_for(self, e: AgendaEvent) -> int | None:
        d = e.detail
        if e.name == "workflow_proposed":
            wf = d.get("workflow", 0)
            return self._alerts.open_card(
                e.project_id,
                f"approve proposal: {d.get('title', '?')}",
                ["approve", "modify", "reject"],
                f"proposed by {d.get('proposer', '?')}; workflow {wf}",
                "proposal_approval",
                key=f"wf:{wf}:proposal",
            )
        if e.name == "emergency_help_requested":
            wf = d.get("workflow", 0)
            return self._alerts.open_card(
                e.project_id,
                f"owner help requested by {d.get('identity', '?')}",
                ["hold a meeting now", "acknowledge"],
                str(d.get("reason", "")),
                "emergency_meeting",
                key=f"wf:{wf}:help:{e.id}",
            )
        if e.name == "milestone_approved":
            wf = d.get("workflow", 0)
            ms = d.get("milestone", "?")
            return self._alerts.open_card(
                e.project_id,
                f"milestone complete: {ms}",
                ["review", "approve as-is"],
                f"approved by {d.get('approver', '?')}; workflow {wf}",
                "milestone_complete",
                key=f"wf:{wf}:ms:{ms}",
            )
        return None

    def sync(self) -> list[int]:
        """Open cards for events newer than the last sync; returns the
        newly opened card ids (empty on a repeat sync — the once rule).
        The first call reconciles the whole ledger; a restarted service
        reopens nothing that already has a card (key check)."""
        opened: list[int] = []
        for e in self._candidates(self._last):
            cid = self._open_for(e)
            if cid is not None:
                opened.append(cid)
            self._last = max(self._last, e.id)
        return opened

    def deadline_card(self, project_id: str, deadline: str, due: float, now: float, window: float = 24 * 3600) -> int | None:
        """The cases workstream's feed-in: a deadline within its window
        gets exactly one card (keyed by the deadline itself)."""
        if now < due - window:
            return None
        return self._alerts.open_card(
            project_id,
            f"deadline at risk: {deadline}",
            ["work it now", "replan"],
            f"due {due}; now {now}; window {window:.0f}s",
            "deadline_at_risk",
            key=f"deadline:{deadline}",
        )


def deadline_risk_sync(store: AgendaStore, alerts: AlertEngine, now: float, window: float = 24 * 3600) -> list[int]:
    """The store-driven feed-in for ``deadline_at_risk``: every open
    deadline row inside its window gets exactly one card, keyed
    ``deadline:<label>@<due>`` — so a rescheduled deadline (new due)
    may fire once, for itself, while the same row never re-fires.
    Called from the serve tick loop and the cases workstream's
    deadline facts feed here when S3 lands."""
    opened: list[int] = []
    for d in store.deadlines(status="open"):
        if now < d["due"] - window:
            continue
        cid = alerts.open_card(
            d["project_id"],
            f"deadline at risk: {d['label']}",
            ["work it now", "replan"],
            f"due {d['due']}; now {now}; effort {d['effort_s']}s; window {window:.0f}s",
            "deadline_at_risk",
            key=f"deadline:{d['label']}@{d['due']}",
        )
        if cid is not None:
            opened.append(cid)
    return opened
