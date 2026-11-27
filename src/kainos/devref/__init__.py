"""kainos.devref — the pinned code-reference checker (06, S2.4).

The dev-codex workstream's platform side: reference checking against
devcodex packs. The agenda's runner (S1b) uses it as the **devref
identity contract** — a developer identity's output is post-checked
here before it counts. This module is the canonical home of the
checker; `kainos.agenda.runner` re-exports it.

Provenance rule (06): T1 = a pinned source symbol/span, re-derivable
(span hash over the verbatim lines at the pin); T2 = cited docs;
T3 = model memory — for packed repos, T3 is never authoritative. The
violation classes are the machine-readable form of that rule:

- ``stale_reference`` — the name moved (the pin's trap set says so)
- ``unresolved_reference`` — the call target is absent from the pinned
  symbol index (a T3 guess)
- ``version_mismatch`` — the output names a version the pin does not
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

__all__ = [
    "DevrefViolation",
    "PacksReader",
    "check_devref",
    "cite_symbol",
    "span_hash",
    "span_hash_verify",
]


class PacksReader:
    """Reads devcodex packs (plain JSON under ``data/packs/``). The
    platform reads the store directly rather than shelling out —
    deterministic, container-safe, testable."""

    def __init__(self, data_dir: str | Path | None = None) -> None:
        self.data_dir = Path(data_dir) if data_dir else Path.home() / "Projects/mod-kl/devcodex/data"

    def _packs(self) -> dict[str, dict[str, Any]]:
        d = self.data_dir / "packs"
        if not d.is_dir():
            return {}
        out: dict[str, dict[str, Any]] = {}
        for f in sorted(d.glob("*.json")):
            try:
                out[f.stem] = json.loads(f.read_text("utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
        return out

    def packs(self) -> list[str]:
        return sorted(self._packs())

    def get(self, pack_id: str) -> dict[str, Any] | None:
        return self._packs().get(pack_id)

    def symbols(self, pack_id: str) -> set[str]:
        p = self._packs().get(pack_id)
        return {s.get("name", "") for s in (p or {}).get("symbols", []) if s.get("name")}

    def deps(self, pack_id: str) -> list[dict[str, Any]]:
        p = self._packs().get(pack_id)
        return list((p or {}).get("deps", []))

    def traps(self, pack_id: str) -> list[dict[str, Any]]:
        p = self._packs().get(pack_id)
        return list((p or {}).get("traps", []))


@dataclass(frozen=True)
class DevrefViolation:
    vclass: str  # stale_reference | unresolved_reference | version_mismatch
    name: str
    detail: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"class": self.vclass, "name": self.name, "detail": self.detail}


_PY_KEYWORDS = frozenset(
    ["False", "None", "True", "and", "as", "assert", "async", "await", "break", "class", "continue", "def", "del", "elif", "else", "except", "finally", "for", "from", "global", "if", "import", "in", "is", "lambda", "nonlocal", "not", "or", "pass", "raise", "return", "try", "while", "with", "yield"]
)
_ALLOWLIST = frozenset(
    ["abs", "all", "any", "bool", "bytes", "bytearray", "dict", "enumerate", "filter", "float", "format", "get", "getattr", "hasattr", "id", "input", "int", "isinstance", "len", "list", "map", "max", "min", "next", "object", "open", "ord", "print", "range", "repr", "set", "setattr", "slice", "sorted", "str", "sum", "tuple", "type", "zip", "ValueError", "KeyError", "TypeError", "RuntimeError", "Exception", "StopIteration", "NotImplementedError", "bytes", "bytearray", "dataclass", "field", "frozenmodel", "frozen", "dataclass_replace", "asdict", "fields", "replace", "is_instance", "kw_only", "match", "case", "NamedTuple", "Field", "default_factory", "InitVar", "KW_ONLY", "MISSING", "__init__", "__post_init__"]
)
_CALL_RE = re.compile(r"(?<![\w.])(?<!def )(?<!class )([A-Za-z_][A-Za-z0-9_]*)\s*\(")


def check_devref(code: str, reader: PacksReader, pack_id: str) -> list[DevrefViolation]:
    """Post-check an identity's output against a pinned pack.
    Deterministic; sorted by (class, name)."""
    out: list[DevrefViolation] = []
    known = reader.symbols(pack_id)
    moved: set[str] = set()
    # 1. stale_reference: the pin's trap set says this name moved
    for t in reader.traps(pack_id):
        if t.get("kind") != "symbol_rename":
            continue
        old = t.get("old", "")
        if old and re.search(rf"(?<![\w.]){re.escape(old)}(?![\w])", code):
            moved.add(old)
            out.append(
                DevrefViolation(
                    "stale_reference",
                    old,
                    f"renamed to {t.get('new', '?')} at pin {t.get('to_sha', '')[:8]}",
                )
            )
    # 2. unresolved_reference: call targets absent from the pinned symbol
    #    index — a name the trap set explains as MOVED gets the more
    #    specific stale_reference, not a duplicate unresolved flag
    for name in sorted(set(_CALL_RE.findall(code))):
        if name in known or name in _PY_KEYWORDS or name in _ALLOWLIST or name in moved:
            continue
        out.append(DevrefViolation("unresolved_reference", name, "not in the pinned symbol index"))
    # 3. version_mismatch: the output pins a version the pack does not
    for dep in reader.deps(pack_id):
        name = dep.get("name", "")
        if not name:
            continue
        m = re.search(rf"{re.escape(name)}\s*(?:==|!=|~=|>=|<=|=|:)\s*[\"']?(\d[\w.+\-]*)", code)
        if m and dep.get("pinned") and m.group(1) != dep.get("version"):
            out.append(
                DevrefViolation(
                    "version_mismatch",
                    name,
                    f"output says {m.group(1)}, pack pins {dep.get('version')} ({dep.get('source', '')})",
                )
            )
    out.sort(key=lambda v: (v.vclass, v.name))
    return out


# ------------------------------------------------------------------ T1 cites


def cite_symbol(pack: dict[str, Any], name: str) -> dict[str, Any] | None:
    """The T1 citation for a pinned symbol: pack id + content hash +
    file + span + span_hash + signature + doc — everything re-checkable.
    ``None`` if the symbol is not in the pin (a T3 guess, by rule)."""
    for s in pack.get("symbols", []):
        if s.get("name") == name:
            return {
                "pack": pack.get("id", ""),
                "content_hash": (pack.get("pin") or {}).get("content_hash", ""),
                "file": s.get("path", ""),
                "start": s.get("start", 0),
                "end": s.get("end", 0),
                "span_hash": s.get("span_hash", ""),
                "signature": s.get("signature", ""),
                "doc": s.get("doc", ""),
            }
    return None


def span_hash(source: str, start: int, end: int) -> str:
    """sha256 of the verbatim lines ``start..end`` (1-indexed,
    inclusive) — the re-derivation of a pack's span hash.

    Matches devcodex's Rust definition exactly: every line is
    followed by a newline (the body ends with one)."""
    lines = source.splitlines()
    lo = max(0, start - 1)
    hi = min(len(lines), end)
    body = "".join(line + "\n" for line in lines[lo:hi])
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def span_hash_verify(source: str, cite: dict[str, Any]) -> bool:
    """True iff the source at the cite's span still hashes to the
    pack's span hash (T1 re-check: the pin either holds or it moved)."""
    if not cite.get("span_hash"):
        return False
    return span_hash(source, int(cite.get("start", 0)), int(cite.get("end", 0))) == cite["span_hash"]
