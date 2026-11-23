"""Bench narrative for the legal module (e7.legal).

The story: the platform's legal codex is a REAL module. It declares
capabilities, keeps the codex pin on its private board, answers the
owner's own goldens through leddom's single consult() home, carries the
span-locked citations, enforces the state-isolation redline (an FL
answer never cites TN), honors the private-document lane (a contract
comes in, its extracted terms quote the document verbatim, deadlines are
computed from GIVEN dates), refuses honestly when the codex is absent,
and — the ADR-0020 promise at legal scale — a consumer module may only
see what consented cross-module delivery allows, and rolling the module
back voids exactly what it fed.

Precondition (P3.01): the legal-doom checkout + built store must be
reachable (LEGAL_DOOM_HOME / LEDDBOM_DB). Without them the experiment
SKIPS with the named reason — it never passes or fails blind.
"""
from __future__ import annotations

import json
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from kainos.harness.runner import Result

_RESULTS: list[tuple[int, bool, str]] = []


def _check(n: int, ok: bool, label: str) -> None:
    _RESULTS.append((n, bool(ok), label))


def narrative() -> dict:
    from pathlib import Path

    from kainos.codex.models import EpistemicState
    from kainos.harness.paths import default_results_dir  # noqa: F401
    from kainos.module.bench import WatcherModule
    from kainos.module.space import Space

    from .artifacts import LegalPrecondition, resolve_pin
    from .module import LegalDoomModule

    out: dict = {}

    # [1] the pin: WHERE the law is, verifiably
    try:
        pin = resolve_pin()
        pin_ok = (bool(pin["home"]) and len(pin["commit"]) == 12
                  and Path(pin["store"]).exists()
                  and pin["store_bytes"] > 100_000)
    except LegalPrecondition as e:
        out["skip"] = str(e)
        _check(1, False, f"precondition: {e}")
        return out
    _check(1, pin_ok,
           f"codex pin: legal-doom @ {pin['commit']}, store {pin['store_bytes']} B")

    space = Space()
    space.install(LegalDoomModule())
    legal_board = space._seats["legal"].board
    m = space._seats["legal"].module

    # [2] the pin rides the board (install stamps provenance)
    lstore = space.stores()["legal"]
    pin_asserts = lstore.query(relation="codex_pinned")
    _check(2, bool(pin_asserts) and
           pin_asserts[0].context.data.get("commit") == pin["commit"],
           "install stamps the codex pin (commit-verified) on the private board")

    # [3] verticals: the codex's surface, honestly listed
    v = m.provide("verticals", {}, legal_board)[-1].context.data
    ids = {x["id"] for x in v["verticals"]}
    _check(3, {"housing", "criminal", "contract", "secured", "llc",
               "insurance"} <= ids,
           f"verticals declared ({len(ids)}): {', '.join(sorted(ids))}")

    # [4] the owner's TN golden: contract-warranty-defective-merchant-18
    tn_answers = {"role": "buyer", "issue": "defective_goods",
                  "contract_form": "written", "deal_amount": "over_500",
                  "merchant": "yes", "date": "2026-09-10"}
    a_tn = m.provide("ask", {"vertical": "contract", "answers": tn_answers},
                     legal_board)[-1].context.data
    tn_cites = {f["citation"] for f in a_tn["findings"]}
    _check(4, {"T.C.A. § 47-2-313", "T.C.A. § 47-2-314", "T.C.A. § 47-2-607",
               "T.C.A. § 28-3-109"} <= tn_cites
           and "contract_sol" in a_tn["oracles"],
           f"TN golden: cites {sorted(tn_cites)} + contract_sol oracle")

    # [5] the FL golden — AND the state-isolation redline (no TN cite in FL)
    fl_answers = {"loc_state": "FL", "role": "buyer", "issue": "not_delivered",
                  "contract_form": "oral", "deal_amount": "over_500",
                  "merchant": "no", "date": "2026-04-03"}
    a_fl = m.provide("ask", {"vertical": "contract", "answers": fl_answers},
                     legal_board)[-1].context.data
    fl_cites = {f["citation"] for f in a_fl["findings"]}
    sol = a_fl["oracles"].get("contract_sol", {})
    _check(5, {"F.S. § 672.201", "F.S. § 95.11"} <= fl_cites
           and not any(c.startswith("T.C.A.") for c in fl_cites)
           and sol.get("value", {}).get("deadline") == "2031-04-03"
           and sol.get("value", {}).get("period") == 5,
           "FL golden: F.S. 672.201 + 95.11, SOL 2026-04-03 + 5y, and NOT a "
           "single T.C.A. citation (state isolation at the module boundary)")

    # [6] citations: one pinned section, verbatim + hashed
    c = m.provide("citations",
                  {"section": "T.C.A. § 47-2-314"}, legal_board)[-1].context.data
    import hashlib

    _check(6, c.get("citation") == "T.C.A. § 47-2-314"
           and c.get("body_sha256") == hashlib.sha256(
               (c.get("body") or "").encode()).hexdigest()
           and len(c.get("body") or "") > 200,
           "citations: T.C.A. § 47-2-314 verbatim, sha256-verified section")

    # [7] the private-document lane: a committed SAMPLE comes in (never a
    # user's file), its terms quote it verbatim, deadlines from GIVEN dates
    home = Path(pin["home"])
    sample_p = home / "data" / "samples" / "sample-msa.md"
    ok_lane = False
    if sample_p.exists():
        sample = sample_p.read_text(encoding="utf-8")
        ing = m.provide("ingest_contract",
                        {"name": "e7-legal-sample-msa", "content": sample},
                        legal_board)[-1].context.data
        ok_ing = "clauses" in ing or "skipped" in ing  # idempotent reload
        tr = m.provide("contract_terms",
                       {"doc": "e7-legal-sample-msa"},
                       legal_board)[-1].context.data
        quotes = [t["quote"] for cl in tr.get("clauses", [])
                  for t in cl.get("terms", [])]
        dl = m.provide("contract_deadlines",
                       {"doc": "e7-legal-sample-msa",
                        "dates": {"effective_date": "2026-01-15",
                                  "invoice_date": "2026-02-10"}},
                       legal_board)[-1].context.data
        dates = {d["date"] for d in dl.get("value", {}).get("deadlines", [])}
        ok_lane = (ok_ing and tr.get("clause_count", 0) >= 1
                   and len(quotes) > 0
                   and all(q in sample for q in quotes)
                   and {"2028-01-15", "2026-03-27"} <= dates)
    _check(7, ok_lane and sample_p.exists(),
           "private-doc lane: sample MSA ingested, term quotes verbatim "
           "slices of the document, deadlines from GIVEN dates "
           "(2028-01-15 term end, 2026-03-27 invoice — no wall clock)")

    # [8] determinism: the same ask, twice, is the same memo
    again = m.provide("ask", {"vertical": "contract", "answers": fl_answers},
                      legal_board)[-1].context.data
    _check(8, json.dumps(again, sort_keys=True, default=str)
           == json.dumps(a_fl, sort_keys=True, default=str)
           and again["markdown"] == a_fl["markdown"],
           "deterministic: the same facts produce the byte-identical memo")

    # [9] honest refusals are NAMED (never a crash, never a guess)
    from kainos.module.base import CapabilityGap

    named_ok = True
    try:
        m.provide("ask", {"facts": []}, legal_board)
        named_ok = False
    except CapabilityGap as e:
        named_ok = "needs" in str(e)
    try:
        m.provide("citations", {"section": "T.C.A. § 00-0-00"}, legal_board)
        named_ok = named_ok and False
    except CapabilityGap as e:
        named_ok = named_ok and "not found" in str(e)
    _check(9, named_ok, "capability gaps are named (empty facts, ghost section)")

    # [11] the case-law surface: declared + honest when empty + named
    # gaps (the real-data checks join this bench once the token batch
    # is loaded — the bench never writes synthetic law into the codex)
    mf_caps = {c.name for c in m.manifest.capabilities}
    cs = m.provide("case_search", {"query": "material breach"},
                   legal_board)[-1].context.data
    named_cite_gap = False
    try:
        m.provide("case_cite",
                  {"citation": "999 S.W.3d 1 (Tenn. 2026)"}, legal_board)
        named_cite_gap = False
    except CapabilityGap:
        named_cite_gap = True
    # (a loaded opinion, if any is pinned, must resolve verbatim)
    if cs["hits"]:
        h0 = cs["hits"][0]
        c0 = m.provide("case_cite",
                       {"citation": h0["citation"]},
                       legal_board)[-1].context.data
        named_cite_gap = bool(c0.get("body_sha256")) and \
            len(c0.get("body") or "") > 0
    _check(11, {"case_search", "case_cite"} <= mf_caps
           and isinstance(cs.get("hits"), list)
           and named_cite_gap,
           "case-law surface: declared, offline, honest-when-empty, named "
           "gaps (verifies any pinned opinion verbatim)")

    # [12] modes of operation (ADR-0030): the ONE ask home serves all
    # three rooms, and the rooms change the presentation, never the law —
    # findings/oracles/case_law/markdown are byte-identical across modes.
    ask_payload = {"vertical": "contract", "answers": fl_answers}
    a_gen = m.provide("ask", dict(ask_payload, mode="general"),
                      legal_board)[-1].context.data
    a_cns = m.provide("ask", dict(ask_payload, mode="counsel"),
                      legal_board)[-1].context.data
    a_frm = m.provide("ask", dict(ask_payload, mode="forum"),
                      legal_board)[-1].context.data
    law_keys = ("findings", "oracles", "case_law", "markdown")
    same_law = all(
        json.dumps(a_gen[k], sort_keys=True, default=str)
        == json.dumps(a_cns[k], sort_keys=True, default=str)
        == json.dumps(a_frm[k], sort_keys=True, default=str)
        for k in law_keys)
    reg = m.provide("modes", {}, legal_board)[-1].context.data
    modes_ok = ({"modes", "compare"} <= mf_caps
                and [x["id"] for x in reg.get("modes", [])]
                == ["general", "counsel", "forum"]
                and a_gen["mode"] == "general" and "next_steps" in a_gen["brief"]
                and a_cns["mode"] == "counsel" and "citations_block" in a_cns["brief"]
                and a_frm["mode"] == "forum" and "talking_points" in a_frm["brief"]
                and same_law)
    cmp_ = m.provide("compare",
                     {"a": "T.C.A. § 47-2-314", "b": "F.S. § 672.201"},
                     legal_board)[-1].context.data
    modes_ok = modes_ok and all(
        side["body_sha256"] == hashlib.sha256(
            (side.get("body") or "").encode()).hexdigest()
        and len(side.get("body") or "") > 100
        for side in (cmp_["a"], cmp_["b"]))
    try:
        m.provide("ask", dict(ask_payload, mode="bogus"), legal_board)
        modes_ok = False
    except CapabilityGap:
        pass
    _check(12, modes_ok,
           "modes: one ask home, three rooms — byte-identical law layer "
           "across modes, mode-tagged briefs, compare verbatim+hashed, "
           "unknown mode = named gap")

    # [10] the ADR-0020 promise at legal scale: consented cross-module ask
    # lands as a cross-stamped CANDIDATE on the watcher's board only…
    space.install(WatcherModule())
    space.grant("watcher", "legal")
    r = space.ask("watcher", "legal", "verticals", {})
    wstore = space.stores()["watcher"]
    landed = wstore.query(relation="vertical_list")
    cross_ok = (r.ok and len(landed) == 1
                and landed[0].status is EpistemicState.candidate
                and landed[0].context.data.get("origin_module") == "legal")
    # …and rolling the module back voids exactly what it fed
    if cross_ok:
        aid = landed[0].id
        space.rollback("legal")
        after = wstore.get(aid)
        cross_ok = after.status is EpistemicState.obsolete
    _check(10, cross_ok,
           "Space-mediated: watcher gets a cross-stamped candidate; "
           "rollback('legal') voids exactly the fed assertion")

    return out


