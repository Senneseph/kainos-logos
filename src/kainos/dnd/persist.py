"""Campaign persistence — the table's worlds outlive the process.

Design (ADR-0025):

* The world is the module's: ``engine.Campaign.to_state()/from_state()``
  are the canonical (de)serialization; this file is only I/O.
* Everything lives under ``KAINOS_TABLE_HOME`` (default
  ``~/.kainos-table``) — one JSON file per campaign, world/
* Saves are DETERMINISTIC (sorted keys) so the same world always has the
  same bytes: the file is a citable artifact, and the RNG state round-
  trips exactly, so a reloaded world rolls identically to the one that
  saved it.
* A corrupt or malformed file is a LOUD boot failure, never a silent
  skip — a table that "lost" a world is worse than a table that refuses
  to start and says why (the legal-doom pin discipline, applied to game
  state).
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from . import engine as E

_HOME_ENV = "KAINOS_TABLE_HOME"


class PersistError(Exception):
    """A world file exists but is broken — boot must fail loud."""


def table_home() -> Path:
    env = os.environ.get(_HOME_ENV)
    return Path(env).expanduser() if env else Path.home() / ".kainos-table"


def worlds_dir(home: Path | None = None) -> Path:
    return (home or table_home()) / "worlds"


def save_path(cid: str, home: Path | None = None) -> Path:
    if not _safe_id(cid):
        raise PersistError(f"campaign id is not file-safe: {cid!r}")
    return worlds_dir(home) / f"{cid}.json"


def _safe_id(cid: str) -> bool:
    return bool(re.fullmatch(r"[\w.-]+", cid))


def save_campaign(camp: E.Campaign, home: Path | None = None) -> Path:
    """Write the world (deterministic bytes; atomic replace)."""
    p = save_path(camp.cid, home)
    p.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(camp.to_state(), indent=1, sort_keys=True) + "\n"
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(body, encoding="utf-8")
    os.replace(tmp, p)
    return p


def load_campaigns(home: Path | None = None) -> dict[str, E.Campaign]:
    """Every world file, verified on read (corrupt file -> PersistError)."""
    d = worlds_dir(home)
    if not d.exists():
        return {}
    out: dict[str, E.Campaign] = {}
    for f in sorted(d.glob("*.json")):
        try:
            state = json.loads(f.read_text(encoding="utf-8"))
            camp = E.Campaign.from_state(state)
        except Exception as e:  # noqa: BLE001 - loud boot failure by design
            raise PersistError(
                f"world file {f} is corrupt ({type(e).__name__}: {e}) — "
                f"restore it or remove it; the table will not boot half-blind")
        if camp.cid != f.stem:
            raise PersistError(f"world file {f} claims campaign {camp.cid!r}")
        out[camp.cid] = camp
    return out


def drop_campaign(cid: str, home: Path | None = None) -> bool:
    p = save_path(cid, home)
    if p.exists():
        p.unlink()
        return True
    return False
