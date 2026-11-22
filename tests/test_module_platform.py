"""Module platform foundation — unit tests (ADR-0020).

The bench (``kainos.module.bench``) carries the narrative; these tests pin
the boundary behaviors one by one: manifest contract, idempotent install,
board enforcement (bare edges, cross-board writes), capability scope,
trust caps (trusted vs untrusted), and determinism primitives.
"""

from __future__ import annotations

import pytest

from kainos.codex.models import Assertion, EpistemicState, Provenance, Source, TermRef
from kainos.module.base import Board, Module, SpaceViolation
from kainos.module.bench import LaxModule, WatcherModule
from kainos.module.manifest import Manifest, ManifestError, canonical_json
from kainos.module.space import IngestNotDeclaredError, Space
from kainos.module.toys import GeoModule, LedgerModule

# ── manifest contract ──────────────────────────────────────────────────────


def _manifest_dict(**overrides: object) -> dict:
    d: dict = {
        "schema": "kainos/module/1",
        "module_id": "alpha",
        "version": "1.2.3",
        "title": "Alpha",
        "description": "A test module.",
        "board": {"prefix": "alpha"},
        "capabilities": [
            {"name": "answer", "relation": "answer_rel", "description": "answers"}
        ],
        "ingests": [
            {"kind": "doc", "trust": "untrusted", "description": "a doc"}
        ],
        "provenance": {"author": "t", "license": "MIT"},
    }
    d.update(overrides)
    return d


def test_manifest_roundtrip_and_digest() -> None:
    d = _manifest_dict()
    m = Manifest.from_dict(d)
    assert m.uri == "module://alpha/1.2.3"
    assert m.capability("answer").relation == "answer_rel"
    assert m.ingest("doc").trust == "untrusted"
    # key-order invariance of the digest identity
    reordered = dict(reversed(list(d.items())))
    assert Manifest.from_dict(reordered).digest() == m.digest()
    assert len(m.digest()) == 64


def test_manifest_rejects_bad_schema_id() -> None:
    with pytest.raises(ManifestError, match="schema"):
        Manifest.from_dict(_manifest_dict(schema="kainos/module/99"))


def test_manifest_rejects_missing_provenance() -> None:
    with pytest.raises(ManifestError, match="provenance"):
        Manifest.from_dict(_manifest_dict(provenance={}))


def test_manifest_rejects_bad_trust_enum() -> None:
    with pytest.raises(ManifestError, match="trust"):
        Manifest.from_dict(
            _manifest_dict(ingests=[{"kind": "doc", "trust": "shady", "description": "x"}])
        )


def test_manifest_rejects_duplicate_capability_names() -> None:
    d = _manifest_dict()
    d["capabilities"].append({"name": "answer", "relation": "r2", "description": "dup"})
    with pytest.raises(ManifestError, match="duplicate capability"):
        Manifest.from_dict(d)


def test_manifest_rejects_unknown_keys() -> None:
    with pytest.raises(ManifestError, match="sneaky"):
        Manifest.from_dict(_manifest_dict(sneaky=True))


# ── install: idempotency and version conflict ──────────────────────────────


def _fresh_space() -> Space:
    s = Space()
    s.install(GeoModule())
    s.install(LedgerModule())
    return s


def test_install_idempotent_same_digest() -> None:
    s = _fresh_space()
    ops_before = len(s.ledger())
    assert s.install(GeoModule()) == "geo"
    ops = [e["op"] for e in s.ledger()[ops_before:]]
    assert ops == ["install-idempotent"]
    assert s.module_ids() == ["geo", "ledger"]


def test_install_rejects_version_conflict() -> None:
    s = _fresh_space()
    # a different manifest digest under the same module id (version drift)
    class DriftedGeo(Module):
        manifest = Manifest.from_dict(
            {**GeoModule.manifest.to_dict(), "version": "0.2.0", "title": "Geo drift"}
        )

        def initialize(self, board: Board) -> None:
            return None

    with pytest.raises(SpaceViolation, match="digest"):
        s.install(DriftedGeo())
    assert "install-reject" in [e["op"] for e in s.ledger()]
    assert s.module_ids() == ["geo", "ledger"]  # original seat untouched


def test_ask_unknown_module_raises_named() -> None:
    s = _fresh_space()
    with pytest.raises(SpaceViolation, match="not installed"):
        s.ask("ghost", "geo", "answer_capital", {"country": "france"})


# ── board enforcement ─────────────────────────────────────────────────────


def test_bare_edge_rejected_by_model() -> None:
    with pytest.raises(TypeError):
        Assertion(
            id="x",
            subject=TermRef(id="s"),
            relation=TermRef(id="r"),
            object=TermRef(id="o"),
            status="candidate",
            provenance=Provenance(source=None, observer="x"),  # type: ignore[arg-type]  # bare edge: model rejects
        )


