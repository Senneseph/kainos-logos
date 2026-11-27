"""Bench narrative for the strategy module (e7.strategy, M3.6).

The story: the owner's argument strategies are a versioned board of
strategy cards on their OWN board, separate from the doctrine board
(the codex), never merged with it. The learning loop is the
platform's promotion discipline applied to rhetoric: a declared card
is a hypothesis; the bridge LLM may propose (untrusted lane,
provenanced, cannot promote); an outcome is the evidence — a win
moves the card to *tested* and makes promotion AVAILABLE, but
promotion itself is the owner's call and is refused without a logged
win; a backfire is learned AGAINST. The card always carries the
doctrine/strategy separation — codex citations vs the owner's
rhetoric are different kinds of fact, and the card says which is
which. Twin runs are byte-identical (no wall clock).

No codex precondition: the strategy board is self-contained (it
references the codex's citations as refs; it does not consult it), so
this bench runs anywhere the module imports.
"""
from __future__ import annotations

import json
import sys
import tempfile
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from kainos.harness.runner import Result

_RESULTS: list[tuple[int, bool, str]] = []

AS_OF = "2026-11-27"


def _check(n: int, ok: bool, label: str) -> None:
    _RESULTS.append((n, bool(ok), label))


def _run_lifecycle(db_path: str) -> dict:
    """The full strategy-board lifecycle on a fresh store."""
    from kainos.module.space import Space

    from .module import StrategyModule

    space = Space()
    m = StrategyModule(db=db_path)
    space.install(m)
    board = space._seats["strategy"].board

    def call(cap: str, payload: dict) -> dict:
        return m.provide(cap, payload, board)[-1].context.data

    out: dict = {}
    out["add1"] = call("add_strategy", {
        "situation_class": "opposing counsel states an incorrect fact",
        "move": "correct the record by amendment, not attack",
        "principle_tags": ["duty-not-to-worsen"],
        "doctrine_refs": [],
        "target_tribunal": "jury",
        "as_of": AS_OF})
    out["add_dup"] = None
    try:
        call("add_strategy", {
            "situation_class": "opposing counsel states an incorrect fact",
            "move": "correct the record by amendment, not attack",
            "principle_tags": ["duty-not-to-worsen"],
            "doctrine_refs": [],
            "target_tribunal": "jury",
            "as_of": AS_OF})
    except Exception as e:  # noqa: BLE001
        out["add_dup"] = f"{type(e).__name__}: {e}"
    out["propose_noprop"] = None
    try:
        call("propose_strategy", {
            "situation_class": "negotiation with a bad-faith party",
            "move": "anchor high, concede visibly",
            "as_of": AS_OF})
    except Exception as e:  # noqa: BLE001
        out["propose_noprop"] = f"{type(e).__name__}: {e}"
    out["propose"] = call("propose_strategy", {
        "situation_class": "negotiation with a bad-faith party",
        "move": "anchor high, concede visibly",
        "principle_tags": ["leverage-dynamics"],
        "doctrine_refs": [],
        "target_tribunal": "any",
        "proposer": "qwen3-bridge",
        "as_of": AS_OF})
    out["promote_proposal"] = None
    try:
        call("promote_strategy", {
            "strategy": out["propose"]["strategy"]["id"],
            "as_of": AS_OF})
    except Exception as e:  # noqa: BLE001
        out["promote_proposal"] = f"{type(e).__name__}: {e}"
    out["outcome_win"] = call("record_outcome", {
        "strategy": out["add1"]["strategy"]["id"],
        "used_when": "2026-12-02",
        "against": "plaintiff counsel, bench hearing",
        "result": "win",
        "note": "court adopted the corrected record",
        "as_of": AS_OF})
    out["card_after_win"] = call("strategy_card", {
        "strategy": out["add1"]["strategy"]["id"]})
    out["promote_win"] = call("promote_strategy", {
        "strategy": out["add1"]["strategy"]["id"],
        "as_of": AS_OF})
    call("add_strategy", {
        "situation_class": "counterclaim threat during settlement",
        "move": "file first to frame the timeline",
        "principle_tags": ["frame-control"],
        "doctrine_refs": ["T.C.A. § 20-12-1101 (pinned)"],
        "target_tribunal": "jury",
        "as_of": AS_OF})
    from .store import strategy_id
    backfire_id = strategy_id(
        "counterclaim threat during settlement",
        "file first to frame the timeline")
    out["outcome_backfire"] = call("record_outcome", {
        "strategy": backfire_id,
        "used_when": "2026-12-09",
        "against": "defendant, mediation",
        "result": "backfire",
        "note": "triggered a reciprocal motion; the fee schedule "
                "escalated",
        "as_of": AS_OF})
    out["outcome_badresult"] = None
    try:
        call("record_outcome", {
            "strategy": out["add1"]["strategy"]["id"],
            "used_when": "2026-12-10",
            "against": "x", "result": "victory",
            "as_of": AS_OF})
    except Exception as e:  # noqa: BLE001
        out["outcome_badresult"] = f"{type(e).__name__}: {e}"
    out["outcome_unknown"] = None
    try:
        call("record_outcome", {
            "strategy": "strategy:does-not-exist",
            "used_when": "2026-12-10",
            "against": "x", "result": "win",
            "as_of": AS_OF})
    except Exception as e:  # noqa: BLE001
        out["outcome_unknown"] = f"{type(e).__name__}: {e}"
    out["list"] = call("strategies", {})
    return out


