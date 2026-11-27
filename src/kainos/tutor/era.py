"""Seed-era provenance for the phase-6 official records.

The official phase-6 stores were BUILT in a particular era of the brainstem
mechanism and are era-pinned: the frozen identity checks in e6.15–e6.36 pin
the byte-identical store the official run produced. When a run seeds from a
store SELF-BUILT in the current environment (a bare `--all` re-deriving the
chain), the mechanism has since evolved, so the self-built stores diverge
from the official bytes (typically in provenance evidence strings) while
every structural invariant still holds. That is era drift, not a failure
(P3.01: absent or era-drifted official records are not failures) — so the
frozen identity checks are enforced STRICTLY only for official seeds.
"""

from __future__ import annotations

import os
from pathlib import Path


def output_root() -> Path:
    """Where a run writes its stores (KAINOS_RESULTS_DIR, default ./results)."""

    return Path(os.environ.get("KAINOS_RESULTS_DIR", "results")).resolve()


def seed_under_training_home(seed_path: Path) -> bool:
    """True when the seed resolved to the explicit OFFICIAL training home
    (``KAINOS_TRAINING_HOME``) — the only location whose bytes are
    authoritative against the frozen pin.

    A seed anywhere else (a committed store in the repo, the run's own
    output root, or a stale self-built ``results/phase-6`` left by a
    direct ``--all`` run from the repo root) is local material: if its
    identity has drifted from the frozen pin that is ERA DRIFT (the
    mechanism evolved since the record was pinned) — tolerated and
    recorded, never a hard failure (P3.01). Only a mismatch in the
    training home is a pin violation."""
    home = os.environ.get("KAINOS_TRAINING_HOME")
    if not home:
        return False
    try:
        seed_path.resolve().relative_to(Path(home).resolve())
        return True
    except ValueError:
        return False