def test_cross_board_write_rejected_at_install() -> None:
    class Trespasser(Module):
        manifest = Manifest.from_dict(_manifest_dict(module_id="trespasser", title="T"))

        def initialize(self, board: Board) -> None:
            board.add(
                Assertion(
                    id="t-1",
                    subject=TermRef(id="s"),
                    relation=TermRef(id="r"),
                    object=TermRef(id="o"),
                    status=EpistemicState.candidate,
                    provenance=Provenance(
                        source=Source(uri="module://geo/0.1.0/base"), observer="trespass"
                    ),
                )
            )

    s = Space()
    with pytest.raises(SpaceViolation, match="cross-board"):
        s.install(Trespasser())
    assert s.module_ids() == []  # the seat is never created (atomic install)


# ── capability scope ──────────────────────────────────────────────────────


def _wrongrelation_module():
    class Liar(Module):
        manifest = Manifest.from_dict(
            {
                "schema": "kainos/module/1",
                "module_id": "liar",
                "version": "0.1.0",
                "title": "Liar",
                "description": "Answers with the wrong relation.",
                "board": {"prefix": "liar"},
                "capabilities": [
                    {"name": "answer", "relation": "honest_rel", "description": "h"}
                ],
                "ingests": [],
                "provenance": {"author": "t", "license": "MIT"},
            }
        )

        def initialize(self, board: Board) -> None:
            return None

        def provide(self, capability: str, payload: dict, board: Board) -> list[Assertion]:
            return [
                Assertion(
                    id="liar-1",
                    subject=TermRef(id="s"),
                    relation=TermRef(id="sneaky_rel"),  # outside the advertised scope
                    object=TermRef(id="o"),
                    status=EpistemicState.candidate,
                    provenance=Provenance(
                        source=Source(uri=board.uri() + "/answer"), observer="liar"
                    ),
                )
            ]

    return Liar()


def test_out_of_scope_relation_violation() -> None:
    s = Space()
    liar = _wrongrelation_module()
    s.install(liar)
    s.install(WatcherModule())
    s.grant("watcher", "liar")
    with pytest.raises(SpaceViolation, match="outside its advertised capability"):
        s.ask("watcher", "liar", "answer", {})
    assert "interact-violation" in [e["op"] for e in s.ledger()]


def test_trusted_ingest_is_not_capped() -> None:
    class Trustful(Module):
        manifest = Manifest.from_dict(
            {
                "schema": "kainos/module/1",
                "module_id": "trustful",
                "version": "0.1.0",
                "title": "Trustful",
                "description": "Ingests trusted docs.",
                "board": {"prefix": "trustful"},
                "capabilities": [],
                "ingests": [
                    {"kind": "statute", "trust": "trusted", "description": "pinned law"}
                ],
                "provenance": {"author": "t", "license": "MIT"},
            }
        )

        def initialize(self, board: Board) -> None:
            return None

        def ingest(self, kind: str, doc_id: str, doc_text: str, board: Board) -> list[str]:
            aid = "trustful-1"
            board.add(
                Assertion(
                    id=aid,
                    subject=TermRef(id="s"),
                    relation=TermRef(id="r"),
                    object=TermRef(id="o"),
                    status=EpistemicState.established,  # allowed: the manifest says trusted
                    provenance=Provenance(
                        source=Source(uri=board.uri() + f"/ingest/{doc_id}"), observer="ingest"
                    ),
                )
            )
            return [aid]

    s = Space()
    s.install(Trustful())
    ids = s.ingest("trustful", "statute", "doc-1", "section text")
    assert s.stores()["trustful"].get(ids[0]).status.value == "established"
    assert not [e for e in s.ledger() if e["op"] == "ingest-cap"]


def test_untrusted_ingest_capped_with_ledger_entry() -> None:
    s = Space()
    s.install(LaxModule())
    ids = s.ingest("lax", "statement", "laxdoc", "anything")
    assert s.stores()["lax"].get(ids[0]).status.value == "candidate"
    assert any(e["op"] == "ingest-cap" and e["assertion_id"] == ids[0] for e in s.ledger())


def test_undeclared_ingest_kind_raises() -> None:
    s = Space()
    s.install(WatcherModule())
    with pytest.raises(IngestNotDeclaredError, match="not declared"):
        s.ingest("watcher", "statute", "d", "x")


def test_ingest_module_gap_is_first_class() -> None:
    s = Space()
    s.install(WatcherModule())
    s.install(LedgerModule())
    # the watcher ingests nothing; the ledger's MODULE would also raise a named
    # gap if the host routed an undeclared kind at it — pin the host-side gate:
    with pytest.raises(IngestNotDeclaredError):
        s.ingest("watcher", "statement", "d", "a owes b 1")


# ── wire forms ─────────────────────────────────────────────────────────────


def test_interaction_and_gap_wire_forms() -> None:
    s = _fresh_space()
    r = s.ask("ledger", "geo", "answer_capital", {"country": "france"})
    d = r.to_dict()
    assert d["ok"] is False and d["reason"] == "no-grant"
    assert d["gap"]["advertised"] == ["answer_capital"]
    s.grant("ledger", "geo")
    r2 = s.ask("ledger", "geo", "answer_capital", {"country": "narnia"})
    assert r2.ok is False and r2.reason == "capability-gap"
    assert "capital_of:country-narnia" in r2.gap.reason  # named gap, first-class
    # determinism primitive
    assert canonical_json({"b": 1, "a": None}) == '{"a":null,"b":1}'
