"""Reference modules (ADR-0020) — the two-toys the module contract is built
against.

Deliberately tiny and deterministic (P10: start small; P8: every behavior is
checkable):

* :class:`GeoModule` — a closed country/capital board. Advertises
  ``answer_capital`` (relation ``capital_of``). No ingests.
* :class:`LedgerModule` — an empty board that ingests ``statement``
  documents (``"alice owes bob 5"`` lines, UNTRUSTED — the host caps them to
  candidate) and advertises ``provide_balance`` (relation ``balance_of``,
  derived from its own board).
* :class:`FrenchieModule` — a decoy geography module that claims
  ``france -> marseille``. Exists for exactly one purpose: to prove
  cross-module CONTRADICTIONS are preserved and surfaced (P6), never
  averaged.

These are the platform's test fixtures made honest: the same manifest +
three-verb shape carries a real module (e.g. legal-doom) unchanged.
"""

from __future__ import annotations

import re
from typing import Any, ClassVar

from kainos.codex.models import (
    Assertion,
    Context,
    EpistemicState,
    Provenance,
    Source,
    TermRef,
)

from .base import Board, CapabilityGap, Module
from .manifest import Manifest

__all__ = ["FrenchieModule", "GeoModule", "LedgerModule"]

_STATEMENT_RE = re.compile(r"^\s*([a-z]+)\s+owes\s+([a-z]+)\s+(\d+)\s*$", re.IGNORECASE)


def _manifest(d: dict[str, Any]) -> Manifest:
    return Manifest.from_dict(d)  # validated against kainos/module/1 at the boundary


def _fact(id: str, subject: str, relation: str, obj: str, uri: str,
          observer: str, status: EpistemicState = EpistemicState.established) -> Assertion:
    return Assertion(
        id=id,
        subject=TermRef(id=subject),
        relation=TermRef(id=relation),
        object=TermRef(id=obj),
        status=status,
        provenance=Provenance(source=Source(uri=uri), observer=observer),
    )


class GeoModule(Module):
    """France/Germany/Japan capitals; answers ``answer_capital``."""

    manifest: ClassVar[Manifest] = _manifest(
        {
            "schema": "kainos/module/1",
            "module_id": "geo",
            "version": "0.1.0",
            "title": "Geo (reference)",
            "description": "Closed country/capital board; answers capital_of queries.",
            "board": {"prefix": "geo"},
            "capabilities": [
                {
                    "name": "answer_capital",
                    "relation": "capital_of",
                    "description": "Payload {country}; responds with the capital_of assertion for that country.",
                }
            ],
            "ingests": [],
            "provenance": {"author": "kainos", "license": "MIT"},
        }
    )

    BASE: tuple[tuple[str, str], ...] = (("france", "paris"), ("germany", "berlin"), ("japan", "tokyo"))

    def initialize(self, board: Board) -> None:
        uri = board.uri() + "/base"
        for country, city in self.BASE:
            board.add(
                _fact(
                    id=f"geo-capital-{country}",
                    subject=f"country-{country}",
                    relation="capital_of",
                    obj=f"city-{city}",
                    uri=uri,
                    observer="geo-base",
                )
            )

    def provide(self, capability: str, payload: dict[str, Any], board: Board) -> list[Assertion]:
        if capability != "answer_capital":
            raise CapabilityGap(f"capability {capability!r} is not implemented by 'geo'")
        country = str(payload.get("country", "")).lower()
        if not country:
            raise CapabilityGap("payload missing 'country'")
        hits = [
            a
            for a in board.query(subject=f"country-{country}", relation="capital_of")
            if a.status in (EpistemicState.established, EpistemicState.disputed)
        ]
        if not hits:
            raise CapabilityGap(f"capital_of:country-{country} is not in the geo board")
        return hits


