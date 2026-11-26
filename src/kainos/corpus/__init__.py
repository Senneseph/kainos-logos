"""kainos.corpus — the white-matter corpus exporter (04-W0, 05-S0.1).

Turns the platform's own pinned artifacts into re-checkable training
tuples: specs, organ docs, ADRs, experiment evidence, and (via the
devcodex CLI when present) the devref T1 symbol layer. Every tuple
carries a `ref` (file + locator) so it re-derives; `--verify` re-harvests
and reports drop-rate instead of silently trusting the stored corpus.

The corpus is deterministic: sorted by tuple id, canonical JSON per line.
Two runs at the same repo state produce byte-identical bytes.
"""

from __future__ import annotations

import ast
import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = [
    "Tuple",
    "harvest",
    "corpus_bytes",
    "export_corpus",
    "verify_corpus",
]

SCHEMA = "kainos/corpus/1"


@dataclass(frozen=True)
class Tuple:
    """One re-checkable training tuple.

    id: stable, sortable (kind-scoped: adr:0008, spec:kainos/ir/1:Entity,
        organ:lang, exp:e1.1, sym:WebAX:fetchRegistry@...)
    tier: T1 for all built-in harvesters — they read the pinned repo itself
    kind: adr | spec | organ | experiment | symbol
    description: the natural-language side of the tuple
    ref: how to re-derive (file + locator)
    text: the verbatim content (span-locked by ref + repo state)
    """

    id: str
    tier: str
    kind: str
    description: str
    ref: dict[str, Any] = field(default_factory=dict)
    text: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA,
            "id": self.id,
            "tier": self.tier,
            "kind": self.kind,
            "description": self.description,
            "ref": self.ref,
            "text": self.text,
        }


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def corpus_bytes(tuples: list[Tuple]) -> bytes:
    """Canonical corpus file: one canonical JSON tuple per line, sorted by id."""
    lines = [_canonical(t.to_dict()) for t in sorted(tuples, key=lambda t: t.id)]
    return ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")


# ---------------------------------------------------------------- harvesters

