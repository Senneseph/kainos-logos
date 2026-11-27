"""The era-drift classifier (2026-11-27 regression fix).

The phase-6 benches (e6.15-e6.27, e6.28, e6.35, e6.36) tolerate ERA
DRIFT on a self-built seed (the mechanism evolved since the official
record was pinned — recorded, not failed, P3.01), but a seed from the
explicit official training home must match the frozen pin (a
genuinely violated pin fails). The 2026-11-27 full-suite failure:
a stale self-built ``results/phase-6`` (left by a direct ``--all``
run from the repo root) was misclassified as official by a path
heuristic once the pytest conftest redirected the output root —
tolerated drift became a hard failure. The classifier under test:
only the training home is authoritative.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kainos.tutor.era import seed_under_training_home


def test_training_home_seed_is_the_only_official_class(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "training-home"
    (home / "results" / "phase-6").mkdir(parents=True)
    seed = home / "results" / "phase-6" / "e6.14-run1" / "codeX-S04.json"
    seed.parent.mkdir(parents=True)
    seed.write_text("{}")
    monkeypatch.setenv("KAINOS_TRAINING_HOME", str(home))
    monkeypatch.setenv("KAINOS_RESULTS_DIR", str(tmp_path / "out"))
    assert seed_under_training_home(seed) is True


def test_stale_repo_root_seed_is_never_official(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """THE 2026-11-27 BUG: a stale self-built store in the repo root,
    with the output root redirected elsewhere (the pytest conftest),
    must be LOCAL material (era drift, tolerated) — not official."""
    repo_seed = tmp_path / "repo" / "results" / "phase-6" / "codeX-S04.json"
    repo_seed.parent.mkdir(parents=True)
    repo_seed.write_text("{}")
    monkeypatch.delenv("KAINOS_TRAINING_HOME", raising=False)
    monkeypatch.setenv("KAINOS_RESULTS_DIR", str(tmp_path / "out"))
    assert seed_under_training_home(repo_seed) is False


def test_run_output_root_seed_is_local(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "out"
    seed = out / "phase-6" / "codeX-S04.json"
    seed.parent.mkdir(parents=True)
    seed.write_text("{}")
    monkeypatch.delenv("KAINOS_TRAINING_HOME", raising=False)
    monkeypatch.setenv("KAINOS_RESULTS_DIR", str(out))
    assert seed_under_training_home(seed) is False


def test_no_training_home_means_nothing_is_official(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = tmp_path / "anywhere" / "codeX-S04.json"
    seed.parent.mkdir(parents=True)
    seed.write_text("{}")
    monkeypatch.delenv("KAINOS_TRAINING_HOME", raising=False)
    monkeypatch.delenv("KAINOS_RESULTS_DIR", raising=False)
    assert seed_under_training_home(seed) is False


def test_training_home_set_but_seed_elsewhere(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "training-home"
    home.mkdir()
    elsewhere = tmp_path / "elsewhere" / "codeX-S04.json"
    elsewhere.parent.mkdir(parents=True)
    elsewhere.write_text("{}")
    monkeypatch.setenv("KAINOS_TRAINING_HOME", str(home))
    assert seed_under_training_home(elsewhere) is False