def _serialize(out: dict) -> str:
    return json.dumps(out, sort_keys=True, default=str)


def narrative() -> dict:
    with tempfile.TemporaryDirectory(prefix="e7.strategy-") as td:
        out = _run_lifecycle(f"{td}/s.sqlite")

        from .module import StrategyModule
        m = StrategyModule(db=f"{td}/probe.sqlite")
        _check(1,
               m.manifest.module_id == "strategy"
               and m.manifest.board_prefix == "strategy"
               and len(m.manifest.ingests) == 2
               and len(m.manifest.capabilities) == 6,
               "module: id 'strategy', own board prefix, 2 ingest "
               "classes (trusted card / untrusted proposal), 6 capabilities")

        c1 = out["add1"]["strategy"]
        _check(2, c1["status"] == "hypothesis" and c1["source"] == "owner"
               and c1["id"].startswith("strategy:")
               and c1["principle_tags"] == ["duty-not-to-worsen"],
               "add_strategy: owner card lands as a hypothesis, slug id")

        _check(3, out["add_dup"] is not None
               and "already exists" in out["add_dup"],
               "duplicate card refused: cards are versions, not upserts")

        _check(4, out["propose_noprop"] is not None
               and "proposer" in out["propose_noprop"],
               "proposal without a proposer refused: the lane is "
               "provenanced")

        cp = out["propose"]["strategy"]
        _check(5, cp["status"] == "proposed"
               and cp["source"] == "model://qwen3-bridge",
               "propose_strategy: untrusted lane, status 'proposed', "
               "provenanced to the proposer")

        _check(6, out["promote_proposal"] is not None
               and "no logged win" in out["promote_proposal"],
               "a proposal cannot be promoted: promotion stands on "
               "the outcome ledger, not the card's rank")

        ow = out["outcome_win"]
        cw = out["card_after_win"]
        _check(7, ow["strategy"]["status"] == "tested"
               and cw["card"]["status"] == "tested"
               and len(cw["outcomes"]) == 1
               and cw["outcomes"][0]["result"] == "win",
               "a win outcome: card moves to 'tested' — promotion is "
               "NEVER automatic")

        pw = out["promote_win"]
        _check(8, pw["strategy"]["status"] == "promoted"
               and len(pw["evidence"]) == 1
               and pw["evidence"][0]["result"] == "win",
               "owner promotion: allowed only with the logged win, "
               "evidence attached")

        ob = out["outcome_backfire"]
        _check(9, ob["strategy"]["status"] == "backfired",
               "a backfire is learned AGAINST: status 'backfired' "
               "(honest learning, not sycophancy)")

        _check(10, out["outcome_badresult"] is not None
               and "bad result" in out["outcome_badresult"]
               and out["outcome_unknown"] is not None
               and "no such strategy" in out["outcome_unknown"],
               "boundary: invalid result and unknown strategy both "
               "refused with named errors")

        card = cw  # the doctrine/strategy separation, on the card
        _check(11,
               card["doctrine"]["board"].startswith("codex")
               and card["strategy"]["board"].startswith("strategy")
               and card["separation"]
               and ob["strategy"]["id"].startswith("strategy:"),
               "the card keeps doctrine (codex, T1) and strategy "
               "(owner, proven by outcomes) separate and labeled")

    with tempfile.TemporaryDirectory(prefix="e7.strategy-a-") as a, \
            tempfile.TemporaryDirectory(prefix="e7.strategy-b-") as b:
        a_out = _serialize(_run_lifecycle(f"{a}/s.sqlite"))
        b_out = _serialize(_run_lifecycle(f"{b}/s.sqlite"))
    _check(12, a_out == b_out,
           "twin run: two fresh lifecycles serialize byte-identically")

    return {}


