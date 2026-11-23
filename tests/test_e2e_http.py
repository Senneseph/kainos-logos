"""E2E over real sockets: the product's contract is HTTP, so the gate
exercises HTTP — a real subprocess server, real urllib calls, a real
restart. The pure-route tests pin logic; this pins the wires.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable or "python3"


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Server:
    def __init__(self, home: Path, token: str = ""):
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        env = dict(os.environ, KAINOS_TABLE_HOME=str(home))
        if token:
            env["TABLE_TOKEN"] = token
        self.proc = subprocess.Popen(
            [PY, "-m", "kainos.dnd.serve", "--host", "127.0.0.1",
             "--port", str(self.port)],
            cwd=str(ROOT), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True)
        for _ in range(100):
            if self._ok():
                return
            if self.proc.poll() is not None:
                out = self.proc.stdout.read() if self.proc.stdout else ""
                raise RuntimeError(f"server died on boot:\n{out}")
            time.sleep(0.1)
        raise RuntimeError("server did not come up in 10s")

    def _ok(self) -> bool:
        try:
            with urllib.request.urlopen(self.base + "/health", timeout=1):
                return True
        except Exception:  # noqa: BLE001
            return False

    def stop(self) -> None:
        self.proc.terminate()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()

    # tiny JSON client
    def get(self, path: str, headers: dict | None = None):
        """GET; returns the JSON body even for named error statuses."""
        req = urllib.request.Request(self.base + path, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            return json.loads(e.read())

    def raw(self, path: str) -> tuple[int, bytes, str]:
        req = urllib.request.Request(self.base + path)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read(), r.headers.get_content_type()
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers.get_content_type()

    def post(self, path: str, body: dict, headers: dict | None = None):
        data = json.dumps(body).encode()
        req = urllib.request.Request(
            self.base + path, data=data,
            headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            return json.loads(e.read())


def test_auth_policy_is_one_pure_function() -> None:
    from kainos.dnd.serve import auth_ok

    # open table (no token configured)
    assert auth_ok("", None, False)
    assert auth_ok("", None, True)
    # token configured: wrong/missing = out, right = in
    assert not auth_ok("kainos", None, False)
    assert not auth_ok("kainos", "Bearer wrong", False)
    assert not auth_ok("kainos", "kainos", False)  # needs the Bearer form
    assert auth_ok("kainos", "Bearer kainos", False)
    # /health stays the ops probe even on a private table
    assert auth_ok("kainos", None, True)
    assert auth_ok("kainos", "Bearer anything", True)


def test_private_table_over_wire(tmp_path: Path) -> None:
    srv = Server(tmp_path / "home", token="s3cret")
    try:
        # health: open (the readiness probe)
        h = srv.get("/health")
        assert h["ok"]
        # everything else is 401 until the bearer arrives
        assert "error" in srv.get("/campaigns")
        got = srv.get("/campaigns", headers={"Authorization": "Bearer s3cret"})
        assert "campaigns" in got
        assert "error" in srv.get(
            "/campaigns", headers={"Authorization": "Bearer wrong"})
        opened = srv.post("/campaigns", {"name": "Priv", "edition": "dnd-5e"},
                          headers={"Authorization": "Bearer s3cret"})
        assert opened["cid"].startswith("dnd-")
    finally:
        srv.stop()


def test_e2e_full_session_and_restart(tmp_path: Path) -> None:
    home = tmp_path / "worlds-home"
    srv = Server(home)
    try:
        # ── the wires themselves ──────────────────────────────────────
        code, body, ctype = srv.raw("/")
        assert code == 200 and b"<html" in body.lower(), ctype
        code, body, ctype = srv.raw("/manifest.json")
        assert code == 200 and ctype.startswith("application/json")
        code, _, _ = srv.raw("/definitely-not-a-page")
        assert code == 404, "unknown routes must be a named 404"

        # ── a full session over HTTP ──────────────────────────────────
        h = srv.get("/health")
        assert h["ok"] and h["worlds"]["total"] == 0
        ed = srv.get("/editions")
        assert {"od-and-d", "dnd-5e"} <= set(ed["editions"])

        r = srv.post("/campaigns",
                     {"name": "E2E", "edition": "dnd-5e", "seed": 42})
        cid = r["cid"]
        assert cid.startswith("dnd-")
        srv.post(f"/campaigns/{cid}/pcs",
                 {"name": "Ozric", "class": "Fighter", "level": 3,
                  "race": "Human"})
        sp = srv.post(f"/campaigns/{cid}/npcs",
                      {"monster": "goblin", "count": 2})
        labels = [n["label"] for n in sp["npcs"]]
        assert labels
        srv.post(f"/campaigns/{cid}/encounter", {"npcs": labels,
                                                 "location": "a bridge"})
        atk = srv.post(f"/campaigns/{cid}/attack",
                       {"actor": "Ozric", "target": labels[0]})
        assert "d20" in atk and "hit" in atk

        scene = srv.post(f"/campaigns/{cid}/scene", {"mood": "tension"})
        assert scene.get("prose")
        mus = srv.post(f"/campaigns/{cid}/music",
                       {"mood": "eerie", "wav": True})
        import base64

        wav = base64.b64decode(mus["wav_b64"])
        assert wav[:4] == b"RIFF" and b"WAVE" in wav[:12]

        rules = srv.get("/rules?q=critical+hits")
        assert rules["hits"]
        cite = rules["hits"][0]["citation"]
        assert "SRD" in cite or "srd" in cite.lower()

        # named failures over the wire (not socket drops)
        bad = srv.post(f"/campaigns/{cid}/attack", {"actor": "ghost"})
        assert "error" in bad
        missing = srv.get("/campaigns/dnd-000000000000")
        assert "error" in missing

        # ── the restart (persistence is the product) ──────────────────
        srv.stop()
        srv2 = Server(home)
        try:
            h2 = srv2.get("/health")
            assert h2["worlds"]["total"] == 1 and h2["worlds"]["open"] == 1
            row = srv2.get("/campaigns")["campaigns"][0]
            assert row["name"] == "E2E" and row["state"] == "open"
            brief = srv2.get(f"/campaigns/{cid}")
            assert brief["campaign"] == cid
            assert [p["label"] for p in brief["party"]] == ["Ozric"]
            assert len(brief["encounter"]["initiative"]) >= 3
            # the table still rolls after a restart
            d = srv2.post(f"/campaigns/{cid}/dice", {"expr": "d20"})
            assert d["rolls"]

            # ── a player joins over the wire and sees their sight ──────
            row = srv2.get("/campaigns")["campaigns"][0]
            code = row["code"]
            hit = srv2.get(f"/campaigns?join={code.lower()}")["campaigns"]
            assert [x["cid"] for x in hit] == [cid]
            seat = srv2.get(f"/campaigns/{cid}/seat?name=Ozric")
            assert seat["seat"] == "Ozric"
            assert "class" in seat["you"]
            ghost_seat = srv2.get(f"/campaigns/{cid}/seat?name=Ghost")
            assert "error" in ghost_seat
            ghost_join = srv2.get("/campaigns?join=ZZZZZZ")["campaigns"]
            assert ghost_join == []
        finally:
            srv2.stop()
    finally:
        srv.stop()
