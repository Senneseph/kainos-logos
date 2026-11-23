"""The 5e rulebook as pinned, span-citable prose (SRD 5.2.1, CC-BY-4.0).

The open5e pack (data.py) is structured *gameplay data* — stat blocks,
spells, equipment. This module is the other half of "the module knows the
rules": the rulebook PROSE, pinned from
``your5e/5e-srd-markdown`` (the unconverted, verbatim CC-BY-4.0 SRD 5.2.1
text), split at section headers, and served with verbatim spans + file
hashes — the same citation discipline as the legal-doom codex.

Everything here is read-only and deterministic: no state, no RNG, no
clock. The text is the SRD's; the pin is ours.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


def _pack() -> Path:
    env = os.environ.get("KAINOS_DND_DATA")
    if env:
        return Path(env) / "srd521"
    for n in (3, 4):
        cand = Path(__file__).resolve().parents[n] / "data" / "dnd" / "srd521"
        if cand.exists():
            return cand
    raise RulesPackError("srd521 pack not found — set KAINOS_DND_DATA")


_PACK = _pack()
_FILE = "SRD_CC_v5.2.1.untouched.md"
_TITLE_RE = re.compile(r"^# +\*\*(.+?)\*\*\s*$")
_PLAIN_RE = re.compile(r"^# +(.+?)\s*$")


class RulesPackError(Exception):
    """The pinned rulebook is missing or its hash does not match."""


@dataclass(frozen=True)
class Section:
    """One SRD section: title + character span in the pinned file."""

    title: str
    start: int  # char offset of the header line
    end: int    # char offset just past the section's last line
    text: str   # the section text (header included) — a verbatim file slice

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()

    @property
    def citation(self) -> str:
        pin = PIN_SHA256
        return (f'SRD 5.2.1, "{self.title}" (chars {self.start}:{self.end} '
                f"of {_FILE}, file sha256 {pin[:12]}…)")


@lru_cache(maxsize=1)
def _load() -> tuple[str, str]:
    manifest = json.loads((_PACK / "manifest.json").read_text(encoding="utf-8"))
    path = _PACK / _FILE
    if not path.exists():
        raise RulesPackError(f"pinned SRD missing: {path}")
    data = path.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    if sha != manifest["file"]["sha256"] or len(data) != manifest["file"]["bytes"]:
        raise RulesPackError(f"SRD pin broken: got sha256 {sha[:12]}…")
    return data.decode("utf-8"), sha


def _pin() -> str:
    return _load()[1]


PIN_SHA256: str = _pin()  # computed once at import (verified against the pin)


def srd_text() -> str:
    """The full pinned SRD text (hash-verified on load)."""
    return _load()[0]


def pin() -> dict:
    """The pin record (repo, commit, file hash) — for cards and boards."""
    manifest = json.loads((_PACK / "manifest.json").read_text(encoding="utf-8"))
    return {**manifest["pin"], "sha256": _load()[1]}


@lru_cache(maxsize=1)
def sections() -> tuple[Section, ...]:
    """All SRD sections, in document order, each a verbatim file slice."""
    text = _load()[0]
    lines = text.splitlines(keepends=True)
    hits: list[tuple[int, int, str]] = []  # (line_idx, offset, title)
    off = 0
    for i, line in enumerate(lines):
        m = _TITLE_RE.match(line) or _PLAIN_RE.match(line)
        if m:
            hits.append((i, off, m.group(1).strip()))
        off += len(line)
    out: list[Section] = []
    for j, (li, o, title) in enumerate(hits):
        end = hits[j + 1][1] if j + 1 < len(hits) else len(text)
        out.append(Section(title=title, start=o, end=end, text=text[o:end]))
    return tuple(out)


@lru_cache(maxsize=1)
def _titles() -> dict[str, Section]:
    out: dict[str, Section] = {}
    for s in sections():
        norm = _norm(s.title)
        if norm and norm not in out:  # first section wins on title clashes
            out[norm] = s
    return out


def _norm(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


def get(title: str) -> Section | None:
    """Fetch a section by (nearly exact) title: 'Combat', 'Making an Attack'."""
    return _titles().get(_norm(title))


def _score(s: Section, terms: list[str]) -> tuple[int, int]:
    body = _norm(s.title) + " " + _norm(s.text[:4000])
    title = _norm(s.title)
    return (sum(title.count(t) for t in terms),
            sum(body.count(t) for t in terms))


def search(query: str, limit: int = 5) -> list[dict]:
    """Rank sections by term coverage (title hits first), doc order on ties."""
    terms = [t for t in _norm(query).split() if len(t) > 1]
    if not terms:
        return []
    ranked = sorted(
        sections(),
        key=lambda s: (-_score(s, terms)[1], -_score(s, terms)[0], s.start),
    )
    ranked = [s for s in ranked if _score(s, terms)[1] > 0][:limit]

    return [
        {
            "section": s.title,
            "chars": [s.start, s.end],
            "sha256": s.sha256,
            "citation": s.citation,
            "excerpt": _excerpt(s.text, terms),
        }
        for s in ranked
    ]


def _excerpt(text: str, terms: list[str], span: int = 420) -> str:
    """A verbatim window around the first cluster of query hits."""
    low = text.lower()
    firsts = [low.find(t) for t in terms if t in low]
    if not firsts:
        return text[:span].strip()
    a = max(0, min(firsts) - 200)
    return text[a:a + span].strip()


def toc() -> list[str]:
    """Top-level section titles (deduped, document order)."""
    seen: list[str] = []
    for s in sections():
        if s.title not in seen:
            seen.append(s.title)
    return seen


def section_list() -> list[str]:
    return [s.title for s in sections()]