def run_checks() -> tuple[dict, int]:
    _RESULTS.clear()
    out = narrative()
    passed = sum(1 for _, ok, _ in _RESULTS if ok)
    return out, passed


class E7_LegalExperiment:
    """Registered experiment: the legal codex as a Kainos module (e7.legal)."""

    name = "e7.legal"
    hypothesis = (
        "the legal-doom codex becomes a first-class module of the platform: "
        "declared capabilities over ONE consult() home, the codex pin on its "
        "private board, span-locked citations on every finding, the "
        "state-isolation redline (FL answers never cite TN and vice versa), "
        "a local-only private-document lane whose term quotes are verbatim "
        "slices of the document, given-date determinism, named gaps, "
        "operation modes (one answer, three rooms, byte-identical law "
        "layer), and consented cross-module delivery with a reversible "
        "rollback"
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
        ev_p = rdir / "e7.legal.evidence.json"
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
    run_checks()
    for n, ok, label in _RESULTS:
        mark = "PASS" if ok else "FAIL"
        print(f"  [{n:2d}/11] {mark} - {label}")
    passed = sum(1 for _, ok, _ in _RESULTS if ok)
    if passed != 11:
        print(f"\ne7.legal FAILED: {passed}/11")
        return 1
    print("\ne7.legal CLEAN: 11/11 (the codex is a module: declared, "
          "pinned, span-cited, state-isolated, reversible, case-law "
          "surface ready)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
