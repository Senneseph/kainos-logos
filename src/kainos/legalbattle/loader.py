"""legalbattle — the comparative benchmark's golden set (S3.1 / M3.5).

The shared question set for ``e7.legalbattle`` (kainos-logos vs the
frontier LLMs, identical questions, pinned versions). The loader:

* resolves the set manifest (``tests/fixtures/legalbattle/set.json``)
  into normalized questions — the referenced legal-doom golden set is
  checked against the pin (commit + file sha256) and is REFUSED, not
  trusted, on identity mismatch (the corpus discipline: report, never
  silently trust);
* reports coverage HONESTLY: each question's expected citations are
  resolved against the pinned codex, and a question whose titles are
  not in the pack is a *named gap* (the P11 discipline measured
  outward — a Kainos instance must say "not in the pinned corpus"
  there, while an LLM answers from an unverifiable mixture);
* is deterministic: the same inputs serialize byte-identically.

The benchmark itself (the LLM runs) needs approved spend (A5); the
set and its loader are the spend-free half.
"""
from __future__ import annotations

import hashlib
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_FIXTURES = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "legalbattle"


class GoldenSetError(ValueError):
    """A named failure at the golden-set boundary."""


@dataclass(frozen=True)
class GoldenQuestion:
    id: str
    question: str
    jurisdiction: str
    expected_citations: tuple[str, ...]
    expected_answer: str
    tier: str
    source: str
    pin: str = ""
    # coverage: "covered" | "partial" | "gap" | "unchecked"
    coverage: str = field(default="unchecked", compare=False)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_set(
    fixtures: str | Path = DEFAULT_FIXTURES,
    leddom_home: str | Path | None = None,
) -> list[GoldenQuestion]:
    """Resolve the manifest into normalized questions.

    Raises :class:`GoldenSetError` on a missing file or a
    referenced-file identity mismatch — a mismatched pin is a refused
    set, never a silently trusted one.
    """
    fx = Path(fixtures)
    manifest = json.loads((fx / "set.json").read_text(encoding="utf-8"))
    questions: list[GoldenQuestion] = []

    for seed in manifest["seeds"]:
        if seed["kind"] == "referenced":
            if leddom_home is None:
                raise GoldenSetError(
                    "referenced seed needs the legal-doom checkout "
                    "(leddom_home / LEGAL_DOOM_HOME)")
            ref = Path(leddom_home) / seed["path"]
            if not ref.exists():
                raise GoldenSetError(f"referenced file missing at pin: {ref}")
            got = _sha256(ref)
            if got != seed["file_sha256"]:
                raise GoldenSetError(
                    f"referenced set identity mismatch at {ref}: "
                    f"manifest {seed['file_sha256'][:12]}… vs file "
                    f"{got[:12]}… (re-pin after a legal-doom pin move)")
            pin = f"legal-doom@{seed['commit']}"
            for item in json.loads(ref.read_text(encoding="utf-8")):
                # two shapes in the source set: {question, expect.citations}
                # and the state-pack shape {story, expect.must_bind}
                expect = item.get("expect", {})
                questions.append(GoldenQuestion(
                    id=item["id"],
                    question=item.get("question") or item.get("story", ""),
                    jurisdiction=item.get("jurisdiction", ""),
                    expected_citations=tuple(
                        expect.get("citations")
                        or expect.get("must_bind") or []),
                    expected_answer=json.dumps(
                        expect.get("status") or expect,
                        sort_keys=True),
                    tier=seed.get("tier", "T1"),
                    source=str(ref),
                    pin=pin,
                ))
        elif seed["kind"] == "local":
            local = json.loads((fx / seed["file"]).read_text(encoding="utf-8"))
            for item in local["questions"]:
                questions.append(GoldenQuestion(
                    id=item["id"],
                    question=item["question"],
                    jurisdiction=item["jurisdiction"],
                    expected_citations=tuple(item["expected_citations"]),
                    expected_answer=item["expected_answer"],
                    tier=item["tier"],
                    source=item["source"],
                ))
        else:
            raise GoldenSetError(f"unknown seed kind: {seed['kind']!r}")
    return questions


def check_coverage(
    questions: list[GoldenQuestion],
    leddom_home: str | Path,
) -> list[GoldenQuestion]:
    """Resolve each question's expected citations against the pinned
    store; return the questions with their coverage set.

    ``covered`` = every expected citation resolves; ``partial`` = some;
    ``gap`` = none (the honest named gap the benchmark reports).
    """
    src = str(Path(leddom_home) / "src")
    if src not in sys.path:
        sys.path.insert(0, src)
    from leddom.store import Store  # type: ignore[import-not-found]
    store = Store.open(str(Path(leddom_home) / "data" / "leddom.sqlite"))
    # the store's own citation vocabulary: the exact T1 resolution (the
    # same column the citations capability matches — id schemes differ
    # per pack, but the citation string is the pack's own name for it)
    cited = {row["citation"] for row in
             store.conn.execute("SELECT citation FROM sections")}
    out: list[GoldenQuestion] = []
    for q in questions:
        if not q.expected_citations:
            out.append(q)
            continue
        resolved = sum(1 for c in q.expected_citations if c in cited)
        n = len(q.expected_citations)
        cov = ("covered" if resolved == n
               else "partial" if resolved else "gap")
        out.append(GoldenQuestion(
            id=q.id, question=q.question, jurisdiction=q.jurisdiction,
            expected_citations=q.expected_citations,
            expected_answer=q.expected_answer, tier=q.tier,
            source=q.source, pin=q.pin, coverage=cov,
        ))
    return out


def fingerprint(questions: list[GoldenQuestion]) -> str:
    """The sha256 of the serialized set — the ledgered fact."""
    blob = json.dumps([
        {"id": q.id, "question": q.question, "jurisdiction": q.jurisdiction,
         "expected_citations": list(q.expected_citations),
         "expected_answer": q.expected_answer, "tier": q.tier,
         "source": q.source, "pin": q.pin, "coverage": q.coverage}
        for q in questions
    ], sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()
