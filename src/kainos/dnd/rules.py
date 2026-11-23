"""Rulebook as pinned, span-citable prose — one engine, two volumes.

Volumes (each pinned, hash-verified, read-only, deterministic):

* ``srd521`` — the 5e rulebook: SRD 5.2.1 (CC-BY-4.0), one verbatim
  markdown from ``your5e/5e-srd-markdown``. The original volume; the
  legacy module-level API here (``srd_text``, ``pin``, ``sections``,
  ``get``, ``search``, ``toc``, ``PIN_SHA256``) all still mean "the
  5e volume", so no caller changes.
* ``srd35`` — the 3.5 rulebook: the Revised (v.3.5) System Reference
  Document under the Open Game License v1.0a (WotC 2003), 87 section
  files from ``olimot/srd-v3.5-md``, concatenated into one verbatim doc.

What "citable" means in both volumes: every section is a **character
span** of the pinned doc whose sha256 you can recompute, and the doc
itself is hash-pinned (a broken pin hard-fails install — the legal-doom
discipline). No state, no RNG, no clock: the text is the SRD's, the pin
is ours.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


# ── errors & roots ──────────────────────────────────────────────────────
class RulesPackError(Exception):
    """A pinned rulebook volume is missing or its hash does not match."""


def _data_root() -> Path:
    env = os.environ.get("KAINOS_DND_DATA")
    if env:
        return Path(env)
    for n in (3, 4):
        cand = Path(__file__).resolve().parents[n] / "data" / "dnd"
        if cand.exists():
            return cand
    raise RulesPackError("data/dnd not found — set KAINOS_DND_DATA")


_DATA = _data_root()


# ── a section: a verbatim char slice of a pinned doc ────────────────────
@dataclass(frozen=True)
class Section:
    """One section: title + a char span in its volume's pinned doc."""

    title: str
    start: int          # char offset of the header line
    end: int            # char offset just past the section's last line
    text: str           # the section text (header included), verbatim
    volume: str
    file_label: str     # the pinned file the span was measured in

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()

    @property
    def citation(self) -> str:
        pin = PIN_SHA256 if self.volume == "srd521" \
            else volume("srd35").doc_sha256
        return (f'{self._prefix()}, "{self.title}" (chars {self.start}:'
                f'{self.end} of {self.file_label}, '
                f"doc sha256 {pin[:12]}…)")

    def _prefix(self) -> str:
        return "SRD 5.2.1" if self.volume == "srd521" else "SRD 3.5"


# ── heading matchers (per-volume: the SRDs format differently) ──────────
_5E_TITLE = [re.compile(r"^# +\*\*(.+?)\*\*\s*$"),
             re.compile(r"^# +(.+?)\s*$")]
_35_H1 = re.compile(r"^# +(.+?)\s*$")
_35_H2 = re.compile(r"^(#{2,3}) +(.+?)\s*$")


def _split_5e(text: str) -> list[tuple[int, int, str]]:
    lines = text.splitlines(keepends=True)
    hits: list[tuple[int, str]] = []
    off = 0
    for line in lines:
        m = _5E_TITLE[0].match(line) or _5E_TITLE[1].match(line)
        if m:
            hits.append((off, m.group(1).strip()))
        off += len(line)
    out: list[tuple[int, int, str]] = []
    for i, (s, ti) in enumerate(hits):
        e = hits[i + 1][0] if i + 1 < len(hits) else len(text)
        out.append((s, e, ti))
    return out


@dataclass
class Volume:
    """One pinned rulebook corpus."""

    name: str            # "srd521" | "srd35"
    edition: str         # the edition key this volume serves
    root: Path
    files: list[str]     # pinned file paths, in document order
    file_meta: dict      # {relpath: {size, sha256}}
    source_repo: str
    source_commit: str
    license: str
    doc_label: str       # how the doc is named in citations

    @property
    def doc_sha256(self) -> str:
        return _doc(self.name)[1]


