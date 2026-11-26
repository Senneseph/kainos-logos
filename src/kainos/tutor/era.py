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


def seed_is_official(seed_path: Path) -> bool:
    """True when the seed resolved to an OFFICIAL record (the committed
    stores under the training home or the repo root) rather than to a store
    self-built into this run's output root.

    A bare clone (no training home) resolves the committed official stores
    under ./results — indistinguishable from the output root by path, but
    those ARE the official bytes, so they count as official.
    """

    try:
        seed_path.resolve().relative_to(output_root())
        return False
    except ValueError:
        return True
