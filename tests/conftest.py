"""Session-wide test isolation — results hygiene (the "vanished reports" fix).

The experiment benches write their evidence to a DEFAULT output root
(``kainos.harness.paths.default_results_dir``). Before 2026-08-21 that
default was the literal ``results/`` resolved against the CWD, so EVERY
pytest run silently rewrote the repo's tracked official artifacts (full
phase reports + flat records) with test-time data — ``commit: unknown``,
fast-sample env knobs — and the rendered ``SUMMARY.md`` went stale or was
regenerated from the clobbered data. Official runs have to happen AFTER
the gate, or after manual ``git checkout`` restores, each time.

That was the root cause of the recurring "the reports disappeared" —
they were overwritten in place, not deleted. Fix: the test session
redirects the default root to a session tmpdir *before* collection, so
test runs never touch ``results/``. Official CLI runs leave
``KAINOS_RESULTS_DIR`` unset and are byte-for-byte as before.

Set at conftest import time so it applies to ALL test modules, including
experiment classes instantiated at import/collection time.
"""

import os
import tempfile
from pathlib import Path

os.environ["KAINOS_RESULTS_DIR"] = tempfile.mkdtemp(prefix="kainos-test-results-")


def official(rel: str) -> Path:
    """Resolve an official training artifact (phase-6 run stores, band specs).

    The official record moved to the mathematics workstream repo with the
    training bands (2026-12-02). Resolution order: the
    ``KAINOS_TRAINING_HOME`` root first (an explicit official training home
    wins over any local disk — a stale self-built ``results/phase-6``
    must not shadow the official record), then this repo (a bare clone
    ships the committed stores under ``results/``), then the run's own
    output root (``KAINOS_RESULTS_DIR`` — a full ``--all`` chain
    self-builds there). Returns the first existing path, or the
    repo-relative one if none exists (callers guard with ``.exists()``).
    """
    p = Path(rel)
    home = os.environ.get("KAINOS_TRAINING_HOME")
    if home and (Path(home) / rel).exists():
        return Path(home) / rel
    if p.exists():
        return p
    root = os.environ.get("KAINOS_RESULTS_DIR")
    if root:
        if p.parts and p.parts[0] == "results":
            alt = Path(root) / p.relative_to(p.parts[0])
        else:
            alt = Path(root) / rel
        if alt.exists():
            return alt
    return p