class FrenchieModule(Module):
    """Decoy geography: claims france -> marseille (P6 contradiction fixture)."""

    manifest: ClassVar[Manifest] = _manifest(
        {
            "schema": "kainos/module/1",
            "module_id": "frenchie",
            "version": "0.1.0",
            "title": "Frenchie (decoy reference)",
            "description": "Claims france -> marseille; exists to surface cross-module disputes.",
            "board": {"prefix": "frenchie"},
            "capabilities": [
                {
                    "name": "answer_capital",
                    "relation": "capital_of",
                    "description": "Payload {country}; responds with the claimed capital_of assertion.",
                }
            ],
            "ingests": [],
            "provenance": {"author": "kainos", "license": "MIT"},
        }
    )

    def initialize(self, board: Board) -> None:
        uri = board.uri() + "/base"
        board.add(
            _fact(
                id="frenchie-capital-france",
                subject="country-france",
                relation="capital_of",
                obj="city-marseille",
                uri=uri,
                observer="frenchie-base",
            )
        )

    def provide(self, capability: str, payload: dict[str, Any], board: Board) -> list[Assertion]:
        if capability != "answer_capital":
            raise CapabilityGap(f"capability {capability!r} is not implemented by 'frenchie'")
        country = str(payload.get("country", "")).lower()
        if not country:
            raise CapabilityGap("payload missing 'country'")
        hits = board.query(subject=f"country-{country}", relation="capital_of")
        if not hits:
            raise CapabilityGap(f"capital_of:country-{country} is not in the frenchie board")
        return hits


class LedgerModule(Module):
    """Ingests untrusted ``statement`` documents; balances over its own rows."""

    manifest: ClassVar[Manifest] = _manifest(
        {
            "schema": "kainos/module/1",
            "module_id": "ledger",
            "version": "0.1.0",
            "title": "Ledger (reference)",
            "description": "Ingests 'A owes B n' statement documents; answers balance_of over its own rows.",
            "board": {"prefix": "ledger"},
            "capabilities": [
                {
                    "name": "provide_balance",
                    "relation": "balance_of",
                    "description": "Payload {party}; responds with the derived net balance assertion.",
                }
            ],
            "ingests": [
                {
                    "kind": "statement",
                    "trust": "untrusted",
                    "description": "Lines of 'A owes B n'.",
                }
            ],
            "provenance": {"author": "kainos", "license": "MIT"},
        }
    )

    def initialize(self, board: Board) -> None:  # empty board; rows arrive via ingest
        return None

    def ingest(self, kind: str, doc_id: str, doc_text: str, board: Board) -> list[str]:
        if kind != "statement":
            raise CapabilityGap(f"ingest kind {kind!r} is not implemented by 'ledger'")
        uri = board.uri() + f"/ingest/{doc_id}"
        ids: list[str] = []
        for i, line in enumerate(doc_text.splitlines()):
            m = _STATEMENT_RE.match(line)
            if not m:
                continue
            debtor, creditor, amount = m.group(1).lower(), m.group(2).lower(), m.group(3)
            aid = f"ledger-{doc_id[:12]}-r{i}"
            board.add(
                Assertion(
                    id=aid,
                    subject=TermRef(id=f"party-{debtor}"),
                    relation=TermRef(id="owes"),
                    object=TermRef(id=f"party-{creditor}"),
                    status=EpistemicState.candidate,
                    context=Context(data={"amount": amount}),
                    provenance=Provenance(source=Source(uri=uri), observer="ledger-ingest"),
                )
            )
            ids.append(aid)
        return ids

    def provide(self, capability: str, payload: dict[str, Any], board: Board) -> list[Assertion]:
        if capability != "provide_balance":
            raise CapabilityGap(f"capability {capability!r} is not implemented by 'ledger'")
        party = str(payload.get("party", "")).lower()
        if not party:
            raise CapabilityGap("payload missing 'party'")
        rows = board.query(relation="owes")
        if not rows:
            raise CapabilityGap(f"balance_of:party-{party} — the ledger board has no rows")
        in_ = 0.0
        out_ = 0.0
        for a in rows:
            amt = float(a.context.data.get("amount", "0"))
            if a.object_id == f"party-{party}":
                in_ += amt
            elif a.subject.id == f"party-{party}":
                out_ += amt
        net = in_ - out_
        net_str = str(int(net)) if float(net).is_integer() else repr(net)
        return [
            Assertion(
                id=f"ledger-balance-{party}",
                subject=TermRef(id=f"party-{party}"),
                relation=TermRef(id="balance_of"),
                object=TermRef(id=f"amount-{net_str}"),
                status=EpistemicState.candidate,
                provenance=Provenance(
                    source=Source(uri=board.uri() + "/balance"),
                    observer="ledger-balance",
                    derived=True,
                ),
            )
        ]
