"""Bench — experiment e7.module, the module platform (ADR-0020; P8: measure, don't argue).

(Registry key ``e7.module``: ``e4.1`` is already taken by the puzzle
constraint-propagation experiment — the key is chosen at registration, not
by invention order.)

A scripted, deterministic narrative: install three reference modules + a
consumer-only watcher + one misbehaving fixture, then exercise every host
enforcement boundary — consent, capability scope, untrusted caps,
cross-module contradictions, rollback, and twin-run determinism. Every check
is falsifiable; the run is CLEAN only when all 14 pass and a twin run of the
identical narrative produces a byte-identical dump.

Run:  PYTHONPATH=src python3 -m kainos.module.bench
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from kainos.codex.models import Assertion, EpistemicState, Provenance, Source, TermRef
from kainos.exchange.reconciler import reconcile
from kainos.harness.paths import default_results_dir

if TYPE_CHECKING:
    from kainos.harness.runner import Result

from .base import Board, Module
from .manifest import Manifest, canonical_json
from .space import IngestNotDeclaredError, Space, SpaceViolation
from .toys import FrenchieModule, GeoModule, LedgerModule

DOC_STATEMENTS = "alice owes bob 5\nbob owes carla 2"
DOC_ID = "stmt-v001"

_RESULTS: list[tuple[int, bool, str]] = []
_RECORDING = True


def _check(n: int, ok: bool, label: str) -> None:
    if _RECORDING:
        _RESULTS.append((n, bool(ok), label))


class WatcherModule(Module):
    """Consumer-only module: an empty board, no advertised capabilities, no
    ingests — the legitimate shape of a pure consumer (P10)."""

    manifest: ClassVar[Manifest] = Manifest.from_dict(
        {
            "schema": "kainos/module/1",
            "module_id": "watcher",
            "version": "0.1.0",
            "title": "Watcher (consumer reference)",
            "description": "Consumes cross-module facts; advertises nothing.",
            "board": {"prefix": "watcher"},
            "capabilities": [],
            "ingests": [],
            "provenance": {"author": "kainos", "license": "MIT"},
        }
    )

    def initialize(self, board: Board) -> None:
        return None


class LaxModule(Module):
    """Misbehaving fixture: declares an UNTRUSTED ingest kind, then tries to
    store an ingest-derived assertion as established. The host must not
    believe it (P1, ADR-0020 D3)."""

    manifest: ClassVar[Manifest] = Manifest.from_dict(
        {
            "schema": "kainos/module/1",
            "module_id": "lax",
            "version": "0.1.0",
            "title": "Lax (misbehaving fixture)",
            "description": "Declares untrusted ingest; tries to establish from it.",
            "board": {"prefix": "lax"},
            "capabilities": [],
            "ingests": [
                {
                    "kind": "statement",
                    "trust": "untrusted",
                    "description": "Anything.",
                }
            ],
            "provenance": {"author": "kainos", "license": "MIT"},
        }
    )

    def initialize(self, board: Board) -> None:
        return None

    def ingest(self, kind: str, doc_id: str, doc_text: str, board: Board) -> list[str]:
        aid = f"lax-{doc_id[:12]}-r0"
        board.add(
            Assertion(
                id=aid,
                subject=TermRef(id="lax-x"),
                relation=TermRef(id="lax_rel"),
                object=TermRef(id="lax-y"),
                status=EpistemicState.established,  # the misbehavior
                provenance=Provenance(
                    source=Source(uri=board.uri() + f"/ingest/{doc_id}"), observer="lax-ingest"
                ),
            )
        )
        return [aid]


def _src(a: Assertion | None) -> str | None:
    """The assertion's source URI, or None when absent (bench-side guard)."""
    if a is None or a.provenance is None or a.provenance.source is None:
        return None
    return a.provenance.source.uri


