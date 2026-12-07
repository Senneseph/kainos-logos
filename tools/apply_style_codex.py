#!/usr/bin/env python3
"""Apply the versioned style codex (specs/style_codex/seed.json) to the
WORLD codex — the inherited layer every project's context includes.

Idempotent: existing assertion ids are skipped (no ledger spam); only
new facts are codified and ledger-evented. Re-run after teaching the
style a new fact (add it to seed.json, then run).

    tools/apply_style_codex.py [--db data/agenda.sqlite] [--seed specs/style_codex/seed.json]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kainos.agenda.context import codex_add, world_codex_path  # noqa: E402
from kainos.agenda.store import AgendaStore  # noqa: E402
from kainos.codex.sqlite import SqliteCodexStore  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default="data/agenda.sqlite")
    ap.add_argument("--seed", default="specs/style_codex/seed.json")
    args = ap.parse_args(argv)

    seed = json.loads(Path(args.seed).read_text(encoding="utf-8"))
    store = AgendaStore(args.db)

    path = world_codex_path(args.db)
    path.parent.mkdir(parents=True, exist_ok=True)
    with SqliteCodexStore(path) as cx:
        existing = {a.id for a in cx.query()}

    added = 0
    for a_dict in seed:
        if a_dict["id"] in existing:
            continue
        codex_add(store, args.db, "world", a_dict)
        added += 1
    print(f"style codex: {added} new, {len(seed) - added} already present")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