# ── the pinned doc (hash-verified on first use, cached) ─────────────────
@lru_cache(maxsize=4)
def _doc(name: str) -> tuple[str, str]:
    vol = _spec(name)
    parts: list[str] = []
    for rel in vol.files:
        p = vol.root / rel
        if not p.exists():
            raise RulesPackError(f"{name}: pinned file missing: {rel}")
        data = p.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        meta = vol.file_meta[rel]
        if sha != meta["sha256"] or len(data) != meta["size"]:
            raise RulesPackError(f"{name} pin broken at {rel}: "
                                 f"got sha256 {sha[:12]}…")
        parts.append(data.decode("utf-8"))
    text = "\n".join(parts)
    return text, hashlib.sha256(text.encode("utf-8")).hexdigest()


@lru_cache(maxsize=4)
def _spec(name: str) -> Volume:
    root = _DATA / name
    manifest_p = root / "manifest.json"
    if not manifest_p.exists():
        raise RulesPackError(f"rulebook volume {name!r} not found at {root}")
    m = json.loads(manifest_p.read_text(encoding="utf-8"))
    files = m.get("files")
    if files:  # multi-file (srd35)
        names = [f["path"] for f in files]
        meta = {f["path"]: {"size": f["size"], "sha256": f["sha256"]}
                for f in files}
    else:      # single-file (srd521)
        names = [m["file"]["name"]]
        meta = {m["file"]["name"]: {"size": m["file"]["bytes"],
                                    "sha256": m["file"]["sha256"]}}
    src = m.get("source") or m.get("pin") or {}
    if name == "srd521":
        license = m["file"].get("license", "CC-BY-4.0")
        edition = "dnd-5e"
    else:
        license = m.get("license", "OGL-1.0a")
        edition = m.get("edition", "dnd-3.5")
    return Volume(
        name=name,
        edition=edition,
        root=root,
        files=names,
        file_meta=meta,
        source_repo=src.get("source_repo", src.get("repo", "")),
        source_commit=src.get("source_commit", src.get("commit", "")),
        license=license,
        doc_label=name,
    )


@lru_cache(maxsize=4)
def _vols() -> dict[str, Volume]:
    return {name: _spec(name) for name in ("srd521", "srd35")}


# computed at import for the LEGACY 5e API — a broken 5e pin fails import
PIN_SHA256: str = _doc("srd521")[1]


def volumes() -> list[str]:
    return ["srd521", "srd35"]


def volume(name: str) -> Volume:
    if name not in _vols():
        raise RulesPackError(f"unknown rulebook volume {name!r}; "
                             f"valid: {', '.join(volumes())}")
    return _vols()[name]


# ── legacy 5e API (unchanged signatures; all mean the srd521 volume) ────
def srd_text() -> str:
    """The full pinned SRD 5.2.1 text (hash-verified on load)."""
    return _doc("srd521")[0]


def pin() -> dict:
    """The 5e pin record (repo, commit, doc hash) — for cards and boards."""
    vol = volume("srd521")
    return {**vol, "sha256": vol.doc_sha256} if False else {
        "source_repo": vol.source_repo,
        "source_commit": vol.source_commit,
        "license": vol.license,
        "sha256": vol.doc_sha256,
    }


@lru_cache(maxsize=4)
def _sections(name: str) -> tuple[Section, ...]:
    text = _doc(name)[0]
    vol = _spec(name)
    if name == "srd521":
        spans5e = _split_5e(text)
        return tuple(
            Section(title=ti, start=s, end=e, text=text[s:e],
                    volume="srd521", file_label=vol.files[0])
            for s, e, ti in spans5e)
    # srd35: each file has ONE H1 (the file's title); its H2/H3 headings
    # are the sections. Spans are measured in the concatenated doc, so
    # every section is still a verbatim slice of one pinned string.
    file_title: dict[str, str] = {}
    file_span: dict[str, tuple[int, int]] = {}
    for rel in vol.files:
        data = (vol.root / rel).read_bytes().decode("utf-8")
        base = text.index(data)
        h1 = next((_35_H1.match(l) for l in data.splitlines()
                   if _35_H1.match(l)), None)
        file_title[rel] = h1.group(1).strip() if h1 else rel
        file_span[rel] = (base, base + len(data))
    spans: list[tuple[int, int, str, str]] = []  # (start, end, title, rel)
    for rel in vol.files:
        data = (vol.root / rel).read_bytes().decode("utf-8")
        base = file_span[rel][0]
        offs: list[tuple[int, str]] = []
        off = 0
        for line in data.splitlines(keepends=True):
            m = _35_H2.match(line)
            if m:
                offs.append((off, f"{file_title[rel]} / {m.group(2).strip()}"))
            off += len(line)
        for i, (s, ti) in enumerate(offs):
            e = offs[i + 1][0] if i + 1 < len(offs) else len(data)
            spans.append((base + s, base + e, ti, rel))
    spans.sort()
    return tuple(
        Section(title=ti, start=s, end=e, text=text[s:e],
                volume="srd35", file_label=rel)
        for s, e, ti, rel in spans)


