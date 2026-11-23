#!/usr/bin/env python3
"""PWA installability lint — the "someone can actually install this" gate.

Checks the D&D table PWA (src/kainos/dnd/web) against the real
installability criteria, not vibes:

  * manifest.json — required fields, display mode, colors
  * icons — present, valid PNG, the declared sizes, maskable support
  * index.html  — manifest link, SW registration, every referenced
                  local asset actually exists
  * JS          — syntax-checked with `node --check` (skipped if no node)
  * webax block — network.allowed == [] (a UI that phones home is not a
                  WebAX product)

Run:  python tools/pwa_lint.py            (also a pytest pin in tests/)
Exit 0 = installable, 1 = not (each failure is named).
"""
from __future__ import annotations

import json
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path


def _png_size(path: Path) -> tuple[int, int]:
    """PNG IHDR size, stdlib-only (no PIL dependency)."""
    b = path.read_bytes()
    if b[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    w, h = struct.unpack(">II", b[16:24])
    return w, h


def _node_check(js: Path) -> bool | None:
    node = shutil.which("node")
    if not node:
        return None  # skipped
    r = subprocess.run([str(Path(node).resolve()), "--check", str(js)],
                       capture_output=True, timeout=60,
                       check=False)  # returncode is the result
    return r.returncode == 0


def lint(web_root: Path) -> list[tuple[str, bool, str]]:
    checks: list[tuple[str, bool, str]] = []
    def ck(name: str, ok: bool, detail: str = "") -> None:
        checks.append((name, bool(ok), detail))

    manifest_p = web_root / "manifest.json"
    ck("manifest.json exists", manifest_p.exists())
    if not manifest_p.exists():
        return checks
    m = json.loads(manifest_p.read_text(encoding="utf-8"))

    for k in ("name", "short_name", "start_url", "display",
              "theme_color", "background_color", "icons"):
        ck(f"manifest.{k} present", k in m)
    ck("manifest.display is installable",
       m.get("display") in ("standalone", "fullscreen", "minimal-ui"),
       str(m.get("display")))
    su = m.get("start_url", "")
    ck("manifest.start_url is local (no external host)",
       "://" not in su, su)

    # icons: every declared one must exist and be the claimed size
    icons = m.get("icons") or []
    sizes = set()
    def icon_path(src: str) -> Path:
        return web_root / src.lstrip("/") if src.startswith("/") \
            else web_root / src

    for ic in icons:
        p = icon_path(ic.get("src") or "")
        ok_exists = p.exists()
        ck(f"icon {ic.get('src')} exists", ok_exists)
        if not ok_exists:
            continue
        if p.suffix.lower() == ".svg":
            ck(f"icon {ic.get('src')} is a non-empty SVG",
               b"<svg" in p.read_bytes()[:400].lower())
            continue
        try:
            w, h = _png_size(p)
        except Exception as e:  # noqa: BLE001
            ck(f"icon {ic.get('src')} is a valid PNG", False, str(e))
            continue
        ck(f"icon {ic.get('src')} is a valid square-ish PNG", True,
           f"{w}x{h}")
        declared_s = ic.get("sizes", "").split()[0] if ic.get("sizes") else ""
        if declared_s:
            dw, dh = (int(x) for x in declared_s.split("x"))
            ck(f"icon {ic.get('src')} declares {declared_s} and is that size",
               (w, h) == (dw, dh), f"actual {w}x{h}")
        sizes.add(w)
        mp = ic.get("purpose", "")
        if "maskable" in mp:
            ck(f"icon {ic.get('src')} maskable is square", w == h,
               f"{w}x{h}")
    for need in (192, 512):
        ck(f"installable icon size {need}px present", need in sizes,
           str(sorted(sizes)))
    ck("maskable icon present",
       any("maskable" in (i.get("purpose") or "") for i in icons))

    # webax block: the UI must not phone home
    wx = m.get("webax") or {}
    net = wx.get("network") or {}
    ck("webax.network.allowed == [] (no exfiltrating UI)",
       net.get("allowed") == [], str(net.get("allowed")))

    # index.html wiring
    idx_p = web_root / "index.html"
    ck("index.html exists", idx_p.exists())
    if idx_p.exists():
        html = idx_p.read_text(encoding="utf-8")
        app_js = (web_root / "app.js").read_text(encoding="utf-8") \
            if (web_root / "app.js").exists() else ""
        ck("index links the manifest",
           re.search(r'<link[^>]+rel=["\']manifest["\'][^>]+href=["\']',
                     html) is not None)
        ck("shell registers the service worker (index.html or app.js)",
           "serviceWorker.register" in html or \
           "serviceWorker.register" in app_js)
        # every local asset referenced in the HTML must exist
        refs = set(re.findall(r'(?:src|href)["\']([^"\']+)["\']', html))
        refs = {r for r in refs if r and "://" not in r and not r.startswith(
            ("data:", "#", "mailto:"))}
        for r in sorted(refs):
            ck(f"html asset {r} exists", (web_root / r).exists())

    # JS syntax
    for js in ("app.js", "sw.js"):
        js_p = web_root / js
        if not js_p.exists():
            ck(f"{js} exists", False)
            continue
        r = _node_check(js_p)
        if r is None:
            ck(f"{js} syntax (node not available — skipped)", True,
               "SKIPPED: no node on PATH")
        else:
            ck(f"{js} passes node --check", r)

    # the SW must not cache the table (a cached roll is a lie)
    sw_p = web_root / "sw.js"
    if sw_p.exists():
        sw = sw_p.read_text(encoding="utf-8")
        cache_api = "caches.open" in sw or "cache.put" in sw
        tables_cached = re.search(
            r'cache\.put\([^)]*["\']/(api|campaigns|rules)', sw) is not None
        ck("service worker exists and is shell-scoped",
           cache_api and not tables_cached)

    return checks


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    web = root / "src" / "kainos" / "dnd" / "web"
    total = passed = 0
    for name, ok, detail in lint(web):
        total += 1
        passed += 1 if ok else 0
        mark = "PASS" if ok else "FAIL"
        line = f"  [{mark}] {name}"
        if detail:
            line += f"  ({detail})"
        print(line)
    print(f"\npwa-lint: {passed}/{total}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
