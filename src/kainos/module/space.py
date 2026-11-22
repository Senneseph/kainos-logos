"""Space — an imagination space (ADR-0020): the ONLY router between modules.

An :class:`Space` hosts any number of installed modules and mediates
EVERYTHING that crosses a board boundary:

* **install / rollback** (D1/D5) — install is idempotent on full manifest
  digest (re-installing the same module version is a no-op; a different
  digest is a reject, not a silent replace). Rollback is always reversible
  in the safe direction: the module's seat and store are removed, and every
  cross-module assertion that module fed to other boards is retracted
  (capped to ``obsolete`` with recorded evidence — P9, never silently
  deleted). Other modules' own facts are untouched.
* **grant / revoke** (D3) — owner consent, directional, prospective
  (revoking stops FUTURE interactions; already-delivered candidates stay
  visible as candidates until retracted).
* **ask** (D3/D4) — a routed capability call: the target module answers
  using only its own board; the Space scopes the response (the relation
  must equal the advertised capability's relation), re-stamps every
  response assertion (candidate cap, cross-module provenance
  ``module://{id}/{version}/{capability}``, origin context), and applies it
  to the REQUESTER's board. Refusals are first-class
  :class:`CapabilityGapResult` outcomes naming the gap (P11) — the space
  never guesses.
* **ingest** (D3) — host-side document routing: the kind must be declared
  in the target manifest, and ``untrusted`` ingests are capped to
  ``candidate`` AFTER the module returns (host enforces, module declares).

Cross-module facts arrive as ``candidate`` assertions only (D4): duration
between boards is established by the receiving module's own rules, never by
the exchange itself. Contradictions arrive preserved and are surfaced by
the reconciler — never averaged (P6).

Determinism (P8, ADR-0016 discipline): the Space keeps no wall clock and no
randomness; ids are content-derived (``canonical_json``); twin runs of the
same narrative produce byte-identical :meth:`dump` output. The append-only
ledger (:meth:`ledger`) is the inspectable evidence chain (P9).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from kainos.codex.memory import InMemoryCodexStore
from kainos.codex.models import Assertion, Context, EpistemicState, Provenance, Source
from kainos.codex.store import CodexStore

from .base import Board, CapabilityGap, Module, SpaceViolation
from .manifest import Manifest


class IngestNotDeclaredError(SpaceViolation):
    """The document kind is not declared in the module manifest (P11): a
    named refusal, never a guess."""


@dataclass(frozen=True)
class CapabilityGapResult:
    """A first-class refusal with the name of the gap and the nearest
    advertised surface (P11 / ADR-0011) — never a silent failure."""

    capability: str
    advertised: tuple[str, ...]
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "capability": self.capability,
            "advertised": list(self.advertised),
            "reason": self.reason,
        }


@dataclass(frozen=True)
class Interaction:
    """The outcome of one routed capability call (P9: inspectable)."""

    ok: bool
    requester: str
    target: str
    capability: str
    assertion_ids: tuple[str, ...]
    skipped: int
    reason: str | None
    gap: CapabilityGapResult | None
    seq: int

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "ok": self.ok,
            "requester": self.requester,
            "target": self.target,
            "capability": self.capability,
            "assertion_ids": list(self.assertion_ids),
            "skipped": self.skipped,
            "reason": self.reason,
            "seq": self.seq,
        }
        if self.gap is not None:
            d["gap"] = self.gap.to_dict()
        return d


class _Seat:
    __slots__ = ("board", "manifest", "module", "store")

    def __init__(self, module: Module, store: InMemoryCodexStore, manifest: Manifest) -> None:
        self.module = module
        self.store = store
        self.manifest = manifest
        self.board = Board(store, manifest)


def _gap_advertised(manifest: Manifest, capability: str) -> tuple[str, ...]:
    """The nearest advertised capabilities for a gap message (P11: name the
    nearest viable surface)."""
    names = [c.name for c in manifest.capabilities]
    if capability in names:
        return (capability,)
    return tuple(sorted(names))


class Space:
    """One imagination space: the host environment for installed modules."""

    def __init__(self) -> None:
        self._seats: dict[str, _Seat] = {}
        self._grants: dict[tuple[str, str], bool] = {}
        self._ledger: list[dict[str, Any]] = []
        self._seq = 0

    # -- ledger / state ----------------------------------------------------

    def _log(self, op: str, **detail: Any) -> int:
        self._seq += 1
        entry: dict[str, Any] = {"seq": self._seq, "op": op}
        for k in sorted(detail):
            entry[k] = detail[k]
        self._ledger.append(entry)
        return self._seq

    def _need(self, module_id: str) -> _Seat:
        try:
            return self._seats[module_id]
        except KeyError:
            raise SpaceViolation(f"module {module_id!r} is not installed in this space") from None

    def ledger(self) -> list[dict[str, Any]]:
        """The append-only, ordered inspection ledger (P9)."""
        return list(self._ledger)

    def module_ids(self) -> list[str]:
        return sorted(self._seats)

    def stores(self) -> dict[str, CodexStore]:
        """Read view over every installed board (inspectability, P9)."""
        return {mid: seat.store for mid, seat in sorted(self._seats.items())}

    def dump(self) -> dict[str, Any]:
        """Deterministic full state: seats (id-ordered), active grants, ledger."""
        return {
            "grants": sorted(f"{a}->{b}" for (a, b), ok in self._grants.items() if ok),
            "ledger": [dict(e) for e in self._ledger],
            "seats": {mid: self._seats[mid].store.dump() for mid in sorted(self._seats)},
        }

    # -- lifecycle -----------------------------------------------------------

    def install(self, module: Module) -> str:
        """Install a module, or idempotently confirm the same one (D1/D5).

        Same manifest digest -> no-op confirmation (ledger
        ``install-idempotent``). Different digest -> reject (version
        conflict is a named failure, never a silent replace).
        """
        m = module.manifest
        if m.module_id in self._seats:
            existing = self._seats[m.module_id].manifest
            if existing.digest() != m.digest():
                self._log(
                    "install-reject",
                    module_id=m.module_id,
                    reason="manifest-digest-mismatch",
                    existing=existing.digest()[:16],
                    offered=m.digest()[:16],
                )
                raise SpaceViolation(
                    f"module {m.module_id!r} is installed with a different manifest "
                    f"digest (version conflict — roll back before re-installing)"
                )
            self._log("install-idempotent", module_id=m.module_id)
            return m.module_id
        store = InMemoryCodexStore()
        seat = _Seat(module=module, store=store, manifest=m)
        module.initialize(seat.board)  # provenance enforced by the Board
        self._seats[m.module_id] = seat
        self._log(
            "install",
            assertions=len(store.query()),
            capabilities=sorted(c.name for c in m.capabilities),
            module_id=m.module_id,
            version=m.version,
        )
        return m.module_id

    def rollback(self, module_id: str) -> None:
        """Remove a module and retract every cross-module effect it had (D5).

        Reversible in the safe direction: nothing is deleted without a
        recorded trace — cross-module assertions fed by this module are
        capped to ``obsolete`` with retract evidence in every other board,
        and the module's own store (and any grants touching it) are dropped.
        """
        seat = self._need(module_id)
        start_seq = self._log("rollback-start", module_id=module_id)
        prefix = seat.manifest.uri + "/"
        retracted = 0
        for other_id in sorted(self._seats):  # snapshot ids first
            if other_id == module_id:
                continue
            other = self._seats[other_id]
            for a in list(other.store.query()):
                prov = a.provenance
                if prov is None or prov.source is None:
                    continue
                if prov.source.uri.startswith(prefix) and a.status is not EpistemicState.obsolete:
                    other.store.update_status(
                        a.id,
                        EpistemicState.obsolete,
                        evidence=[f"retract:rollback:{module_id}@seq{start_seq}"],
                    )
                    retracted += 1
                    self._log("retract", assertion_id=a.id, into=other_id, module_id=module_id)
        voided = [
            f"{a}->{b}"
            for (a, b) in list(self._grants)
            if module_id in (a, b) and self._grants.pop((a, b), None) is not None
        ]
        for pair in sorted(voided):
            self._log("grant-void", pair=pair)
        del self._seats[module_id]
        self._log("rollback-done", module_id=module_id, retracted=retracted)

    # -- consent ---------------------------------------------------------------

    def grant(self, requester: str, target: str) -> None:
        """Owner consent: ``requester`` may consume ``target``'s advertised
        capabilities (D3). Directional; idempotent; recorded."""
        self._need(requester)
        self._need(target)
        self._grants[(requester, target)] = True
        self._log("grant", requester=requester, target=target)

    def revoke(self, requester: str, target: str) -> None:
        """Revoke consent prospectively (D3): future interactions are
        refused; delivered candidates remain (inspectable) until retracted
        by rollback."""
        self._need(requester)
        self._need(target)
        self._grants[(requester, target)] = False
        self._log("revoke", requester=requester, target=target)

    # -- routing -----------------------------------------------------------------

    def ask(
        self, requester: str, target: str, capability: str, payload: dict[str, Any]
    ) -> Interaction:
        """Route one capability call: requester -> target (consent-mediated).

        Refusals are first-class :class:`CapabilityGapResult` outcomes
        (P11): no grant, capability not advertised, or the target's own
        named capability gap. Responses are scoped to the capability's
        declared relation, re-stamped (candidate + cross-module
        provenance), and applied to the REQUESTER's board (D4).
        """
        self._need(requester)
        tseat = self._need(target)
        cap = tseat.manifest.capability(capability)
        base = {"requester": requester, "target": target, "capability": capability}
        if cap is None:
            gap = CapabilityGapResult(
                capability=capability,
                advertised=_gap_advertised(tseat.manifest, capability),
                reason="capability-not-advertised",
            )
            self._log("interact-reject", **base, reason="capability-not-advertised")
            return Interaction(ok=False, assertion_ids=(), skipped=0, **base,
                               reason="capability-not-advertised", gap=gap,
                               seq=self._log("interact-done", **base, ok=False))
        if not self._grants.get((requester, target), False):
            gap = CapabilityGapResult(
                capability=capability, advertised=(capability,), reason="no-grant"
            )
            self._log("interact-reject", **base, reason="no-grant")
            return Interaction(ok=False, assertion_ids=(), skipped=0, **base,
                               reason="no-grant", gap=gap,
                               seq=self._log("interact-done", **base, ok=False))
        try:
            produced = tseat.module.provide(capability, dict(payload), tseat.board)
        except CapabilityGap as eg:
            gap = CapabilityGapResult(
                capability=capability, advertised=(capability,), reason=f"capability-gap: {eg}"
            )
            self._log("interact-reject", **base, reason="capability-gap", detail=str(eg))
            return Interaction(ok=False, assertion_ids=(), skipped=0, **base,
                               reason="capability-gap", gap=gap,
                               seq=self._log("interact-done", **base, ok=False))
        rseat = self._need(requester)
        new: list[str] = []
        skipped = 0
        for a in sorted(produced, key=lambda x: x.id):
            if a.relation.id != cap.relation:
                self._log(
                    "interact-violation",
                    **base,
                    relation=a.relation.id,
                    allowed=cap.relation,
                )
                raise SpaceViolation(
                    f"module {target!r} responded with relation {a.relation.id!r} "
                    f"outside its advertised capability {capability!r} "
                    f"(declared {cap.relation!r})"
                )
            stamped = self._stamp_cross(a, tseat.manifest, capability, requester)
            try:
                rseat.store.get(stamped.id)
                skipped += 1
                self._log("interact-idempotent", **base, assertion_id=stamped.id)
            except KeyError:
                rseat.store.add(stamped)
                new.append(stamped.id)
        ok_seq = self._log(
            "interact",
            **base,
            new=len(new),
            skipped=skipped,
        )
        return Interaction(ok=True, assertion_ids=tuple(new), skipped=skipped,
                           reason=None, gap=None, **base, seq=ok_seq)

    def _stamp_cross(
        self, a: Assertion, tman: Manifest, capability: str, requester: str
    ) -> Assertion:
        """Re-stamp a cross-module response: candidate cap, cross provenance,
        origin context (D4) — the fact stays traceable to the module that
        produced it (P9)."""
        origin_uri = ""
        origin_observer = ""
        evidence = list(a.provenance.evidence) if a.provenance is not None else []
        if a.provenance is not None:
            origin_uri = a.provenance.source.uri if a.provenance.source is not None else ""
            origin_observer = a.provenance.observer
            if origin_uri:
                evidence.append(f"origin-source:{origin_uri}")
            if origin_observer:
                evidence.append(f"origin-observer:{origin_observer}")
        context = Context(
            data={
                **a.context.data,
                "origin_module": tman.module_id,
                "origin_version": tman.version,
                "space_capability": capability,
                "space_requester": requester,
            }
        )
        provenance = Provenance(
            source=Source(uri=f"{tman.uri}/{capability}", authority="space-exchange"),
            observer="space",
            derived=True,
            evidence=evidence,
        )
        return replace(a, status=EpistemicState.candidate, context=context, provenance=provenance)

    def ingest(self, module_id: str, kind: str, doc_id: str, doc_text: str) -> list[str]:
        """Route one document into a module's board (host-side, D3).

        The kind must be declared in the module manifest (named refusal
        otherwise, P11). For ``untrusted`` kinds the host caps every created
        assertion to ``candidate`` AFTER the module returns — a misbehaving
        module cannot establish from an untrusted document (P1).
        """
        seat = self._need(module_id)
        decl = seat.manifest.ingest(kind)
        if decl is None:
            self._log(
                "ingest-reject",
                module_id=module_id,
                kind=kind,
                reason="kind-not-declared",
            )
            raise IngestNotDeclaredError(
                f"ingest kind {kind!r} is not declared by module {module_id!r} "
                f"(declared: {sorted(i.kind for i in seat.manifest.ingests)})"
            )
        ids = tuple(seat.module.ingest(kind, doc_id, doc_text, seat.board))
        capped = 0
        if decl.trust == "untrusted":
            for aid in ids:
                a = seat.store.get(aid)
                if a.status is not EpistemicState.candidate:
                    seat.store.update_status(
                        aid, EpistemicState.candidate,
                        evidence=[f"capped:untrusted-ingest:{doc_id}"],
                    )
                    capped += 1
                    self._log("ingest-cap", assertion_id=aid, kind=kind, module_id=module_id)
        self._log(
            "ingest",
            assertions=len(ids),
            capped=capped,
            doc_id=doc_id,
            kind=kind,
            module_id=module_id,
        )
        return list(ids)