def _harvest_specs(repo: Path) -> list[Tuple]:
    out: list[Tuple] = []
    specs = repo / "specs"
    if not specs.is_dir():
        return out
    for f in sorted(specs.glob("*.schema.json")):
        try:
            schema = json.loads(f.read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            continue  # unreadable/unparseable: not re-derivable -> excluded
        sid = schema.get("$id", f.stem)
        title = schema.get("title", "")
        desc = schema.get("description", "")
        out.append(
            Tuple(
                id=f"spec:{sid}",
                tier="T1",
                kind="spec",
                description=f"spec {sid}: {title}" + (f" — {desc[:200]}" if desc else ""),
                ref={"file": f"specs/{f.name}", "locator": "$"},
                text=_canonical(schema),
            )
        )
        defs = schema.get("$defs", {})
        if isinstance(defs, dict):
            for name in sorted(defs):
                d = defs[name]
                if not isinstance(d, dict):
                    continue
                ddesc = d.get("description", "")
                if not ddesc:
                    continue
                out.append(
                    Tuple(
                        id=f"spec:{sid}:{name}",
                        tier="T1",
                        kind="spec",
                        description=f"spec {sid} definition {name}: {ddesc[:300]}",
                        ref={"file": f"specs/{f.name}", "locator": f"$defs/{name}"},
                        text=_canonical(d),
                    )
                )
    return out


def _module_docstring(path: Path) -> str:
    try:
        tree = ast.parse(path.read_text("utf-8"))
    except (OSError, SyntaxError):
        return ""
    return ast.get_docstring(tree) or ""


def _harvest_organ_docs(repo: Path) -> list[Tuple]:
    out: list[Tuple] = []
    root = repo / "src" / "kainos"
    if not root.is_dir():
        return out
    for d in sorted(root.iterdir()):
        init = d / "__init__.py"
        if not d.is_dir() or not init.exists():
            continue
        doc = _module_docstring(init)
        if not doc:
            continue
        rel = init.relative_to(repo).as_posix()
        out.append(
            Tuple(
                id=f"organ:{d.name}",
                tier="T1",
                kind="organ",
                description=f"kainos.{d.name}: {doc.splitlines()[0]}",
                ref={"file": rel, "locator": "module-docstring"},
                text=doc.strip(),
            )
        )
    return out


_ADR_RE = re.compile(r"^## (ADR-\d+) — (.+)$", re.M)


def _harvest_adrs(repo: Path) -> list[Tuple]:
    out: list[Tuple] = []
    f = repo / "plan" / "03-adr.md"
    if not f.exists():
        return out
    body = f.read_text("utf-8")
    matches = list(_ADR_RE.finditer(body))
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(body)
        adr_body = body[m.end():end].strip()
        num = m.group(1).split("-")[1]
        title = m.group(2).strip()
        out.append(
            Tuple(
                id=f"adr:{num}",
                tier="T1",
                kind="adr",
                description=f"{m.group(1)}: {title}",
                ref={"file": "plan/03-adr.md", "locator": f"## {m.group(1)}"},
                text=adr_body,
            )
        )
    return out


def _harvest_experiments(repo: Path) -> list[Tuple]:
    out: list[Tuple] = []
    results = repo / "results"
    if not results.is_dir():
        return out
    for f in sorted(results.rglob("e*.json")):
        try:
            ev = json.loads(f.read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        rel = f.relative_to(repo).as_posix()
        sub = f.parent.relative_to(results).as_posix()
        if sub == ".":
            sub = "root"
        stem = f.stem
        # e7.dnd.evidence.json -> (e7.dnd, evidence); e7.dnd.json -> (e7.dnd, summary)
        if stem.endswith(".evidence"):
            name, slot = stem[: -len(".evidence")], "evidence"
        else:
            name, slot = stem, "summary"
        out.append(
            Tuple(
                id=f"exp:{sub}/{name}:{slot}",
                tier="T1",
                kind="experiment",
                description=f"experiment {name} ({sub}): persisted {slot} (harness-verified)",
                ref={"file": rel, "locator": "$"},
                text=_canonical(ev),
            )
        )
        md = f.parent / f"{name}.md"
        if md.exists():
            out.append(
                Tuple(
                    id=f"exp:{sub}/{name}:narrative",
                    tier="T1",
                    kind="experiment",
                    description=f"experiment {name} ({sub}): narrative report",
                    ref={"file": md.relative_to(repo).as_posix(), "locator": "$"},
                    text=md.read_text("utf-8").strip(),
                )
            )
    return out


def _find_devcodex(explicit: str | None) -> Path | None:
    if explicit:
        p = Path(explicit)
        return p if p.exists() else None
    for cand in (
        Path.home() / "Projects/mod-kl/devcodex/target/release/devcodex",
        Path.home() / "Projects/mod-kl/devcodex/target/debug/devcodex",
    ):
        if cand.exists():
            return cand
    return None


def _harvest_symbols(repo: Path, devcodex: Path | None, data_dir: Path | None) -> list[Tuple]:
    """The devref T1 layer: pinned symbols from the devcodex packs."""
    if devcodex is None:
        return []
    data = data_dir or (devcodex.parent.parent.parent / "data")
    packs_dir = data / "packs"
    if not packs_dir.is_dir():
        return []
    out: list[Tuple] = []
    for pf in sorted(packs_dir.glob("*.json")):
        try:
            pack = json.loads(pf.read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        pid = pack.get("id", pf.stem)
        chash = (pack.get("pin") or {}).get("content_hash", "")[:12]
        for s in pack.get("symbols", []):
            name = s.get("name", "")
            path = s.get("path", "")
            if not name or not path:
                continue
            out.append(
                Tuple(
                    id=f"sym:{pid}:{name}@{path}:{s.get('start', 0)}",
                    tier="T1",
                    kind="symbol",
                    description=(
                        f"{name} ({s.get('kind', '?')}) in {path} — "
                        f"{s.get('signature', '')}"
                        + (f" [{s['doc'][:120]}]" if s.get("doc") else "")
                    ),
                    ref={
                        "pack": pid,
                        "content_hash": chash,
                        "file": path,
                        "start": s.get("start"),
                        "end": s.get("end"),
                        "span_hash": s.get("span_hash", "")[:16],
                    },
                    text=s.get("signature", ""),
                )
            )
    return out


def harvest(
    repo: Path,
    devcodex: str | None = None,
    devcodex_data: str | None = None,
) -> list[Tuple]:
    """Harvest all tuples for a repo state. Deterministic order inside;
    corpus_bytes sorts globally."""
    tuples: list[Tuple] = []
    tuples += _harvest_specs(repo)
    tuples += _harvest_organ_docs(repo)
    tuples += _harvest_adrs(repo)
    tuples += _harvest_experiments(repo)
    tuples += _harvest_symbols(
        repo,
        _find_devcodex(devcodex),
        Path(devcodex_data) if devcodex_data else None,
    )
    return tuples


def export_corpus(
    repo: Path,
    out: Path,
    devcodex: str | None = None,
    devcodex_data: str | None = None,
) -> dict[str, int]:
    tuples = harvest(repo, devcodex, devcodex_data)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(corpus_bytes(tuples))
    counts: dict[str, int] = {}
    for t in tuples:
        counts[t.kind] = counts.get(t.kind, 0) + 1
    return {"total": len(tuples), **counts}


def verify_corpus(
    repo: Path,
    stored: Path,
    devcodex: str | None = None,
    devcodex_data: str | None = None,
) -> dict[str, int]:
    """Re-derive and compare against the stored corpus. Returns
    {kept, dropped, total} — drops are reported, never hidden."""
    fresh = harvest(repo, devcodex, devcodex_data)
    fresh_by_id = {t.id: t for t in fresh}
    lines = stored.read_text("utf-8").splitlines()
    kept = 0
    dropped = 0
    for line in lines:
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            dropped += 1
            continue
        tid = obj.get("id", "")
        t = fresh_by_id.get(tid)
        if t is None or _canonical(t.to_dict()) != line:
            dropped += 1
        else:
            kept += 1
    return {"kept": kept, "dropped": dropped, "total": kept + dropped}