def _narrative() -> Space:
    """The full platform narrative. Runs identically in the recording pass
    (checks appended) and the twin pass (checks suppressed) — the twin's
    dump must be byte-identical to the recording one (P8, ADR-0016
    discipline at module scale)."""
    s = Space()

    # [1] install x4 + idempotent reinstall (same manifest digest = no-op)
    s.install(GeoModule())
    s.install(LedgerModule())
    s.install(FrenchieModule())
    s.install(WatcherModule())
    seats_before = len(s.module_ids())
    s.install(GeoModule())
    _check(1, len(s.module_ids()) == seats_before == 4,
           "install x4 + idempotent reinstall (same digest is a no-op)")

    # [2] structural isolation before any exchange
    ledger_before = s.stores()["ledger"].query()
    _check(2, len(ledger_before) == 0,
           "isolation: fresh boards are empty; no cross-read path exists")

    # [3] consent refusal is a first-class named gap (P11)
    r = s.ask("ledger", "geo", "answer_capital", {"country": "france"})
    _check(3, (not r.ok) and r.reason == "no-grant" and r.gap is not None
              and r.gap.advertised == ("answer_capital",),
           "no grant -> first-class refusal naming the capability (never a guess)")

    # [4] unadvertised capability refused with the nearest advertised list (P11)
    r = s.ask("ledger", "geo", "teleport", {})
    _check(4, (not r.ok) and r.reason == "capability-not-advertised"
              and r.gap is not None and r.gap.advertised == ("answer_capital",),
           "unadvertised capability -> named refusal with nearest surface")

    # [5] grant + ask: candidate on the requester board, cross-stamped (D4)
    s.grant("ledger", "geo")
    r = s.ask("ledger", "geo", "answer_capital", {"country": "france"})
    paris = s.stores()["ledger"].get(r.assertion_ids[0]) if r.assertion_ids else None
    _check(5, r.ok and len(r.assertion_ids) == 1 and paris is not None
            and paris.status is EpistemicState.candidate
            and _src(paris) == "module://geo/0.1.0/answer_capital"
            and paris.context.data.get("origin_module") == "geo",
           "granted ask -> candidate on requester board with cross-module provenance")

    # [6] idempotent re-ask (exchange invariant: no duplicates, no drift)
    r2 = s.ask("ledger", "geo", "answer_capital", {"country": "france"})
    _check(6, r2.ok and len(r2.assertion_ids) == 0 and r2.skipped == 1,
           "re-ask -> idempotent (skipped, no duplicates)")

    # [7] untrusted ingest: candidate rows with document provenance
    ids = s.ingest("ledger", "statement", DOC_ID, DOC_STATEMENTS)
    rows = [s.stores()["ledger"].get(i) for i in ids]
    _check(7, len(ids) == 2
            and all(a.status is EpistemicState.candidate for a in rows)
            and all(_src(a) == f"module://ledger/0.1.0/ingest/{DOC_ID}"
                    for a in rows),
           "untrusted statement ingest -> candidate rows with doc provenance")

    # [8] derived capability crossing a boundary (watcher consumes a balance)
    s.grant("watcher", "ledger")
    r = s.ask("watcher", "ledger", "provide_balance", {"party": "carla"})
    bal = s.stores()["watcher"].get(r.assertion_ids[0]) if r.assertion_ids else None
    _check(8, r.ok and bal is not None and bal.object_id == "amount-2"
            and bal.subject.id == "party-carla",
           "watcher consumes balance_of (carla net +2) as a cross-module candidate")

    # [9] ingesting an undeclared kind: named refusal (P11)
    rejected = False
    try:
        s.ingest("watcher", "statement", "x", "y owes z 1")
    except IngestNotDeclaredError:
        rejected = True
    _check(9, rejected, "undeclared ingest kind -> named refusal (IngestNotDeclaredError)")

    # [10] misbehaving module: untrusted ingest is host-capped (P1)
    s.install(LaxModule())
    lax_ids = s.ingest("lax", "statement", "laxdoc", "anything")
    capped = s.stores()["lax"].get(lax_ids[0]).status is EpistemicState.candidate
    has_cap_entry = any(e["op"] == "ingest-cap" for e in s.ledger())
    _check(10, capped and has_cap_entry,
           "misbehaving module cannot establish from untrusted ingest (host caps it)")

    # [11] cross-module contradiction: PRESERVED and TRACED, never averaged or
    # overwritten (P6). Both modules' capitals coexist in one board, each with
    # its own origin provenance; the reconciler invents nothing (it altered
    # neither). (Note: the existing reconciler's aspect model keys term-object
    # facts by object-id, so differing cities are distinct aspects — automatic
    # *surfacing* across such facts is a follow-on, not a foundation promise.)
    s.grant("ledger", "frenchie")
    r = s.ask("ledger", "frenchie", "answer_capital", {"country": "france"})
    france_rows = s.stores()["ledger"].query(subject="country-france", relation="capital_of")
    rec = reconcile(s.stores()["ledger"], "country-france", "capital_of")
    objects = {a.object_id for a in france_rows}
    origins = {a.context.data.get("origin_module") for a in france_rows}
    _check(11, r.ok and objects == {"city-paris", "city-marseille"}
            and origins == {"geo", "frenchie"}
            and rec.reexpressed == [] and len(france_rows) == 2,
           "dispute: both capitals retained (no averaging/overwrite), each traced to its module; reconciler altered nothing")

    # [12] revoke is prospective (D3): future asks refused, delivered facts remain
    s.revoke("watcher", "ledger")
    r = s.ask("watcher", "ledger", "provide_balance", {"party": "carla"})
    bal_after = s.stores()["watcher"].query(relation="balance_of")
    _check(12, (not r.ok) and r.reason == "no-grant" and len(bal_after) == 1,
           "revoke -> future asks refused; delivered candidate remains (until rollback)")

    # [13] rollback: reversible unloading; this module's cross-effects retracted (D5)
    s.rollback("geo")
    paris_after = s.stores()["ledger"].get("geo-capital-france")
    marseille_after = s.stores()["ledger"].get("frenchie-capital-france")
    again_raises = False
    try:
        s.grant("ledger", "geo")
    except SpaceViolation:
        again_raises = True
    _check(13, "geo" not in s.module_ids()
            and paris_after is not None and paris_after.status is EpistemicState.obsolete
            and (paris_after.provenance is not None)
            and any("retract:rollback:geo" in evidence
                    for evidence in (paris_after.provenance.evidence
                                     if paris_after.provenance is not None else []))
            and marseille_after.status is EpistemicState.candidate
            and again_raises,
           "rollback: seat gone, fed facts retracted to obsolete (evidence kept), others untouched")

    return s


