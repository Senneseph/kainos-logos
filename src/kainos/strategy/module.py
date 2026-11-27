"""StrategyModule — the argument-strategy board (M3.6 / S3, ADR-0034).

The owner's argument strategies — the moves that appeal to common,
jury-sensitive issues that transcend legal doctrine — as a versioned
board of strategy cards on its OWN board, separate from the doctrine
board (the codex), never merged with it.

The learning loop is the platform's promotion discipline applied to
rhetoric: a strategy is a hypothesis until it is used and the outcome
observed; a win makes promotion AVAILABLE; only the owner's explicit
promotion (evidence: the logged win) makes it real; a backfire is
recorded as learned-AGAINST — which is what makes the learning honest
instead of sycophantic. The bridge LLM (S5) may PROPOSE strategies
(untrusted ingest class `model-proposal`; it may propose, the owner
decides — a proposal never leads); it may never add or promote them.

No wall clock: every date is the caller's as_of (twin runs are
byte-identical).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, ClassVar

from kainos.codex.models import (
    Assertion,
    Context,
    EpistemicState,
    Provenance,
    Source,
    TermRef,
)
from kainos.module.base import Board, CapabilityGap, Module
from kainos.module.manifest import Manifest

from .store import StrategyError, StrategyStore

STRATEGY_MODULE_ID = "strategy"
DEFAULT_DB = Path("data/strategy.sqlite")


def _as_of(payload: dict) -> str:
    v = payload.get("as_of")
    if not v or not isinstance(v, str):
        raise CapabilityGap(
            "strategy: as_of (an ISO date) is required — the module "
            "keeps no wall clock of its own")
    return v


class StrategyModule(Module):
    """Strategy cards + outcomes as promotion evidence."""

    manifest: ClassVar[Manifest] = Manifest.from_dict({
        "schema": "kainos/module/1",
        "module_id": "strategy",
        "version": "1.0.0",
        "title": "Argument-strategy board (M3.6)",
        "description": (
            "The owner's argument strategies as versioned strategy "
            "cards on their own board, separate from the doctrine "
            "board (the codex) and never merged with it. Outcomes "
            "(win / loss / backfire / inconclusive) are the promotion "
            "evidence: a strategy is a hypothesis until used, a win "
            "makes promotion available, only the owner promotes (on "
            "the logged win), and a backfire is learned against. The "
            "bridge LLM proposes via the untrusted model-proposal "
            "class and never leads. Local-only SQLite ledger; no wall "
            "clock; deterministic."
        ),
        "board": {"prefix": "strategy"},
        "ingests": [
            {"kind": "strategy-card", "trust": "trusted",
             "description": "An owner-declared strategy card — the "
                            "owner's own argument move, stated as a "
                            "hypothesis until outcomes say otherwise."},
            {"kind": "model-proposal", "trust": "untrusted",
             "description": "A bridge-LLM proposal (untrusted, "
                            "host-capped): may propose a strategy, "
                            "never add or promote one — a proposal is "
                            "a hypothesis of the lowest rank until the "
                            "owner adopts it and an outcome proves it."},
        ],
        "capabilities": [
            {"name": "add_strategy", "relation": "strategy_added",
             "description": "Payload {situation_class, move, "
                            "principle_tags[], doctrine_refs[], "
                            "target_tribunal, as_of, id?}; declare an "
                            "owner strategy card (ingest class "
                            "strategy-card; status hypothesis). "
                            "Idempotence: re-adding the same card is a "
                            "named error — cards are versions, and a "
                            "superseded move gets a new id."},
            {"name": "propose_strategy", "relation": "strategy_proposed",
             "description": "Payload {situation_class, move, "
                            "principle_tags[], doctrine_refs[], "
                            "target_tribunal, proposer, as_of, id?}; "
                            "the untrusted lane (ingest class "
                            "model-proposal): the bridge LLM may "
                            "propose; the card lands as status "
                            "proposed and cannot be promoted until an "
                            "outcome proves it."},
            {"name": "record_outcome", "relation": "outcome_recorded",
             "description": "Payload {strategy, used_when, against, "
                            "result: win|loss|backfire|inconclusive, "
                            "note?, as_of}; the evidence ledger. A "
                            "backfire sets the card to backfired "
                            "(learned against); the first non-backfire "
                            "outcome of a fresh card sets it to "
                            "tested. Promotion is never automatic."},
            {"name": "promote_strategy", "relation": "strategy_promoted",
             "description": "Payload {strategy, as_of}; the owner's "
                            "call — refused (named gap) unless a win "
                            "outcome is logged. Promotion stands on "
                            "the outcome ledger, not the card's "
                            "pleasantness."},
            {"name": "strategy_card", "relation": "strategy_state",
             "description": "Payload {strategy}; the full card: "
                            "outcomes, and the explicit doctrine/"
                            "strategy separation (codex citations vs "
                            "the owner's rhetoric — different kinds "
                            "of fact, never merged in an answer)."},
            {"name": "strategies", "relation": "strategy_list",
             "description": "Payload {}; the board's cards."},
        ],
        "provenance": {"author": "senneseph", "license": "MIT"},
    })

    def __init__(self, db: str | Path | None = None, **_: object) -> None:
        self._db_path = Path(db) if db else DEFAULT_DB
        self._store: StrategyStore | None = None

    def _store_handle(self) -> StrategyStore:
        if self._store is None:
            self._store = StrategyStore(self._db_path)
        return self._store

    # -- module/1 surface --------------------------------------------------
    def initialize(self, board: Board) -> None:
        # no pin assertions: the strategy board is self-contained
        # (its doctrine_refs point AT the codex; they are validated
        # there, not restated here)
        del board

    def provide(self, capability: str, payload: dict[str, Any],
                board: Board) -> list[Assertion]:
        cap = self.manifest.capability(capability)
        if cap is None:
            raise CapabilityGap(
                f"strategy: capability {capability!r} not declared")
        try:
            data = self._dispatch(capability, payload)
        except StrategyError as e:
            # the uniform boundary contract: every capability failure
            # is a CapabilityGap (the ledger's named refusals included)
            raise CapabilityGap(str(e)) from e
        return [self._respond(cap, board, data)]

    def _dispatch(self, capability: str, payload: dict) -> dict:
        if capability == "strategies":
            return {"strategies": self._store_handle().list_strategies()}
        if capability == "add_strategy":
            return self._add(payload, "owner")
        if capability == "propose_strategy":
            if not payload.get("proposer"):
                raise CapabilityGap(
                    "strategy: propose_strategy needs 'proposer' "
                    "(whoever proposed — the lane is provenanced)")
            return self._add(payload, f"model://{payload['proposer']}",
                             status="proposed")
        if capability == "record_outcome":
            return self._outcome(payload)
        if capability == "promote_strategy":
            return self._promote(payload)
        if capability == "strategy_card":
            return self._card(payload)
        raise CapabilityGap(f"strategy: unhandled capability {capability!r}")

    def _add(self, payload: dict, source: str,
             status: str = "hypothesis") -> dict:
        for field in ("situation_class", "move"):
            if not payload.get(field):
                raise CapabilityGap(
                    f"strategy: needs {field!r} (situation_class, move)")
        now = _as_of(payload)
        card = self._store_handle().add_strategy(
            situation_class=str(payload["situation_class"]),
            move=str(payload["move"]),
            principle_tags=[str(t) for t in
                            payload.get("principle_tags") or []],
            doctrine_refs=[str(r) for r in
                           payload.get("doctrine_refs") or []],
            target_tribunal=str(payload.get("target_tribunal") or "any"),
            source=source,
            declared=now,
            explicit_id=payload.get("id"),
            status=status)
        return {"strategy": card}

    def _outcome(self, payload: dict) -> dict:
        sid = payload.get("strategy")
        if not sid:
            raise CapabilityGap("strategy: record_outcome needs 'strategy'")
        for field in ("used_when", "against", "result"):
            if not payload.get(field):
                raise CapabilityGap(
                    f"strategy: record_outcome needs {field!r}")
        now = _as_of(payload)
        row = self._store_handle().record_outcome(
            str(sid), str(payload["used_when"]), str(payload["against"]),
            str(payload["result"]), payload.get("note"), now)
        return {"outcome": row, "strategy":
                self._store_handle().get_strategy(str(sid))}

    def _promote(self, payload: dict) -> dict:
        sid = payload.get("strategy")
        if not sid:
            raise CapabilityGap("strategy: promote_strategy needs "
                                "'strategy'")
        now = _as_of(payload)
        wins = [o for o in self._store_handle().outcomes(str(sid))
                if o["result"] == "win"]
        if not wins:
            raise CapabilityGap(
                "promotion refused: no logged win outcome — a strategy "
                "is promoted on its outcome ledger, not on its "
                "pleasantness")
        card = self._store_handle().set_status(str(sid), "promoted", now)
        return {"strategy": card, "evidence": wins}

    def _card(self, payload: dict) -> dict:
        sid = payload.get("strategy")
        if not sid:
            raise CapabilityGap("strategy: strategy_card needs 'strategy'")
        return self._store_handle().card(str(sid))

    def _respond(self, cap, board: Board, data: dict) -> Assertion:
        body = hashlib.sha256(
            json.dumps(data, sort_keys=True, default=str)
            .encode("utf-8")).hexdigest()[:12]
        return Assertion(
            id=f"strategy-{cap.name}-{body}",
            subject=TermRef(id="strategy"),
            relation=TermRef(id=cap.relation),
            object=TermRef(id=f"{cap.relation}:{body}"),
            status=EpistemicState.candidate,
            context=Context(data=data),
            provenance=Provenance(
                source=Source(uri=board.uri() + f"/ops/{cap.name}"),
                observer="strategy-adapter",
            ),
        )
