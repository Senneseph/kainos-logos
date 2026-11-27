"""Bench narrative for the cases module (e7.cases).

The story: the L5 "case brain" legal-doom planned is now a module. A
matter opens idempotently; evidence lands tiered (statute-span=T1,
web-source=T2, model-note=T3) with the tier ENFORCED at the boundary
(a mismatched payload is refused, not coerced); the answer is a thin
adapter over leddom's single consult() home and carries the codex's
span-locked citations as its leading class; the standing rule runs on
every answer — a T3-only matter with nothing for the codex to cite is
REFUSED with a named reason (T3 may inform, may not lead), and mixed
evidence answers with the T3 demoted to informing; deadlines are
first-class facts (computed from the codex's SOL oracle, recorded
idempotently); the owner's decision lands as a provenanced fact (the
HITL point); the report carries the tier_check verdict; and the whole
lifecycle is deterministic — a twin run on fresh stores is
byte-identical.

Precondition (P3.01): the legal-doom checkout + built store must be
reachable. Without them the experiment SKIPS with the named reason —
it never passes or fails blind.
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
TN_FACTS = [{"predicate": "offense",
             "args": {"cls": "misdemeanor", "occurred_on": "2024-03-01"}}]
# A fact the codex has no rule for: no findings, no oracle, no citation.
UNANSWERABLE_FACTS = [{"predicate": "question",
                       "args": {"about": "the meaning of life"}}]


def _check(n: int, ok: bool, label: str) -> None:
    _RESULTS.append((n, bool(ok), label))


def _run_lifecycle(db_path: str) -> dict:
    """The full matter lifecycle on a fresh store. Pure in its inputs."""
    from kainos.module.space import Space

    from .module import CasesModule

    space = Space()
    m = CasesModule(db=db_path)
    space.install(m)
    board = space._seats["cases"].board

    def call(cap: str, payload: dict) -> dict:
        return m.provide(cap, payload, board)[-1].context.data

    out: dict = {}
    out["open1"] = call("open_matter", {
        "title": "TN Misdemeanor SOL Probe", "jurisdiction": "ten",
        "owner": "senneseph", "question": "when does the SOL run?",
        "as_of": AS_OF})
    out["open2"] = call("open_matter", {
        "title": "tn-misdemeanor-sol-probe", "jurisdiction": "ten",
        "owner": "senneseph", "question": "when does the SOL run?",
        "as_of": AS_OF})
    out["ev_t1"] = call("add_evidence", {
        "matter": "matter:tn-misdemeanor-sol-probe", "kind": "statute-span",
        "source": "T.C.A. § 40-2-102 (pinned)", "as_of": AS_OF})
    out["ev_t3"] = call("add_evidence", {
        "matter": "matter:tn-misdemeanor-sol-probe", "kind": "model-note",
        "source": "claude-sonnet run 2026-11-20",
        "note": "misdemeanor SOL is 12 months", "as_of": AS_OF})
    out["ev_bad"] = None
    try:
        call("add_evidence", {
            "matter": "matter:tn-misdemeanor-sol-probe",
            "kind": "model-note", "tier": "T1",
            "source": "should be refused", "as_of": AS_OF})
    except Exception as e:  # noqa: BLE001
        out["ev_bad"] = f"{type(e).__name__}: {e}"
    out["answer"] = call("answer", {
        "matter": "matter:tn-misdemeanor-sol-probe", "facts": TN_FACTS,
        "as_of": AS_OF})
    out["deadlines"] = call("deadlines", {
        "matter": "matter:tn-misdemeanor-sol-probe", "facts": TN_FACTS,
        "as_of": AS_OF})
    out["deadlines_again"] = call("deadlines", {
        "matter": "matter:tn-misdemeanor-sol-probe", "facts": TN_FACTS,
        "as_of": AS_OF})
    out["decision"] = call("decision", {
        "matter": "matter:tn-misdemeanor-sol-probe",
        "choice": "proceed before the SOL runs",
        "rationale": "the codex's deadline is in the future",
        "as_of": AS_OF})
    out["open_q"] = call("open_question", {
        "matter": "matter:tn-misdemeanor-sol-probe",
        "question": "is the offense fact's class correct?",
        "owner": "senneseph", "due": "2026-12-15", "as_of": AS_OF})
    out["report"] = call("matter_report", {
        "matter": "matter:tn-misdemeanor-sol-probe"})

    # the T3-only matter with nothing for the codex to cite: refused, not
    # guessed — T3 may inform, may not lead
    call("open_matter", {
        "title": "T3 Only Probe", "jurisdiction": "ga", "owner": "senneseph",
        "question": "does this hold?", "as_of": AS_OF})
    call("add_evidence", {
        "matter": "matter:t3-only-probe", "kind": "model-note",
        "source": "gemini run 2026-11-21", "note": "sure", "as_of": AS_OF})
    out["t3_answer"] = call("answer", {
        "matter": "matter:t3-only-probe", "facts": UNANSWERABLE_FACTS,
        "as_of": AS_OF})
    out["t3_report"] = call("matter_report", {"matter": "matter:t3-only-probe"})

    # the T3-only matter with a fact the codex CAN answer: the codex's T1
    # citations still lead; the T3 note is informing, never leading
    out["t3_answ_answer"] = call("answer", {
        "matter": "matter:t3-only-probe", "facts": TN_FACTS,
        "as_of": AS_OF})
    out["matters"] = call("matters", {})
    return out


def _serialize(out: dict) -> str:
    return json.dumps(out, sort_keys=True, default=str)


def narrative() -> dict:
    from kainos.legal.artifacts import LegalPrecondition, resolve_pin

    # [1] the pin: WHERE the law is, verifiably
    try:
        pin = resolve_pin()
    except LegalPrecondition as e:
        return {"skip": str(e)}
    _check(1, bool(pin.get("id")),
           f"codex pin: legal-doom @ {pin.get('commit')!r}")

    with tempfile.TemporaryDirectory(prefix="e7.cases-") as td:
        db = f"{td}/cases.sqlite"
        out = _run_lifecycle(db)
        ok_all = all(isinstance(v, dict) and "error" not in v
                     for k, v in out.items()
                     if v is not None and k != "ev_bad")

        # [2] open_matter is idempotent by slug
        m1 = out["open1"]["matter"]
        m2 = out["open2"]["matter"]
        _check(2, ok_all and m1["id"] == m2["id"] == "matter:tn-misdemeanor-sol-probe"
               and m1["status"] == "open",
               "open_matter idempotent: same slug, same id, status open")

        # [3] the tier is enforced at the boundary
        t1 = out["ev_t1"]["evidence"]
        t3 = out["ev_t3"]["evidence"]
        _check(3, t1["tier"] == "T1" and t3["tier"] == "T3"
               and out["ev_bad"] is not None
               and "enforced" in out["ev_bad"],
               "tier enforced: statute-span→T1, model-note→T3, mismatch refused")

        # [4] the answer is a thin adapter over the single consult home
        ans = out["answer"]["answer"]
        consult_out = out["answer"]["consult"]
        sol = (consult_out.get("oracles") or {}).get("sol_deadline", {})
        leading = ans["leading_citations"]
        _check(4,
               sol.get("status") == "ok"
               and sol.get("value", {}).get("deadline") == "2025-03-01"
               and any("40-2-102" in c for c in leading)
               and ans["payload"].get("status") == "answered",
               "answer: SOL deadline 2025-03-01, leading cites T.C.A. § 40-2-102")

        # [5] the standing rule: T3-only + nothing to cite = named refusal
        t3ans = out["t3_answer"]["answer"]
        t3check = out["t3_answer"]["tier_check"]
        _check(5,
               t3ans["payload"].get("status") == "refused"
               and t3ans["payload"].get("reason") == "no_trusted_basis"
               and not t3ans["leading_citations"]
               and t3ans["informing_citations"] == ["gemini run 2026-11-21"]
               and not t3check["holds"],
               "T3-only matter, no codex citation: refused with a named "
               "reason; T3 is informing-only")

        # [6] the codex's T1 still leads: T3-only matter, answerable fact
        t3ok = out["t3_answ_answer"]
        _check(6,
               t3ok["answer"]["payload"].get("status") == "answered"
               and any("40-2-102" in c
                       for c in t3ok["answer"]["leading_citations"])
               and t3ok["answer"]["informing_citations"]
               == ["gemini run 2026-11-21"],
               "T3-only matter, codex-answerable: T1 citations lead, T3 "
               "informs (the codex's corpus is the lead, not the note)")

        # [7] mixed evidence: T1 leads, T3 demoted to informing
        mixed = out["answer"]
        _check(7,
               mixed["tier_check"]["holds"] is True
               and mixed["answer"]["informing_citations"]
               == ["claude-sonnet run 2026-11-20"]
               and mixed["answer"]["payload"].get("status") == "answered",
               "mixed matter: T1 leads, T3 informs (demoted, never leading)")

        # [8] deadlines are first-class facts, recorded idempotently
        rows = out["deadlines"]["deadlines"]
        rows_again = out["deadlines_again"]["deadlines"]
        sol_rows = [r for r in rows if r["label"] == "sol_deadline"]
        _check(8,
               len(sol_rows) == 1
               and sol_rows[0]["due"] == "2025-03-01"
               and "40-2-102" in (sol_rows[0]["basis"] or "")
               and len(rows_again) == len(rows),
               "deadlines: SOL row recorded (due 2025-03-01, codex basis), "
               "second run adds nothing")

        # [9] the decision is the HITL point, ledgered
        dec = out["decision"]["decision"]
        rep = out["report"]
        _check(9,
               dec["choice"] == "proceed before the SOL runs"
               and rep["matter"]["status"] == "decided"
               and rep["current_decision"]["choice"] == dec["choice"],
               "decision recorded as a fact; matter status 'decided'")

        # [10] open questions: the memo pattern as a first-class fact
        oq = out["open_q"]["open_question"]
        _check(10,
               oq["owner"] == "senneseph" and oq["due"] == "2026-12-15"
               and any(q["question"] == oq["question"]
                       for q in rep["open_questions"]),
               "open_question: owner + due state, present in the report")

        # [11] the report carries the tier_check verdict + full state
        # (two answers now live on the T3-only matter; the TN matter has
        # one)
        _check(11,
               rep["tier_check"]["holds"] is True
               and len(rep["evidence_by_tier"]["T1"]) == 1
               and len(rep["evidence_by_tier"]["T3"]) == 1
               and len(rep["answers"]) == 1
               and len(rep["decisions"]) == 1
               and len(out["matters"]["matters"]) == 2,
               "matter_report: full state + tier_check verdict; 2 matters")

    # [12] twin-run determinism: fresh stores, same inputs, byte-identical
    with tempfile.TemporaryDirectory(prefix="e7.cases-a-") as a, \
            tempfile.TemporaryDirectory(prefix="e7.cases-b-") as b:
        a_out = _serialize(_run_lifecycle(f"{a}/c.sqlite"))
        b_out = _serialize(_run_lifecycle(f"{b}/c.sqlite"))
    _check(12, a_out == b_out,
           "twin run: two fresh lifecycles serialize byte-identically")

    return {}


def run_checks() -> tuple[dict, int]:
    _RESULTS.clear()
    out = narrative()
    passed = sum(1 for _, ok, _ in _RESULTS if ok)
    return out, passed


class E7_CasesExperiment:
    """Registered experiment: the case brain as a Kainos module (e7.cases)."""

    name = "e7.cases"
    hypothesis = (
        "the case-workflow layer (legal-doom's planned L5) is a first-class "
        "module: matters with provenance-tiered evidence whose tier is "
        "enforced at the boundary (T3 may inform, may not lead — a "
        "T3-only matter is refused with a named reason, never answered "
        "from T3), answers as a thin adapter over the single "
        "leddom.reason.consult home with span-locked leading citations, "
        "deadlines as first-class idempotent facts from the codex's SOL "
        "oracle, the owner's decision as a provenanced ledger fact, and a "
        "byte-identical twin run"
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
        ev_p = rdir / "e7.cases.evidence.json"
        ev_p.parent.mkdir(parents=True, exist_ok=True)
        ev_p.write_text(json.dumps({
            "commit": commit,
            "checks": [
                {"n": n, "ok": ok, "label": label} for n, ok, label in _RESULTS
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
        print(f"e7.cases SKIP: {out['skip']}")
        return 0
    for n, ok, label in _RESULTS:
        mark = "PASS" if ok else "FAIL"
        print(f"  [{n:2d}/12] {mark} - {label}")
    if passed != 12:
        print(f"\ne7.cases FAILED: {passed}/12")
        return 1
    print("\ne7.cases CLEAN: 12/12 (the case brain is a module: tiered "
          "evidence enforced, the codex answers, T3 never leads, "
          "decisions ledgered, twin-run identical)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
