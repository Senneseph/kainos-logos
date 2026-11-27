"""Tests for the cases module (kainos.cases, ADR-0033).

The gate shape: matter lifecycle, tier enforcement (a T3-only matter
cannot produce a leading citation), and rollback retracts matter
facts. The codex-dependent paths run against the pinned legal-doom
store (the P3.01 pattern: a named gap when the checkout is absent).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kainos.cases.module import CasesModule
from kainos.cases.store import CasesError, CasesStore, matter_id
from kainos.codex.models import EpistemicState
from kainos.module.base import CapabilityGap
from kainos.module.space import Space

AS_OF = "2026-11-27"
TN_FACTS = [{"predicate": "offense",
             "args": {"cls": "misdemeanor", "occurred_on": "2024-03-01"}}]
UNANSWERABLE_FACTS = [{"predicate": "question",
                       "args": {"about": "the meaning of life"}}]


def _pin_available() -> bool:
    try:
        from kainos.legal.artifacts import resolve_pin
        resolve_pin()
        return True
    except Exception:  # noqa: BLE001
        return False


def _install(tmp_path: Path) -> tuple[Space, CasesModule, object]:
    space = Space()
    m = CasesModule(db=tmp_path / "cases.sqlite")
    space.install(m)
    board = space._seats["cases"].board
    return space, m, board


def _call(m, board, cap: str, payload: dict) -> dict:
    return m.provide(cap, payload, board)[-1].context.data


def test_matter_id_is_deterministic_slug():
    assert matter_id("TN Misdemeanor SOL Probe") == "matter:tn-misdemeanor-sol-probe"
    with pytest.raises(CasesError):
        matter_id("!!!")


def test_matter_lifecycle(tmp_path):
    _space, m, board = _install(tmp_path)
    # open (idempotent)
    r1 = _call(m, board, "open_matter", {
        "title": "TN Misdemeanor SOL Probe", "jurisdiction": "ten",
        "owner": "senneseph", "question": "when does the SOL run?",
        "as_of": AS_OF})
    r2 = _call(m, board, "open_matter", {
        "title": "tn-misdemeanor-sol-probe", "jurisdiction": "ten",
        "owner": "senneseph", "question": "when does the SOL run?",
        "as_of": AS_OF})
    assert r1["matter"]["id"] == r2["matter"]["id"]
    assert r1["matter"]["status"] == "open"
    # evidence by kind
    e1 = _call(m, board, "add_evidence", {
        "matter": r1["matter"]["id"], "kind": "statute-span",
        "source": "T.C.A. § 40-2-102 (pinned)", "as_of": AS_OF})
    e3 = _call(m, board, "add_evidence", {
        "matter": r1["matter"]["id"], "kind": "model-note",
        "source": "claude run", "note": "12 months", "as_of": AS_OF})
    assert e1["evidence"]["tier"] == "T1"
    assert e3["evidence"]["tier"] == "T3"
    # decision
    d = _call(m, board, "decision", {
        "matter": r1["matter"]["id"], "choice": "proceed",
        "rationale": "deadline is future", "as_of": AS_OF})
    assert d["decision"]["choice"] == "proceed"
    # open question
    q = _call(m, board, "open_question", {
        "matter": r1["matter"]["id"],
        "question": "is the class correct?", "owner": "senneseph",
        "due": "2026-12-15", "as_of": AS_OF})
    assert q["open_question"]["due"] == "2026-12-15"
    # report: full state + tier_check
    rep = _call(m, board, "matter_report", {"matter": r1["matter"]["id"]})
    assert rep["matter"]["status"] == "decided"
    assert rep["tier_check"]["holds"] is True
    assert len(rep["evidence_by_tier"]["T1"]) == 1
    assert len(rep["evidence_by_tier"]["T3"]) == 1
    assert rep["current_decision"]["choice"] == "proceed"
    assert rep["open_questions"][0]["owner"] == "senneseph"
    # matters list
    ms = _call(m, board, "matters", {})
    assert [x["id"] for x in ms["matters"]] == [r1["matter"]["id"]]


def test_tier_enforced_at_boundary(tmp_path):
    _, m, board = _install(tmp_path)
    _call(m, board, "open_matter", {
        "title": "Tier Gate", "jurisdiction": "ga", "owner": "o",
        "question": "q", "as_of": AS_OF})
    # a mismatched tier is refused, not coerced
    with pytest.raises(CapabilityGap, match="enforced, not coerced"):
        _call(m, board, "add_evidence", {
            "matter": "matter:tier-gate", "kind": "model-note",
            "tier": "T1", "source": "nope", "as_of": AS_OF})
    # an unknown kind is refused
    with pytest.raises(CapabilityGap, match="kind"):
        _call(m, board, "add_evidence", {
            "matter": "matter:tier-gate", "kind": "vibes",
            "source": "nope", "as_of": AS_OF})


def test_as_of_is_required(tmp_path):
    _, m, board = _install(tmp_path)
    with pytest.raises(CapabilityGap, match="as_of"):
        _call(m, board, "open_matter", {
            "title": "No Date", "jurisdiction": "ga", "owner": "o",
            "question": "q"})


def test_unknown_capability_and_payload_gaps(tmp_path):
    _, m, board = _install(tmp_path)
    with pytest.raises(CapabilityGap, match="not declared"):
        _call(m, board, "banish", {})
    with pytest.raises(CapabilityGap, match="matter"):
        _call(m, board, "decision", {"choice": "x", "as_of": AS_OF})


def test_answer_without_codex_is_a_named_gap(tmp_path):
    space = Space()
    m = CasesModule(db=tmp_path / "c.sqlite", pin=None)
    # force an unresolved pin
    m._pin = None
    space.install(m)
    board = space._seats["cases"].board
    _call(m, board, "open_matter", {
        "title": "No Codex", "jurisdiction": "ga", "owner": "o",
        "question": "q", "as_of": AS_OF})
    with pytest.raises(CapabilityGap, match="pin is unresolved"):
        _call(m, board, "answer", {
            "matter": "matter:no-codex", "facts": TN_FACTS, "as_of": AS_OF})


@pytest.mark.skipif(not _pin_available(), reason="legal-doom checkout absent")
def test_answer_runs_the_single_consult_home(tmp_path):
    _, m, board = _install(tmp_path)
    _call(m, board, "open_matter", {
        "title": "SOL Answer", "jurisdiction": "ten", "owner": "o",
        "question": "q", "as_of": AS_OF})
    r = _call(m, board, "answer", {
        "matter": "matter:sol-answer", "facts": TN_FACTS, "as_of": AS_OF})
    ans = r["answer"]
    sol = r["consult"]["oracles"]["sol_deadline"]
    assert sol["value"]["deadline"] == "2025-03-01"
    assert any("40-2-102" in c for c in ans["leading_citations"])
    assert ans["payload"]["status"] == "answered"
    assert r["pin"]["id"].startswith("leddom@")


@pytest.mark.skipif(not _pin_available(), reason="legal-doom checkout absent")
def test_t3_only_cannot_lead(tmp_path):
    _, m, board = _install(tmp_path)
    _call(m, board, "open_matter", {
        "title": "T3 Only", "jurisdiction": "ga", "owner": "o",
        "question": "q", "as_of": AS_OF})
    _call(m, board, "add_evidence", {
        "matter": "matter:t3-only", "kind": "model-note",
        "source": "gemini run", "note": "sure", "as_of": AS_OF})
    # nothing for the codex to cite + only T3 evidence: named refusal
    r = _call(m, board, "answer", {
        "matter": "matter:t3-only", "facts": UNANSWERABLE_FACTS,
        "as_of": AS_OF})
    ans = r["answer"]
    assert ans["payload"]["status"] == "refused"
    assert ans["payload"]["reason"] == "no_trusted_basis"
    assert ans["leading_citations"] == []
    assert ans["informing_citations"] == ["gemini run"]
    assert r["tier_check"]["holds"] is False
    # the report carries the verdict
    rep = _call(m, board, "matter_report", {"matter": "matter:t3-only"})
    assert rep["tier_check"]["holds"] is False


@pytest.mark.skipif(not _pin_available(), reason="legal-doom checkout absent")
def test_deadlines_are_first_class_and_idempotent(tmp_path):
    _, m, board = _install(tmp_path)
    _call(m, board, "open_matter", {
        "title": "DL", "jurisdiction": "ten", "owner": "o",
        "question": "q", "as_of": AS_OF})
    r1 = _call(m, board, "deadlines", {
        "matter": "matter:dl", "facts": TN_FACTS, "as_of": AS_OF})
    r2 = _call(m, board, "deadlines", {
        "matter": "matter:dl", "facts": TN_FACTS, "as_of": AS_OF})
    sol_rows = [d for d in r1["deadlines"] if d["label"] == "sol_deadline"]
    assert len(sol_rows) == 1
    assert sol_rows[0]["due"] == "2025-03-01"
    assert "40-2-102" in sol_rows[0]["basis"]
    # second run adds nothing
    assert len(r2["deadlines"]) == len(r1["deadlines"])
    # a hand-recorded deadline rides along
    store: CasesStore = m._store_handle()
    store.add_deadline("matter:dl", "owner-note", "2027-01-01",
                       "memo 05", AS_OF)
    r3 = _call(m, board, "deadlines", {"matter": "matter:dl", "as_of": AS_OF})
    labels = {d["label"] for d in r3["deadlines"]}
    assert {"sol_deadline", "owner-note"} <= labels


def test_rollback_retracts_cross_module_facts(tmp_path):
    from kainos.module.bench import WatcherModule

    space, _m, _board = _install(tmp_path)
    space.install(WatcherModule())
    space.grant("watcher", "cases")
    r = space.ask("watcher", "cases", "matters", {})
    wstore = space.stores()["watcher"]
    landed = wstore.query(relation="matter_list")
    assert r.ok and len(landed) == 1
    assert landed[0].context.data.get("origin_module") == "cases"
    aid = landed[0].id
    space.rollback("cases")
    assert wstore.get(aid).status is EpistemicState.obsolete


def test_twin_store_determinism(tmp_path):
    def run(db: Path) -> str:
        sub = db.parent
        sub.mkdir(parents=True, exist_ok=True)
        _, m, board = _install(sub)
        _call(m, board, "open_matter", {
            "title": "Twin", "jurisdiction": "ga", "owner": "o",
            "question": "q", "as_of": AS_OF})
        _call(m, board, "add_evidence", {
            "matter": "matter:twin", "kind": "model-note",
            "source": "note", "as_of": AS_OF})
        _call(m, board, "decision", {
            "matter": "matter:twin", "choice": "ship", "as_of": AS_OF})
        rep = _call(m, board, "matter_report", {"matter": "matter:twin"})
        return json.dumps(rep, sort_keys=True, default=str)

    a = run(tmp_path / "a" / "c.sqlite")
    b = run(tmp_path / "b" / "c.sqlite")
    assert a == b
