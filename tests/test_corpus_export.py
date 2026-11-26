"""Tests for kainos.corpus — the white-matter corpus exporter (04-W0, S0.1).

Hermetic: builds a tiny fixture repo (spec + organ doc + ADR + experiment
pair) in a temp dir; no network, no devcodex binary required.
"""

from __future__ import annotations

import json
from pathlib import Path

from kainos.corpus import corpus_bytes, export_corpus, harvest, verify_corpus

SPEC = """{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "kainos/test/1",
  "title": "Test Thing",
  "description": "A schema for testing the corpus harvesters.",
  "type": "object",
  "required": ["kind"],
  "properties": {"kind": {"type": "string"}},
  "$defs": {
    "Part": {"type": "object", "description": "A part of the thing."}
  }
}
"""

ORGAN_INIT = '''"""kainos.thing — a test organ.

The second line is implementation detail.
"""
'''

ADR_MD = """# ADRs

## ADR-0001 — First decision

Status: accepted.

Body of the first ADR.

## ADR-0002 — Second decision

Status: proposed.

Body of the second ADR.
"""

EVIDENCE = {"config": {"n": 2}, "results": [{"id": "a", "ok": True}]}


def _make_repo(root: Path) -> None:
    (root / "specs").mkdir(parents=True)
    (root / "specs" / "thing.schema.json").write_text(SPEC, encoding="utf-8")
    organ = root / "src" / "kainos" / "thing"
    organ.mkdir(parents=True)
    (organ / "__init__.py").write_text(ORGAN_INIT, encoding="utf-8")
    plan = root / "plan"
    plan.mkdir()
    (plan / "03-adr.md").write_text(ADR_MD, encoding="utf-8")
    results = root / "results"
    results.mkdir()
    (results / "e9.1.json").write_text(json.dumps(EVIDENCE), encoding="utf-8")
    (results / "e9.1.md").write_text("# Experiment results\n\n| e9.1 | PASS | 1.0 |\n", encoding="utf-8")
    # a sibling summary file sharing the stem prefix (the e7.* collision class)
    (results / "e7.dnd.json").write_text(json.dumps({"kind": "summary"}), encoding="utf-8")
    (results / "e7.dnd.evidence.json").write_text(json.dumps({"kind": "evidence"}), encoding="utf-8")


def test_harvest_kinds_present(tmp_path: Path) -> None:
    _make_repo(tmp_path)
    tuples = harvest(tmp_path)
    kinds = {t.kind for t in tuples}
    assert kinds == {"spec", "organ", "adr", "experiment"}
    ids = [t.id for t in tuples]
    assert "spec:kainos/test/1" in ids
    assert "spec:kainos/test/1:Part" in ids
    assert "organ:thing" in ids
    assert "adr:0001" in ids
    assert "adr:0002" in ids


def test_experiment_ids_unique_and_slots(tmp_path: Path) -> None:
    _make_repo(tmp_path)
    tuples = harvest(tmp_path)
    exp_ids = [t.id for t in tuples if t.kind == "experiment"]
    assert len(exp_ids) == len(set(exp_ids)), "experiment ids must be unique"
    # the e7.* collision class: summary and evidence are distinct ids
    assert "exp:root/e7.dnd:summary" in exp_ids
    assert "exp:root/e7.dnd:evidence" in exp_ids
    assert "exp:root/e9.1:summary" in exp_ids  # no .evidence sibling -> summary slot
    assert "exp:root/e9.1:narrative" in exp_ids


def test_corpus_deterministic_bytes(tmp_path: Path) -> None:
    _make_repo(tmp_path)
    b1 = corpus_bytes(harvest(tmp_path))
    b2 = corpus_bytes(harvest(tmp_path))
    assert b1 == b2
    # sorted by id, one canonical JSON per line
    lines = b1.decode("utf-8").splitlines()
    ids = [json.loads(l)["id"] for l in lines]
    assert ids == sorted(ids)
    for l in lines:
        obj = json.loads(l)
        assert obj == json.loads(json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True))
        assert obj["schema"] == "kainos/corpus/1"
        assert obj["tier"] == "T1"
        assert obj["ref"], "every tuple must carry a re-derivation ref"
        assert obj["description"], "every tuple must carry a natural-language side"


def test_export_and_verify_roundtrip(tmp_path: Path) -> None:
    _make_repo(tmp_path)
    out = tmp_path / "out" / "corpus.jsonl"
    counts = export_corpus(tmp_path, out)
    assert counts["total"] > 0
    report = verify_corpus(tmp_path, out)
    assert report == {"kept": counts["total"], "dropped": 0, "total": counts["total"]}


def test_verify_reports_drops_never_hides(tmp_path: Path) -> None:
    _make_repo(tmp_path)
    out = tmp_path / "corpus.jsonl"
    export_corpus(tmp_path, out)
    # mutate a source: the ADR tuple can no longer re-derive identically
    adr = tmp_path / "plan" / "03-adr.md"
    adr.write_text(ADR_MD + "\nChanged.\n", encoding="utf-8")
    report = verify_corpus(tmp_path, out)
    assert report["dropped"] >= 1, "drift must surface as drops"
    assert report["kept"] + report["dropped"] == report["total"]


def test_missing_sections_yield_no_tuples(tmp_path: Path) -> None:
    # an empty repo dir: harvesters degrade to empty, nothing raises
    assert harvest(tmp_path) == []
