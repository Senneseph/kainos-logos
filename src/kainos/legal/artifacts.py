"""Artifacts: where the codex is, and proof of where it is.

The adapter never hardcodes a path: the legal-doom checkout resolves
from ``LEGAL_DOOM_HOME`` (default ``~/Projects/mod-kl/legal-doom``), the store
from ``LEDDBOM_DB`` (default ``<home>/data/leddom.sqlite``). The pin
record (commit + store identity) is computed once per process and rides
every response a capability produces, so any card can be traced to the
exact codex that produced it.

Honest preconditions: a missing checkout or an unbuilt store is a
NAMED capability gap from the module surface — the adapter cannot
reason without the codex, and it will not pretend.
"""
from __future__ import annotations

import hashlib
import os
import re
import sys
from pathlib import Path


class LegalPrecondition(RuntimeError):
    """An artifact the module needs is absent (surfaced as a CapabilityGap)."""


def legal_home() -> Path:
    env = os.environ.get("LEGAL_DOOM_HOME")
    return Path(env).expanduser() if env else Path.home() / "Projects" / "mod-kl" / "legal-doom"


def leddom_commit(home: Path) -> str:
    """Short HEAD sha of the checkout (stdlib-only; 'unknown' if not a
    git clone — the pin still records the path)."""
    head = home / ".git" / "HEAD"
    try:
        ref = head.read_text().strip()
        m = re.fullmatch(r"ref: refs/heads/(.+)", ref)
        if m:
            sha = (home / ".git" / "refs" / "heads" / m.group(1)).read_text().strip()
            return sha[:12]
        detached = re.fullmatch(r"[0-9a-f]{40}", ref)
        if detached:
            return detached.group(0)[:12]
        return "unknown"
    except Exception:  # noqa: BLE001 - not fatal; the path is recorded
        return "unknown"


def store_path(home: Path) -> Path:
    env = os.environ.get("LEDDBOM_DB")
    return Path(env).expanduser() if env else home / "data" / "leddom.sqlite"


def resolve_pin() -> dict:
    """The pin record: WHERE this module's law came from."""
    home = legal_home()
    if not (home / "src" / "leddom").exists():
        raise LegalPrecondition(
            f"legal-doom checkout not found at {home} "
            f"(set LEGAL_DOOM_HOME)")
    store = store_path(home)
    if not store.exists():
        raise LegalPrecondition(
            f"codex store not built at {store} (run the leddom data "
            f"pipeline; ops/ documents it)")
    ident = hashlib.sha256(store.name.encode()).hexdigest()[:8]
    return {
        "kind": "leddom-codex",
        "home": str(home),
        "commit": leddom_commit(home),
        "store": str(store),
        "store_bytes": store.stat().st_size,
        "id": f"leddom@{leddom_commit(home)}-{ident}",
        "privacy": "local-only; the store and all documents never leave this machine",
    }


def _ensure_importable(home: Path) -> None:
    src = str(home / "src")
    if src not in sys.path:
        sys.path.insert(0, src)


def open_store(pin: dict | None = None):
    """The leddom Store handle (raises LegalPrecondition, surfaced by the
    module as a named gap)."""
    pin = pin or resolve_pin()
    _ensure_importable(Path(pin["home"]))
    try:
        from leddom.store import Store  # type: ignore[import-not-found]
    except ImportError as e:
        raise LegalPrecondition(f"leddom imports but its store failed: {e}")
    if not Path(pin["store"]).exists():
        raise LegalPrecondition(
            f"codex store not built at {pin['store']}")
    try:
        return Store.open(pin["store"])
    except Exception as e:  # noqa: BLE001 - named failure, not a crash
        raise LegalPrecondition(f"store will not open: {type(e).__name__}: {e}")


def leddom_section(store, section: str) -> dict:
    """One pinned section, verbatim, with its provenance (the citations
    capability body)."""
    sid = section if "/" in section else store.docs.resolve_citation(section) or section
    sec = store.docs.get_section(sid)
    if not sec:
        raise LegalPrecondition(
            f"section not found: {section!r} (give a citation like "
            f"'T.C.A. § 47-2-201' or a section id)")
    body = sec.get("body") or ""
    return {
        "section_id": sid,
        "citation": sec.get("citation"),
        "title": sec.get("title"),
        "version": sec.get("version"),
        "jurisdiction": sec.get("jurisdiction"),
        "stale": bool(sec.get("stale")),
        "body": body,
        "body_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
        "note": "verbatim section text from the pinned release",
    }
