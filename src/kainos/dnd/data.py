"""The D&D gameplay data: the pinned open5e pack, indexed in memory.

Everything the module 'knows' about 5e material (monsters, spells, classes,
races, feats, conditions, equipment, magic items, backgrounds, planes,
spell lists) comes from data/dnd/open5e/ — a pinned, hash-manifested
snapshot of the open5e API (OGC: SRD 5.1 + OGL supplements; see
data/dnd/open5e/LICENSES.md and manifest.json). Every lookup returns an
item that carries its source document (document__title), so any card we
render can cite where the fact came from.
"""
from __future__ import annotations

import hashlib
import json
import os
from functools import cache
from pathlib import Path

from .editions import (
    EDITION_ORDER,
    EDITIONS,
    PLAYABLE_FROM_PACK,
    editions_map,
    playable_data_available,
)


def _dnd_root() -> Path:
    """The data/dnd root: KAINOS_DND_DATA env (container/product installs)
    > repo checkout (src/ layout) > installed-in-src layout."""
    env = os.environ.get("KAINOS_DND_DATA")
    if env:
        return Path(env)
    for n in (3, 4):  # site-packages vs src/ checkout layouts
        cand = Path(__file__).resolve().parents[n] / "data" / "dnd"
        if cand.exists():
            return cand
    raise RuntimeError(
        "data/dnd not found — set KAINOS_DND_DATA=/path/to/data/dnd")


PACK_DIR = _dnd_root() / "open5e"


def pack_dir() -> Path:
    return PACK_DIR


def manifest() -> dict:
    """The pack's pin manifest (per-file sha256 + counts + fetch date)."""
    return json.loads((PACK_DIR / "manifest.json").read_text(encoding="utf-8"))


def verify_pack(expected: str | None = None) -> dict:
    """Hash the pack against its manifest.

    `expected` (a whole-pack sha256) additionally binds the pack to that
    digest — the provenance bind the module records at install. Returns
    {ok, files_checked, mismatches, whole_sha256}.
    """
    man = manifest()
    dig = hashlib.sha256()
    mismatches: list[str] = []
    checked = 0
    for name in sorted(k for k in man["files"] if k != "manifest.json"):
        p = PACK_DIR / name
        pin = man["files"][name]
        if not p.exists():
            mismatches.append(f"missing {name}")
            continue
        blob = p.read_bytes()
        actual = hashlib.sha256(blob).hexdigest()
        checked += 1
        dig.update(name.encode("utf-8"))
        dig.update(blob)
        if actual != pin["sha256"]:
            mismatches.append(f"{name}: {actual[:12]} != {pin['sha256'][:12]}")
    whole = dig.hexdigest()
    ok = not mismatches and (expected is None or whole == expected)
    return {"ok": ok, "files_checked": checked, "mismatches": mismatches, "whole_sha256": whole}


# ── item indexes ─────────────────────────────────────────────────────────


def _load(kind: str) -> list[dict]:
    return json.loads((PACK_DIR / f"{kind}.json").read_text(encoding="utf-8"))["items"]


@cache
def _by_name(kind: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for it in _load(kind):
        name = it.get("name")
        if isinstance(name, str) and name and name not in out:
            out[name] = it
    return out


def _src(item: dict | None) -> str:
    if not item:
        return "?"
    return item.get("document__title") or "?"


def _cr_norm(v: object) -> float | None:
    """Normalize a Challenge Rating: 0.25 / 2 / "1/4" / "2" -> float, else
    None. The pack stores floats (open5e API); D&D players think in
    fractions, so the surface accepts both and they compare equal."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    if "/" in s:
        a, _, b = s.partition("/")
        try:
            return float(a) / float(b)
        except ValueError:
            return None
    try:
        return float(s)
    except ValueError:
        return None


class DndData:
    """Typed, citation-bearing access to the pack.

    Lookups by name are exact (case-insensitive) and return the raw item,
    which always carries `document__title` — the OGC source the fact comes
    from (rendered as a citation on every card).
    """

    def __init__(self, pack: Path | None = None) -> None:
        self._pack = pack or PACK_DIR

    # monsters
    def monsters(self, cr: float | str | None = None, kind: str | None = None,
                 limit: int = 24) -> list[dict]:
        out = _load("monsters")
        if cr is not None:
            want = _cr_norm(cr)
            if want is None:
                return []  # unparseable CR: match nothing, never everything
            out = [m for m in out if _cr_norm(m.get("cr")) == want]
        if kind:
            out = [m for m in out if (m.get("type") or "").lower() == kind.lower()]
        return out[:limit]

    def monster(self, name: str) -> dict | None:
        return _by_name("monsters").get(name.strip())

    def monster_names(self, cr: float | str | None = None) -> list[str]:
        return [m["name"] for m in self.monsters(cr=cr, limit=10**6)
                if m.get("name")]

    # spells
    def spells(self, level: int | None = None, school: str | None = None,
               limit: int = 32) -> list[dict]:
        out = _load("spells")
        if level is not None:
            out = [s for s in out if s.get("level_int") == level]
        if school:
            out = [s for s in out if (s.get("school") or "") == school]
        return out[:limit]

    def spell(self, name: str) -> dict | None:
        return _by_name("spells").get(name)

    def spell_names(self, level: int | None = None) -> list[str]:
        out = self.spells(level=level, limit=10_000)
        return [s["name"] for s in out]

    # classes / races / feats / conditions
    def classes(self) -> list[dict]:
        return _load("classes")

    def classes_names(self) -> list[str]:
        return [c["name"] for c in _load("classes")]

    def cls(self, name: str) -> dict | None:
        return _by_name("classes").get(name)

    def races(self) -> list[dict]:
        return _load("races")

    def races_names(self) -> list[str]:
        return [r["name"] for r in _load("races")]

    def feats(self) -> list[dict]:
        return _load("feats")

    def feats_names(self) -> list[str]:
        return [f["name"] for f in _load("feats")]

    def feat(self, name: str) -> dict | None:
        return _by_name("feats").get(name)

    def conditions(self) -> list[dict]:
        return _load("conditions")

    def conditions_names(self) -> list[str]:
        return [c["name"] for c in _load("conditions")]

    # equipment
    def weapons(self) -> list[dict]:
        return _load("weapons")

    def weapon(self, name: str) -> dict | None:
        return _by_name("weapons").get(name)

    def armors(self) -> list[dict]:
        return _load("armor")

    def armor(self, name: str) -> dict | None:
        return _by_name("armor").get(name.strip())

    def magic_items(self, limit: int = 32) -> list[dict]:
        return _load("magicitems")[:limit]

    def magic_item(self, name: str) -> dict | None:
        return _by_name("magicitems").get(name)

    def backgrounds(self) -> list[dict]:
        return _load("backgrounds")

    def planes(self) -> list[dict]:
        return _load("planes")

    def spell_lists(self) -> list[dict]:
        return _load("spelllist")

    # pack inventory
    def inventory(self) -> dict:
        man = manifest()
        return {
            "kind": {k: v["count"] for k, v in sorted(man["files"].items())},
            "total_items": man["total_items"],
            "fetched_at": man["fetched_at"],
            "api_base": man["api_base"],
        }


DATA = DndData()

__all__ = [
    "DATA",
    "EDITIONS",
    "EDITION_ORDER",
    "PACK_DIR",
    "PLAYABLE_FROM_PACK",
    "DndData",
    "editions_map",
    "manifest",
    "playable_data_available",
    "verify_pack",
]