@lru_cache(maxsize=8)
def _titles(name: str) -> dict[str, Section]:
    out: dict[str, Section] = {}
    for s in _sections(name):
        norm = _norm(s.title)
        tail = _norm(s.title.split(" / ")[-1])
        if norm and norm not in out:
            out[norm] = s
        if tail and tail not in out:  # bare heading match ("Dice", "Combat")
            out[tail] = s
    return out


def _norm(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


# ── the per-volume reader API ───────────────────────────────────────────
def sections_of(name: str) -> tuple[Section, ...]:
    volume(name)  # named gap for unknown volumes
    return _sections(name)


def get_in(name: str, title: str) -> Section | None:
    """Fetch a section by (nearly exact) title, within one volume."""
    return _titles(name).get(_norm(title))


def _score(s: Section, terms: list[str]) -> tuple[int, int]:
    body = _norm(s.title) + " " + _norm(s.text[:4000])
    return (sum(s.title.lower().count(t) for t in terms),
            sum(body.count(t) for t in terms))


def search_of(name: str, query: str, limit: int = 5) -> list[dict]:
    """Rank a volume's sections by term coverage (doc order on ties)."""
    terms = [t for t in _norm(query).split() if len(t) > 1]
    if not terms:
        return []
    ranks = [(s, _score(s, terms)) for s in _sections(name)]
    ranked = sorted(ranks, key=lambda p: (-p[1][1], -p[1][0], p[0].start))
    ranked = [p for p in ranked if p[1][1] > 0][:limit]
    return [
        {
            "section": s.title,
            "chars": [s.start, s.end],
            "sha256": s.sha256,
            "citation": s.citation,
            "excerpt": _excerpt(s.text, terms),
        }
        for s, _ in ranked
    ]


def toc_of(name: str) -> list[str]:
    seen: list[str] = []
    for s in _sections(name):
        if s.title not in seen:
            seen.append(s.title)
    return seen


def text_of(name: str) -> str:
    """The full pinned doc of a volume (hash-verified on first use)."""
    volume(name)
    return _doc(name)[0]


def pin_for(name: str) -> dict:
    """A volume's pin record — the card/board/health face of the pin."""
    vol = volume(name)
    return {
        "pack": f"data/dnd/{name} (pinned, hash-manifested)",
        "srd_version": "5.2.1" if name == "srd521" else "3.5",
        "edition": vol.edition,
        "license": vol.license,
        "sha256": vol.doc_sha256,
        "source_repo": vol.source_repo,
        "source_commit": vol.source_commit,
        "files": len(vol.files),
    }


# ── legacy 5e shims (the module/tests/docs API for the 5e volume) ──────
def sections() -> tuple[Section, ...]:
    return _sections("srd521")


def get5e(title: str) -> Section | None:
    return _titles("srd521").get(_norm(title))


# NOTE: the ORIGINAL module-level `get`/`search`/`toc` names are preserved
# by the wrappers below so the 5e callers stay byte-compatible.
def get(title: str) -> Section | None:
    return get5e(title)


def search(query: str, limit: int = 5) -> list[dict]:
    return search_of("srd521", query, limit)


def toc() -> list[str]:
    return toc_of("srd521")


def section_list() -> list[str]:
    return [s.title for s in _sections("srd521")]


def _excerpt(text: str, terms: list[str], span: int = 420) -> str:
    """A verbatim window around the first cluster of query hits."""
    low = text.lower()
    firsts = [low.find(t) for t in terms if t in low]
    if not firsts:
        return text[:span].strip()
    a = max(0, min(firsts) - 200)
    return text[a:a + span].strip()
