"""M3.6 — the strategy board: cards, evidence, promotion, separation.

The contract under test: strategy cards live on their own board,
separate from the doctrine board (the codex); the learning loop is
the platform's promotion discipline applied to rhetoric — hypothesis
until used, a win makes promotion available but never automatic,
promotion is the owner's call and is refused without a logged win, a
backfire is learned against; the bridge lane proposes (untrusted,
provenanced) and never leads; boundary errors are named; twin runs
serialize byte-identically.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kainos.strategy import StrategyModule, StrategyStore, strategy_id


@pytest.fixture()
def module(tmp_path: Path) -> StrategyModule:
    return StrategyModule(db=tmp_path / "strategy.sqlite")


@pytest.fixture()
def board(module: StrategyModule):
    from kainos.module.space import Space
    space = Space()
    space.install(module)
    return space._seats["strategy"].board


def _call(module: StrategyModule, board, cap: str, payload: dict) -> dict:
    return module.provide(cap, payload, board)[-1].context.data


def _owner_card(module, board, **kw) -> dict:
    payload = {
        "situation_class": kw.pop("situation_class",
                                  "opposing counsel states a fact wrong"),
        "move": kw.pop("move", "correct by amendment, not attack"),
        "principle_tags": ["duty-not-to-worsen"],
        "doctrine_refs": [],
        "target_tribunal": "jury",
        "as_of": "2026-11-27",
    }
    payload.update(kw)
    return _call(module, board, "add_strategy", payload)["strategy"]


def test_card_lands_as_hypothesis_with_slug_id(module, board) -> None:
    c = _owner_card(module, board)
    assert c["status"] == "hypothesis"
    assert c["source"] == "owner"
    assert c["id"] == strategy_id(
        "opposing counsel states a fact wrong",
        "correct by amendment, not attack")


def test_duplicate_card_is_refused(module, board) -> None:
    from kainos.module.base import CapabilityGap
    _owner_card(module, board)
    with pytest.raises(CapabilityGap, match="already exists"):
        _owner_card(module, board)


def test_proposal_lane_is_untrusted_and_provenanced(module, board) -> None:
    from kainos.module.base import CapabilityGap
    c = _call(module, board, "propose_strategy", {
        "situation_class": "bad-faith negotiation",
        "move": "anchor high, concede visibly",
        "proposer": "qwen3-bridge",
        "as_of": "2026-11-27",
    })["strategy"]
    assert c["status"] == "proposed"
    assert c["source"] == "model://qwen3-bridge"
    # a proposal without a proposer is refused (the lane is provenanced)
    with pytest.raises(CapabilityGap, match="proposer"):
        _call(module, board, "propose_strategy", {
            "situation_class": "x", "move": "y", "as_of": "2026-11-27"})


def test_promotion_requires_a_logged_win(module, board) -> None:
    from kainos.module.base import CapabilityGap
    c = _owner_card(module, board)
    with pytest.raises(CapabilityGap, match="no logged win"):
        _call(module, board, "promote_strategy", {
            "strategy": c["id"], "as_of": "2026-12-03"})
    _call(module, board, "record_outcome", {
        "strategy": c["id"], "used_when": "2026-12-02",
        "against": "plaintiff counsel", "result": "win",
        "as_of": "2026-12-03"})
    # the win alone moves the card to tested — promotion is never
    # automatic
    card = _call(module, board, "strategy_card",
                 {"strategy": c["id"]})
    assert card["card"]["status"] == "tested"
    out = _call(module, board, "promote_strategy", {
        "strategy": c["id"], "as_of": "2026-12-04"})
    assert out["strategy"]["status"] == "promoted"
    assert [e["result"] for e in out["evidence"]] == ["win"]


def test_backfire_is_learned_against(module, board) -> None:
    c = _owner_card(module, board)
    _call(module, board, "record_outcome", {
        "strategy": c["id"], "used_when": "2026-12-09",
        "against": "defendant, mediation", "result": "backfire",
        "note": "escalated the fee schedule", "as_of": "2026-12-10"})
    card = _call(module, board, "strategy_card", {"strategy": c["id"]})
    assert card["card"]["status"] == "backfired"
    # and a backfired card still cannot be promoted without a win
    from kainos.module.base import CapabilityGap
    with pytest.raises(CapabilityGap, match="no logged win"):
        _call(module, board, "promote_strategy", {
            "strategy": c["id"], "as_of": "2026-12-11"})


def test_boundary_errors_are_named(module, board) -> None:
    from kainos.module.base import CapabilityGap
    c = _owner_card(module, board)
    with pytest.raises(CapabilityGap, match="bad result"):
        _call(module, board, "record_outcome", {
            "strategy": c["id"], "used_when": "2026-12-10",
            "against": "x", "result": "victory", "as_of": "2026-12-10"})
    with pytest.raises(CapabilityGap, match="no such strategy"):
        _call(module, board, "record_outcome", {
            "strategy": "strategy:nope", "used_when": "2026-12-10",
            "against": "x", "result": "win", "as_of": "2026-12-10"})
    # as_of is required — the module keeps no wall clock
    with pytest.raises(CapabilityGap, match="as_of"):
        _call(module, board, "add_strategy", {
            "situation_class": "x", "move": "y"})


def test_the_card_separates_doctrine_from_strategy(module, board) -> None:
    c = _owner_card(module, board, doctrine_refs=["T.C.A. § 20-12-1101"])
    _call(module, board, "record_outcome", {
        "strategy": c["id"], "used_when": "2026-12-02",
        "against": "bench hearing", "result": "win", "as_of": "2026-12-03"})
    card = _call(module, board, "strategy_card", {"strategy": c["id"]})
    assert card["doctrine"]["board"].startswith("codex")
    assert card["doctrine"]["refs"] == ["T.C.A. § 20-12-1101"]
    assert card["strategy"]["board"].startswith("strategy")
    assert "never merged" in card["separation"]
    assert len(card["outcomes"]) == 1


def test_list_and_store_round_trip(module, board) -> None:
    _owner_card(module, board)
    _owner_card(module, board,
                situation_class="other situation", move="other move")
    rows = _call(module, board, "strategies", {})["strategies"]
    assert len(rows) == 2
    # a fresh store on the same db sees the same cards (the ledger)
    m2 = StrategyStore(module._db_path)
    try:
        assert len(m2.list_strategies()) == 2
    finally:
        m2.close()


def test_twin_runs_serialize_byte_identically(tmp_path: Path) -> None:
    def lifecycle(db: Path) -> str:
        m = StrategyModule(db=db)
        from kainos.module.space import Space
        space = Space()
        space.install(m)
        b = space._seats["strategy"].board
        c = _call(m, b, "add_strategy", {
            "situation_class": "s", "move": "m",
            "principle_tags": ["t"], "doctrine_refs": ["r"],
            "target_tribunal": "jury", "as_of": "2026-11-27"})["strategy"]
        _call(m, b, "record_outcome", {
            "strategy": c["id"], "used_when": "2026-12-02",
            "against": "a", "result": "win", "as_of": "2026-12-03"})
        return json.dumps(
            _call(m, b, "strategy_card", {"strategy": c["id"]}),
            sort_keys=True, default=str)
    a = lifecycle(tmp_path / "a.sqlite")
    b = lifecycle(tmp_path / "b.sqlite")
    assert a == b


def test_strategy_id_explicit_and_deterministic() -> None:
    sid = strategy_id("Some Situation", "some move here", explicit="abc")
    assert sid == "strategy:abc"
    sid2 = strategy_id("Some Situation", "some move here")
    assert sid2 == "strategy:some-situation-some-move-here"
    assert strategy_id("A", "B") == strategy_id("a", "b")
