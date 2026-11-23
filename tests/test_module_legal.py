"""The legal-doom Kainos module: manifest shape, honest preconditions,
named gaps, and the pin (the legal surface of ADR-0020/ADR-0029).

The full narrative bench is e7.legal; these pins are the module
interface, which must hold even before any codex is loaded. When the
checkout/store is reachable (it is, on the owner's machine) they also
pin the capability bodies; when it is not, they SKIP the dependent
checks (P3.01) — the interface pins always run.
"""
from __future__ import annotations

import pytest

from kainos.legal.artifacts import LegalPrecondition, legal_home, resolve_pin
from kainos.legal.module import LEGAL_MODULE_ID, LegalDoomModule
from kainos.module.base import CapabilityGap


def _pin_available() -> bool:
    try:
        resolve_pin()
        return True
    except LegalPrecondition:
        return False


HAS_CODEX = _pin_available()


def test_manifest_shape():
    mf = LegalDoomModule.manifest
    assert mf.module_id == LEGAL_MODULE_ID == "legal"
    assert mf.board_prefix == LEGAL_MODULE_ID
    names = [c.name for c in mf.capabilities]
    assert names == ["ask", "citations", "verticals", "coverage",
                     "ingest_contract", "contract_terms",
                     "contract_deadlines", "case_search", "case_cite",
                     "modes", "compare"]
    assert mf.ingests[0].kind == "contract"
    assert mf.ingests[0].trust == "untrusted"  # private docs are untrusted
    assert mf.license in {"MIT", "Apache-2.0"}


def test_capability_relation_lookup():
    mf = LegalDoomModule.manifest
    cap = mf.capability("ask")
    assert cap is not None and cap.relation == "legal_answer"
    assert mf.capability("nope") is None


def _seat(pin):
    """A fresh Space seat for interface tests (no store is opened)."""
    from kainos.module.space import Space

    s = Space()
    s.install(LegalDoomModule(pin=pin))
    return s._seats["legal"].module, s._seats["legal"].board


def test_unknown_capability_is_named():
    m, board = _seat({"home": str(legal_home())})
    with pytest.raises(CapabilityGap, match="not declared"):
        m.provide("ride_the_lightning", {}, board)


def test_missing_codex_is_a_named_gap_not_a_crash(monkeypatch):
    # construction survives a missing checkout; the gap comes out of the
    # module surface
    monkeypatch.setenv("LEGAL_DOOM_HOME", "/nonexistent/legal-doom")
    m = LegalDoomModule()
    s = __import__("kainos.module.space", fromlist=["Space"]).Space()
    s.install(m)
    board = s._seats["legal"].board
    with pytest.raises(CapabilityGap, match="codex"):
        m.provide("verticals", {}, board)


@pytest.mark.skipif(not HAS_CODEX, reason="legal-doom checkout/store not reachable (P3.01)")
class TestWithCodex:
    @pytest.fixture(autouse=True)
    def _space(self):
        from kainos.module.space import Space

        s = Space()
        s.install(LegalDoomModule())
        self._module = s._seats["legal"].module
        self._board = s._seats["legal"].board

    def _provide(self, cap: str, payload: dict):
        return self._module.provide(cap, payload, self._board)[-1]

    def test_pin_records_commit_and_store(self):
        m = self._module
        assert len(m._pin["commit"]) == 12
        import os
        assert os.path.exists(m._pin["store"])

    def test_verticals_are_the_codex_surface(self):
        v = self._provide("verticals", {}).context.data
        ids = {x["id"] for x in v["verticals"]}
        assert {"housing", "criminal", "contract", "secured", "llc"} <= ids

    def test_ask_matches_the_owner_golden(self):
        a = self._provide(
            "ask",
            {"vertical": "contract",
             "answers": {"loc_state": "FL", "role": "buyer",
                         "issue": "not_delivered", "contract_form": "oral",
                         "deal_amount": "over_500", "merchant": "no",
                         "date": "2026-04-03"}},
        ).context.data
        cites = {f["citation"] for f in a["findings"]}
        assert "F.S. § 95.11" in cites and "T.C.A. § 28-3-109" not in cites
        assert a["oracles"]["contract_sol"]["value"]["deadline"] == "2031-04-03"

    def test_ask_with_raw_facts(self):
        # the raw-facts path: CaseFact(predicate, args) dicts, exactly the
        # compiler output (facts_from_answers), not wizard answers
        a = self._provide(
            "ask",
            {"facts": [{"predicate": "location",
                        "args": {"state": "TN"}},
                       {"predicate": "contract_claim",
                        "args": {"party": "buyer",
                                 "issue": "defective_goods",
                                 "form": "written",
                                 "amount": "over_500",
                                 "merchant": True,
                                 "date": "2026-09-10"}}]},
        ).context.data
        cites = {f["citation"] for f in a["findings"]}
        assert "T.C.A. § 47-2-314" in cites\
            and "T.C.A. § 28-3-109" in cites

    def test_empty_facts_is_named(self):
        with pytest.raises(CapabilityGap, match="needs"):
            self._module.provide("ask", {"facts": []}, self._board)

    def test_citation_roundtrip(self):
        body = self._provide("citations",
                             {"section": "T.C.A. § 47-2-314"}).context.data
        assert body["citation"] == "T.C.A. § 47-2-314"
        assert "47-2-314" in body["section_id"] or "/" in body["section_id"]

    def test_coverage_gate(self):
        out = self._provide("coverage", {"jurisdiction": "tn"}).context.data
        assert out["jurisdiction"] == "tn"
        rep = out["coverage"]
        assert rep.get("ok") is True and rep.get("release") == "r76"

    def test_deadlines_needs_the_document(self):
        with pytest.raises(CapabilityGap, match="doc"):
            self._module.provide("contract_deadlines", {}, self._board)


def json_rep(x) -> str:
    import json
    return json.dumps(x, default=str, sort_keys=True)


# the manifest must survive its wire form (install identity)
def test_manifest_wire_roundtrip():
    from kainos.module.manifest import Manifest

    mf = LegalDoomModule.manifest
    again = Manifest.from_dict(mf.to_dict())
    assert [c.name for c in again.capabilities] == \
        [c.name for c in mf.capabilities]
    assert again.digest() == mf.digest()
