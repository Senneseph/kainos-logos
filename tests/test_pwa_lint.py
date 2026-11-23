"""The PWA must pass its installability lint (tools/pwa_lint.py)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import pwa_lint


def test_pwa_passes_installability_lint() -> None:
    web = ROOT / "src" / "kainos" / "dnd" / "web"
    results = pwa_lint.lint(web)
    failed = [(n, d) for n, ok, d in results if not ok]
    for n, d in failed:
        print(f"FAIL: {n} {d}")
    assert not failed, f"{len(failed)}/{len(results)} lint checks failed"
    # the critical ones, by name (guard against the linter rotting)
    names = {n for n, _, _ in results}
    for needle in (
        "manifest.display is installable",
        "installable icon size 192px present",
        "installable icon size 512px present",
        "maskable icon present",
        "shell registers the service worker",
        "webax.network.allowed == [] (no exfiltrating UI)",
        "service worker exists and is shell-scoped",
    ):
        hits = [n for n in names if n == needle or needle in n]
        assert hits, f"lint no longer checks: {needle}"