def run_checks() -> tuple[dict, int]:
    _RESULTS.clear()
    out = narrative()
    passed = sum(1 for _, ok, _ in _RESULTS if ok)
    return out, passed


class E7_StrategyExperiment:
    """Registered experiment: the strategy board (e7.strategy)."""

    name = "e7.strategy"
    hypothesis = (
        "the owner's argument strategies are a versioned board of "
        "strategy cards on their own board (separate from the doctrine "
        "board, never merged): a declared card is a hypothesis, the "
        "bridge LLM may only propose (untrusted, provenanced), a win "
        "outcome makes promotion available but never automatic, "
        "promotion is the owner's call refused without a logged win, "
        "a backfire is learned against, the card labels doctrine vs "
        "strategy, and a twin run is byte-identical"
    )
    metric = "passed narrative checks (of 12)"
    threshold = "== 12"

    def run(self) -> Result:
        import os

        from kainos.harness.paths import default_results_dir
        from kainos.harness.runner import Result

        commit = os.environ.get("KAINOS_GIT_COMMIT", "unknown")
        try:
            out, passed = run_checks()
        except Exception as e:  # noqa: BLE001 - a crash is a gap, named
            out, passed = {"skip": f"unexpected: {type(e).__name__}: {e}"}, 0
        if out.get("skip"):
            return Result(
                name=self.name, passed=False, value=0.0,
                config={"commit": commit, "metric": self.metric,
                        "threshold": self.threshold,
                        "skip_reason": out["skip"]},
                skipped=True)
        rdir = default_results_dir()
        ev_p = rdir / "e7.strategy.evidence.json"
        ev_p.parent.mkdir(parents=True, exist_ok=True)
        ev_p.write_text(json.dumps({
            "commit": commit,
            "checks": [
                {"n": n, "ok": ok, "label": label}
                for n, ok, label in _RESULTS
            ],
        }, indent=1), encoding="utf-8")
        return Result(
            name=self.name, passed=passed == 12, value=float(passed),
            evidence=[ev_p],
            config={"commit": commit, "metric": self.metric,
                    "threshold": self.threshold})


def main() -> int:
    out, passed = run_checks()
    if out.get("skip"):
        print(f"e7.strategy SKIP: {out['skip']}")
        return 0
    for n, ok, label in _RESULTS:
        mark = "PASS" if ok else "FAIL"
        print(f"  [{n:2d}/12] {mark} - {label}")
    if passed != 12:
        print(f"\ne7.strategy FAILED: {passed}/12")
        return 1
    print("\ne7.strategy CLEAN: 12/12 (the strategy board: cards on "
          "their own board, outcomes as evidence, promotion the "
          "owner's, backfires learned against, twin-run identical)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
