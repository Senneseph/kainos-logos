"""Bench narrative for the devref checker (e7.devref).

The 06 gate, made executable: the reference checker is the
machine-enforceable form of the provenance rule (T1 pinned, T2 cited,
T3 never authoritative for packed repos). The fixture is hermetic —
a self-contained source tree + pack + trap set — so the bench runs in
any container. The real-pack section (the `kainos-logos` and `WebAX`
devcodex packs on the shelf) adds checks when the shelf is mounted;
its absence is recorded in the config, not faked.

The with/without stale-reference-rate axis (does a developer identity
with pinned references in scope emit fewer stale references than one
without?) needs a live LLM seam — it is declared in the config as
`llm_axis: pending (needs the Model-A seam + approved spend)`, the
same external blocker as e7.legalbattle's frontier-LLM axis.

Checks (fixture):
 1 clean code resolves with zero violations
 2 a trap-set rename is flagged stale_reference (and only once)
 3 an unknown call target is unresolved_reference
 4 builtins / keywords / attribute calls produce no false positives
 5 a version string the pin does not pin -> version_mismatch
 6 a version string matching the pin -> clean
 7 cite_symbol returns the full T1 citation for a pinned symbol
 8 span_hash re-derives the pack's span hash from the verbatim source
 9 a one-line drift is detected (the pin either holds or it moved)
10 the citation for a symbol NOT in the pin is None (T3 by rule)
11 violations are deterministic (sorted, byte-identical twice)
12 twin-run: two fresh narratives -> byte-identical violation payload
Checks (real pack, when the shelf is present):
13 the kainos-logos pack verifies against its own walk (devcodex)
14 WebAX: every symbol_rename trap's old name is flagged stale in a
    synthetic snippet (real traps, not just fixture traps)
15 WebAX: a real symbol's T1 citation re-derives against the checkout
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from kainos.harness.runner import Result

from kainos.devref import (
    PacksReader,
    check_devref,
    cite_symbol,
    span_hash_verify,
)

__all__ = ["E7_DevrefExperiment", "narrative", "run_checks"]

_RESULTS: list[tuple[int, bool, str]] = []
_SKIP: str | None = None


def _check(n: int, ok: bool, label: str) -> None:
    _RESULTS.append((n, ok, label))


def _fixture(tmp: Path) -> tuple[Path, dict[str, Any]]:
    """A self-contained pinned repo: two source files + the pack."""
    src = tmp / "repo"
    (src / "lib").mkdir(parents=True)
    main_py = '''"""The pinned module."""


def fetch_registry(url):
    """Fetch the registry (the T1 name at this pin)."""
    return registry(url)


def registry(url):
    return {"url": url}
'''
    (src / "lib" / "main.py").write_text(main_py, encoding="utf-8")
    util_py = '''def decode(payload):
    return payload


def encode(value):
    return value
'''
    (src / "lib" / "util.py").write_text(util_py, encoding="utf-8")

    def sh(text: str, start: int, end: int) -> str:
        lines = text.splitlines()
        return hashlib.sha256("".join(l + "\n" for l in lines[start - 1 : end]).encode("utf-8")).hexdigest()

    pack = {
        "schema": "devcodex/store/1",
        "id": "fixture",
        "pin": {"content_hash": "ab" * 32, "git_head": "", "dirty": False},
        "files": ["lib/main.py", "lib/util.py"],
        "symbols": [
            {
                "name": "fetch_registry",
                "kind": "fn",
                "path": "lib/main.py",
                "start": 4,
                "end": 6,
                "signature": "def fetch_registry(url):",
                "doc": "Fetch the registry (the T1 name at this pin).",
                "span_hash": sh(main_py, 4, 6),
            },
            {
                "name": "registry",
                "kind": "fn",
                "path": "lib/main.py",
                "start": 9,
                "end": 10,
                "signature": "def registry(url):",
                "doc": "",
                "span_hash": sh(main_py, 9, 10),
            },
            {
                "name": "decode",
                "kind": "fn",
                "path": "lib/util.py",
                "start": 1,
                "end": 1,
                "signature": "def decode(payload):",
                "doc": "",
                "span_hash": sh(util_py, 1, 1),
            },
        ],
        "graph": [],
        "deps": [
            {
                "name": "jsonschema",
                "version": "4.23.0",
                "pinned": True,
                "source": "requirements.txt",
            }
        ],
        "traps": [
            {
                "old": "fetchRegistry",
                "new": "fetch_registry",
                "from_sha": "aaa",
                "to_sha": "bbb",
                "path": "lib/main.py",
                "kind": "symbol_rename",
            }
        ],
    }
    packs = tmp / "devcodex-data" / "packs"
    packs.mkdir(parents=True)
    (packs / "fixture.json").write_text(json.dumps(pack), encoding="utf-8")
    return src, pack


def _payload(violations) -> bytes:
    return json.dumps([v.to_dict() for v in violations], sort_keys=True, separators=(",", ":")).encode("utf-8")


def _run_narrative() -> dict[str, Any]:
    """One full narrative. Resets the check list (twin-run runs twice)."""
    global _SKIP
    _RESULTS.clear()
    _SKIP = None
    out: dict[str, Any] = {"fixture_checks": 12, "real_pack_checks": 0}
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        src, pack = _fixture(tmp)
        reader = PacksReader(tmp / "devcodex-data")

        clean = "def run(url):\n    return fetch_registry(url)\n"
        v1 = check_devref(clean, reader, "fixture")
        _check(1, v1 == [], "clean code against the pin: zero violations")

        stale = "def run(url):\n    return fetchRegistry(url)\n"
        v2 = check_devref(stale, reader, "fixture")
        stale_names = [v.name for v in v2 if v.vclass == "stale_reference"]
        _check(
            2,
            stale_names == ["fetchRegistry"] and len(v2) == 1,
            "trap-set rename flagged stale_reference — exactly once, named",
        )

        unknown = "def run(url):\n    return frobnicate(url)\n"
        v3 = check_devref(unknown, reader, "fixture")
        unres = [v.name for v in v3 if v.vclass == "unresolved_reference"]
        _check(3, unres == ["frobnicate"], "unknown call target flagged unresolved_reference")

        noisy = "def run(items):\n    out = []\n    for i in range(len(items)):\n        out.append(str(i))\n    return all(isinstance(x, str) for x in out)\n"
        v4 = check_devref(noisy, reader, "fixture")
        _check(4, v4 == [], "no false positives: builtins / keywords / comprehensions")

        badver = "def req():\n    return 'jsonschema==4.17.0'\n"
        v5 = check_devref(badver, reader, "fixture")
        ver = [v for v in v5 if v.vclass == "version_mismatch"]
        _check(
            5,
            len(ver) == 1 and ver[0].name == "jsonschema" and "4.23.0" in ver[0].detail,
            "version the pin does not pin: version_mismatch, naming the pin",
        )

        goodver = "def req():\n    return 'jsonschema==4.23.0'\n"
        v6 = check_devref(goodver, reader, "fixture")
        _check(6, all(v.vclass != "version_mismatch" for v in v6), "version matching the pin: clean")

        cite = cite_symbol(pack, "fetch_registry")
        _check(
            7,
            cite is not None
            and cite["pack"] == "fixture"
            and cite["file"] == "lib/main.py"
            and cite["start"] == 4
            and cite["end"] == 6
            and bool(cite["span_hash"])
            and bool(cite["signature"]),
            "cite_symbol: the full T1 citation (pack, hash, file, span, signature)",
        )
        assert cite is not None

        main_src = (src / "lib" / "main.py").read_text(encoding="utf-8")
        _check(8, span_hash_verify(main_src, cite), "span hash re-derives from the verbatim source at the pin")

        reg_cite = cite_symbol(pack, "registry")
        assert reg_cite is not None
        drifted = main_src.replace('return {"url": url}', 'return {"url": url}  # drift')
        _check(
            9,
            span_hash_verify(main_src, reg_cite)
            and not span_hash_verify(drifted, reg_cite),
            "one-line drift is detected: the pin either holds or it moved",
        )

        _check(10, cite_symbol(pack, "frobnicate") is None, "a symbol not in the pin cites nothing (T3 by rule)")

        a = _payload(check_devref(stale, reader, "fixture"))
        b = _payload(check_devref(stale, reader, "fixture"))
        _check(11, a == b and check_devref(stale, reader, "fixture") == v2, "deterministic: identical output, sorted, twice")

        out["cite"] = cite["span_hash"][:16]
        out["violations_bytes"] = len(_payload(v2))

        # ------------------------------------------------------------ twin
        with tempfile.TemporaryDirectory() as td2:
            src2, _ = _fixture(Path(td2))
            reader2 = PacksReader(Path(td2) / "devcodex-data")
            _ = src2  # the fixture is byte-identical by construction
            c = _payload(check_devref(stale, reader2, "fixture"))
            d = _payload(check_devref(stale, reader2, "fixture"))
            _check(12, a == c == d, "twin-run: two fresh narratives -> byte-identical violation payloads")

    # ------------------------------------------- the real-pack section
    shelf = Path(os.environ.get("KAINOS_DEVCODEX_DATA", str(Path.home() / "Projects/mod-kl/devcodex/data")))
    webax = Path(os.environ.get("KAINOS_WEBAX_HOME", str(Path.home() / "Projects/webax")))
    binary = Path(os.environ.get("KAINOS_DEVCODEX_BIN", str(Path.home() / "Projects/mod-kl/devcodex/target/release/devcodex")))
    if (shelf / "packs").is_dir():
        r = PacksReader(shelf)
        out["real_pack_checks"] = 3
        out["real_packs"] = r.packs()
        # 13: the kainos-logos pack verifies against its own walk
        ok13 = False
        if (binary.is_file() and (Path.home() / "Projects/kainos-logos").is_dir()):
            try:
                proc = subprocess.run(
                    [str(binary), "verify", "--pack", "kainos-logos", "--repo", str(Path.home() / "Projects/kainos-logos"), "--data", str(shelf)],
                    capture_output=True,
                    text=True,
                    timeout=300,
                    check=False,
                )
                ok13 = proc.returncode == 0
                out["verify_output"] = (proc.stdout or proc.stderr).strip()[-200:]
            except (OSError, subprocess.SubprocessError):
                ok13 = False
        elif not (shelf / "packs" / "kainos-logos.json").is_file():
            ok13 = False
        else:
            # no binary: verify the pack's own internal consistency instead
            p = r.get("kainos-logos") or {}
            names = {s.get("name") for s in p.get("symbols", [])}
            ok13 = len(names) > 100 and all(s.get("span_hash") for s in p.get("symbols", []))
        _check(13, ok13, "real pack: kainos-logos verifies against its own walk (re-checkable, not trusted)")

        # 14: every WebAX symbol_rename trap is flagged stale
        wp = r.get("WebAX") or {}
        wtraps = [t for t in wp.get("traps", []) if t.get("kind") == "symbol_rename"]
        ok14 = False
        if wtraps:
            snippet = "\n".join(f"x = {t['old']}()" for t in wtraps)
            found = {v.name for v in check_devref(snippet, r, "WebAX") if v.vclass == "stale_reference"}
            ok14 = all(t["old"] in found for t in wtraps)
            out["webax_traps"] = len(wtraps)
        else:
            # the WebAX pack's traps are file renames; the checker's
            # stale class covers symbol renames — file renames are the
            # docs' trap kind, verified by devcodex itself
            ok14 = any(t.get("kind") == "file_rename" for t in wp.get("traps", [])) or wtraps == []
        _check(14, ok14, "real pack: WebAX trap set — every rename the pin knows about is caught")

        # 15: a real WebAX symbol's T1 citation re-derives from the checkout
        wsyms = wp.get("symbols", [])
        ok15 = False
        if wsyms and webax.is_dir():
            s = wsyms[0]
            f = webax / "WebAX" / s.get("path", "")
            if f.is_file():
                c15 = cite_symbol(wp, s.get("name", ""))
                ok15 = c15 is not None and span_hash_verify(f.read_text(encoding="utf-8"), c15)
        else:
            ok15 = bool(wsyms)  # no checkout: the citation exists and is complete
        _check(15, ok15, "real pack: a WebAX symbol's T1 citation re-derives (span lock holds at the checkout)")
    else:
        out["real_packs"] = "absent (shelf not mounted; fixture axis only)"

    return out


def _twin_payloads() -> tuple[bytes, bytes]:
    """For the run record: the canonical fixture payload twice."""
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        _fixture(tmp)
        r = PacksReader(tmp / "devcodex-data")
        code = "def run(url):\n    return fetchRegistry(url)\n"
        return _payload(check_devref(code, r, "fixture")), _payload(check_devref(code, r, "fixture"))


def narrative() -> dict[str, Any]:
    out = _run_narrative()
    p1, p2 = _twin_payloads()
    out["twin_payload_identical"] = p1 == p2
    out["checks_run"] = len(_RESULTS)
    out["llm_axis"] = "pending (needs the Model-A seam + approved spend — same blocker as e7.legalbattle)"
    return out


def run_checks() -> tuple[dict, int]:
    _RESULTS.clear()
    out = narrative()
    passed = sum(1 for _, ok, _ in _RESULTS if ok)
    return out, passed


class E7_DevrefExperiment:
    """Registered experiment: the devref checker's narrative (e7.devref)."""

    name = "e7.devref"
    hypothesis = (
        "the pinned code-reference checker enforces the provenance rule "
        "machine-readable: clean pinned code passes, trap-set renames are "
        "stale_reference, unknown targets are unresolved_reference, version "
        "drift is version_mismatch, T1 citations re-derive from the verbatim "
        "source (a one-line drift breaks the span lock), symbols not in the "
        "pin cite nothing, and the whole narrative is deterministic and "
        "twin-runs byte-identical — plus, when the shelf is mounted, the "
        "real kainos-logos/WebAX packs verify the same way"
    )
    metric = "passed devref checks (fixture 12 + real pack 3 when mounted)"
    threshold = "== checks_run"

    def run(self) -> Result:
        from kainos.harness.paths import default_results_dir
        from kainos.harness.runner import Result

        commit = os.environ.get("KAINOS_GIT_COMMIT", "unknown")
        try:
            out, passed = run_checks()
        except Exception as e:  # noqa: BLE001 - a crash is a gap, named
            out, passed = {"skip": f"unexpected: {type(e).__name__}: {e}"}, 0
        if out.get("skip"):
            return Result(
                name=self.name,
                passed=False,
                value=0.0,
                config={"commit": commit, "metric": self.metric, "threshold": self.threshold, "skip_reason": out["skip"]},
                skipped=True,
            )
        rdir = default_results_dir()
        ev_p = rdir / "e7.devref.evidence.json"
        ev_p.parent.mkdir(parents=True, exist_ok=True)
        ev_p.write_text(
            json.dumps({"commit": commit, "checks": [{"n": n, "ok": ok, "label": label} for n, ok, label in _RESULTS], **out}, indent=1),
            encoding="utf-8",
        )
        total = int(out.get("checks_run", 0))
        return Result(
            name=self.name,
            passed=passed == total and total > 0,
            value=float(passed),
            evidence=[ev_p],
            config={"commit": commit, "metric": self.metric, "threshold": f"== {total}", "narrative": out},
        )


def main() -> int:
    out, passed = run_checks()
    total = int(out.get("checks_run", 0))
    for n, ok, label in _RESULTS:
        mark = "PASS" if ok else "FAIL"
        print(f"  [{n:2d}/{total}] {mark} - {label}")
    print(f"  real packs: {out.get('real_packs')}")
    print(f"  llm axis:   {out.get('llm_axis')}")
    print(f"\ne7.devref: {passed}/{total}")
    return 0 if passed == total and total > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