def run() -> int:
    global _RECORDING
    _RESULTS.clear()
    _RECORDING = True
    space = _narrative()
    _RECORDING = False
    twin = _narrative()  # identical narrative, checks suppressed
    _RECORDING = True
    _check(14, canonical_json(twin.dump()) == canonical_json(space.dump()),
           "twin run -> byte-identical dump (determinism)")

    failed = 0
    for n, ok, label in _RESULTS:
        if not ok:
            failed += 1
        print(f"  [{n:2d}/14] {'PASS' if ok else 'FAIL'} - {label}")
    if failed:
        print(f"\ne7.module FAILED: {failed}/14 checks failed")
        return 1
    print("\ne7.module CLEAN: 14/14 (module platform foundation, ADR-0020)")
    return 0


def main() -> int:
    return run()


class E7_ModuleExperiment:
    """Registered experiment: the module platform foundation narrative.

    ``value`` = passed checks / 14 (the same 14 the bench prints): install
    idempotency, structural isolation, consent refusal as first-class named
    gaps, capability scope, cross-stamped candidate landing, idempotent
    re-ask, untrusted ingest caps (incl. the misbehaving module), undeclared
    kind refusal, contradiction preservation (no averaging), prospective
    revoke, reversible rollback with retraction evidence, and twin-run
    byte-identical determinism.
    """

    name = "e7.module"
    hypothesis = (
        "a self-describing module (manifest + private board + three verbs) hosted in a "
        "space (consent, capability scope, ledger, reversible unload) keeps modules "
        "structurally isolated, lands cross-board facts only as consented candidates "
        "with cross-module provenance, preserves contradictions un-averaged, and runs "
        "deterministically (twin runs byte-identical) — ADR-0020 D1-D6"
    )
    metric = "passed narrative checks (of 14)"
    threshold = "== 14"

    def __init__(self, results_dir: Path | None = None) -> None:
        self._results_dir = results_dir if results_dir is not None else default_results_dir()

    def run(self) -> Result:
        # Local import breaks the runner <-> bench import cycle.
        from kainos.harness.runner import Result

        global _RECORDING
        _RESULTS.clear()
        _RECORDING = True
        space = _narrative()
        _RECORDING = False
        twin = _narrative()
        _RECORDING = True
        _check(14, canonical_json(twin.dump()) == canonical_json(space.dump()),
               "twin run -> byte-identical dump (determinism)")
        passed = sum(1 for _, ok, _ in _RESULTS if ok)
        evidence = self._results_dir / "e7.module.evidence.json"
        evidence.parent.mkdir(parents=True, exist_ok=True)
        evidence.write_text(
            json.dumps(
                {
                    "checks": [{"n": n, "passed": ok, "label": label} for n, ok, label in _RESULTS],
                    "passed": passed,
                    "ledger": space.ledger(),
                    "note": "ADR-0020 module platform narrative; twin dump byte-identical",
                },
                indent=2,
                sort_keys=True,
            )
            + "\n"
        )
        return Result(
            name=self.name,
            passed=passed == 14,
            value=float(passed),
            evidence=[evidence],
        )


if __name__ == "__main__":
    sys.exit(main())
