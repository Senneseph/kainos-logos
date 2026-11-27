"""S3.1 — the legalbattle golden set: identity, honesty, determinism.

The set is the shared question set for e7.legalbattle. The contract:
the referenced legal-doom goldens are verified at the pin (a mismatch
is a REFUSED set, never silently trusted); coverage is reported
honestly (a title not in the pinned GA pack is a named gap); and the
same inputs serialize byte-identically (the set's fingerprint is the
ledgered fact).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kainos.legalbattle import (
    GoldenSetError,
    check_coverage,
    fingerprint,
    load_set,
)


def _pin_home() -> Path | None:
    try:
        from kainos.legal.artifacts import resolve_pin
        return Path(resolve_pin()["home"])
    except Exception:  # noqa: BLE001
        return None


@pytest.fixture(scope="module")
def leddom_home() -> Path:
    home = _pin_home()
    assert home is not None, "legal-doom checkout absent"
    return home


def test_load_resolves_referenced_plus_local(leddom_home: Path) -> None:
    qs = load_set(leddom_home=leddom_home)
    ids = [q.id for q in qs]
    # 264 referenced + 3 local estate goldens — no drops, no dups
    assert len(qs) == 267
    assert len(set(ids)) == 267
    est = {q.id for q in qs if q.id.startswith("estate-ga-")}
    assert est == {
        "estate-ga-trust-shield",
        "estate-ga-incapacity-stewardship",
        "estate-ga-benefits-resource-limit",
    }
    # the referenced set carries its pin identity
    tn = next(q for q in qs if q.id == "housing-ouster-stay-01")
    assert tn.pin.startswith("legal-doom@")
    assert tn.expected_citations


def test_mismatched_reference_is_refused(leddom_home: Path, tmp_path: Path) -> None:
    # tamper the manifest's file sha256 -> the loader must refuse
    fx = tmp_path
    import json

    real = Path("tests/fixtures/legalbattle")
    manifest = json.loads((real / "set.json").read_text())
    for seed in manifest["seeds"]:
        if seed["kind"] == "referenced":
            seed["file_sha256"] = "0" * 64
    (fx / "set.json").write_text(json.dumps(manifest))
    for f in ("estate-ga.json",):
        (fx / f).write_text((real / f).read_text())
    with pytest.raises(GoldenSetError, match="identity mismatch"):
        load_set(fixtures=fx, leddom_home=leddom_home)


def test_estate_ga_coverage_is_an_honest_gap(leddom_home: Path) -> None:
    """The estate GA goldens' titles are NOT in the pinned GA pack —
    the coverage report must say 'gap' (the named gap), not pretend
    the citations are T1-verified."""
    qs = load_set(leddom_home=leddom_home)
    with_cov = check_coverage(qs, leddom_home)
    cov = {q.id: q.coverage for q in with_cov}
    # the three estate questions: none of their expected citations
    # resolve in the current GA pack (tit. 53/45/31 + the federal SSI
    # text are not in the packs) — an honest gap, reported
    for qid in ("estate-ga-trust-shield", "estate-ga-incapacity-stewardship",
                "estate-ga-benefits-resource-limit"):
        assert cov[qid] in ("gap", "partial"), (
            f"{qid}: expected an honest gap/partial against the current "
            f"pin, got {cov[qid]!r} — coverage is reported, not trusted")
    # and the referenced TN goldens DO resolve (their titles are the
    # codex's own) — the contrast the benchmark reports
    tn = next(q for q in with_cov if q.id == "housing-ouster-stay-01")
    assert tn.coverage == "covered"


def test_fingerprint_is_deterministic(leddom_home: Path) -> None:
    a = fingerprint(load_set(leddom_home=leddom_home))
    b = fingerprint(load_set(leddom_home=leddom_home))
    assert a == b
    assert len(a) == 64
