"""The D&D table's HTTP API (API-first by owner decision; the UI is later).

Run:  PYTHONPATH=src python -m kainos.dnd.serve --port 8788

The host holds ONE DndModule on its private board and does EXACTLY what the
platform contract says a host does: trigger declared capabilities
(``module.provide``). It carries no game logic. The LLM boundary (llm.py)
is invoked only for PROSE (scene, music direction, DM voice) — it reads
public cards and writes no state. Everything numeric is the module.

Routing is pure (``Host.route_get`` / ``Host.route_post``) and unit-tested;
the HTTP handlers are a thin shell around them, so a 404-shaped route bug
cannot hide behind a socket.

Endpoints: see docs/dnd-api.md (all JSON in / JSON out).
"""
from __future__ import annotations

import argparse
import hmac
import json
import os
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse, urlsplit

from kainos.module.base import CapabilityGap

_WEB = Path(__file__).resolve().parents[2] / "kainos" / "dnd" / "web"
_MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".wav": "audio/wav",
    ".md": "text/markdown; charset=utf-8",
}


def _static_file(rel: str) -> tuple[bytes, str] | None:
    """One file from web/ (no traversal): (bytes, content-type) or None."""
    if rel and not re.fullmatch(r"[A-Za-z0-9._/-]+", rel) or ".." in rel:
        return None
    if not rel:
        return None
    path = (_WEB / rel).resolve()
    if not path.is_relative_to(_WEB.resolve()) or not path.is_file():
        return None
    return path.read_bytes(), _MIME.get(path.suffix, "application/octet-stream")

from . import llm as LLM
from .data import DATA
from .editions import (
    EDITION_ORDER,
    editions_map,
    playable_data_available,
    rulebook_available,
)
from .module import DndModule


class ApiError(Exception):
    """A named, typed API failure (maps to a JSON error response)."""

    def __init__(self, code: int, msg: str) -> None:
        super().__init__(msg)
        self.code = code
        self.msg = msg


class Host:
    """One table: one module on one private board. Host triggers only.

    ``route_get`` / ``route_post`` are the API — pure path+body -> dict.
    """

    def __init__(self, persist: bool = True) -> None:
        self.module = DndModule()
        from kainos.module.space import Space

        self.space = Space()
        self.space.install(self.module)
        self.board = self.space._seats["dnd"].board  # host's own table board
        self._lock = threading.Lock()  # sequential op order = determinism
        self.persist = persist
        if persist:
            from . import persist as P

            try:
                self.module.import_worlds(P.load_campaigns())
            except P.PersistError as e:
                # corrupt world file = LOUD boot failure, never a silent drop
                raise ApiError(500, f"table home: {e}")

    def save_worlds(self) -> None:
        """Save every world (deterministic bytes; cheap; after each op)."""
        if not self.persist:
            return
        from . import persist as P

        for camp in self.module.worlds().values():
            P.save_campaign(camp)

    @staticmethod
    def _cid_of(path: str, verb: str, need: int) -> str:
        parts = path.strip("/").split("/")
        if parts[0] != "campaigns" or len(parts) < need:
            raise ApiError(404, f"no {verb} {path}")
        return parts[1]

    def route_rules(self, query: str) -> dict:
        """GET /rules?q=...|section=... — verbatim, span-cited rulebook."""
        from urllib.parse import parse_qs

        params = parse_qs(query)
        spec: dict = {}
        if "section" in params:
            spec["section"] = params["section"][0]
        elif "q" in params:
            spec["query"] = params["q"][0]
            if "limit" in params:
                spec["limit"] = int(params["limit"][0])
        else:
            raise ApiError(400, "rule_lookup: needs ?q=... or ?section=...")
        if "edition" in params:
            spec["edition"] = params["edition"][0]
        data = self._trigger("rule_lookup", spec)
        return data

    def _trigger(self, capability: str, payload: dict) -> dict:
        with self._lock:
            try:
                produced = self.module.provide(
                    capability, dict(payload), self.board)
            except CapabilityGap as e:
                raise ApiError(400, str(e) or "capability gap")
            except Exception as e:  # noqa: BLE001 - host boundary: loud 400
                raise ApiError(400, f"{type(e).__name__}: {e}")
            self.save_worlds()
            return produced[-1].context.data

    # ─ the API (pure; unit-tested in tests/test_module_dnd.py) ────────────

    def route_get(self, raw_path: str) -> dict:
        split = urlsplit(raw_path)
        path = split.path.rstrip("/")
        q = parse_qs(split.query)
        if path == "/rules":
            return self.route_rules(split.query)
        if path == "/health":
            from . import persist as P

            worlds = self.module.worlds()
            open_ = sum(1 for c in worlds.values() if not c.closed)
            return {"ok": True, "module": "dnd", "data": DATA.inventory(),
                    "llm": LLM.probe(),
                    "worlds": {"total": len(worlds), "open": open_,
                               "home": str(P.table_home()),
                               "persist": self.persist}}
        if path == "/editions":
            return {"editions": {k: {**editions_map()[k],
                                     "pack_data": playable_data_available(k),
                                     "rulebook": rulebook_available(k)}
                                 for k in EDITION_ORDER}}
        parts = path.strip("/").split("/")
        if parts[0] == "campaigns" and len(parts) >= 2:
            cid = parts[1]
            if len(parts) == 2:
                return self._trigger("state", {"campaign": cid})
            if len(parts) == 4 and parts[2] == "npcs":
                return self._trigger("npc_sheet",
                                     {"campaign": cid, "npc": unquote(parts[3])})
            if len(parts) == 3 and parts[2] == "seat":
                name = (q.get("name") or [""])[0]
                return self._trigger("seat_view",
                                     {"campaign": cid, "seat": name})
        if path == "/campaigns":  # alone -> the campaigns list (join=CODE
            join = (q.get("join") or [""])[0]  # filters to that table's
            return self._trigger("list_campaigns",  # open campaign, if any)
                                 {"join": join})
        rel = "" if path in ("", "/") else path.lstrip("/")
        asset = _static_file(rel) if rel else _static_file("index.html")
        if asset is not None:
            return {"__static__": asset}
        raise ApiError(404, f"no GET {path}")

    def route_post(self, path: str, body: dict) -> dict:
        if not isinstance(body, dict):
            raise ApiError(400, "body must be a JSON object")
        if path == "/campaigns":
            spec = {"name": body.get("name"), "edition": body.get("edition"),
                    "seed": body.get("seed", 1), "pcs": body.get("pcs") or []}
            return self._trigger("open_campaign", {"campaign": spec})
        parts = path.strip("/").split("/")
        if parts[0] != "campaigns" or len(parts) < 3:
            raise ApiError(404, f"no POST {path}")
        cid = parts[1]
        leaf = parts[2] if len(parts) > 2 else ""
        ask = self._trigger
        if leaf == "pcs" and len(parts) == 3:
            return ask("add_pc", {"campaign": cid, "pc": body})
        if leaf == "npcs" and len(parts) == 3:
            return {"npcs": [
                ask("spawn_npc", {"campaign": cid, "cr": body.get("cr"),
                                  "kind": body.get("kind"),
                                  "name": None if i else body.get("name")})
                for i in range(int(body.get("count") or 1))]}
        if leaf == "encounter" and len(parts) == 3:
            return ask("declare_encounter", {"campaign": cid, **body})
        if leaf == "attack" and len(parts) == 3:
            return ask("attack", {"campaign": cid, **body})
        if leaf == "end-turn" and len(parts) == 3:
            return ask("end_turn", {"campaign": cid, **body})
        if leaf == "dice" and len(parts) == 3:
            return ask("roll_dice", {"campaign": cid,
                                     "expr": body.get("expr", "1d20"),
                                     "adv": body.get("adv")})
        if leaf == "scene" and len(parts) == 3:
            card = ask("scene", {"campaign": cid,
                                 "location": body.get("location"),
                                 "time": body.get("time"),
                                 "weather": body.get("weather"),
                                 "mood": body.get("mood"),
                                 "features": body.get("features")})
            prose = LLM.scene_prose(card, use_llm=body.get("llm", True))
            return {**card, "prose": prose["prose"],
                    "prose_source": prose["source"]}
        if leaf == "music" and len(parts) == 3:
            card = ask("music", {"campaign": cid,
                                 "mood": body.get("mood", "tension"),
                                 "bars": body.get("bars", 2),
                                 "bpm": body.get("bpm", 92),
                                 "want_wav": body.get("wav", False)})
            direction = LLM.music_direction(card,
                                            use_llm=body.get("llm", True))
            return {**card, **direction, "prose_source": direction["source"]}
        if leaf == "dm-voice" and len(parts) == 3:
            brief = ask("dm_brief", {"campaign": cid})
            out = LLM.dm_voice(brief, use_llm=body.get("llm", True))
            return {**out, "brief": brief, "llm_available": LLM.probe()["up"]}
        if leaf == "close" and len(parts) == 3:
            return ask("close_campaign", {"campaign": cid})
        raise ApiError(404, f"no POST {path}")


# module-level convenience for tests and the docs
def new_host() -> Host:
    return Host()


def auth_ok(required: str, header_auth: str | None, is_health: bool) -> bool:
    """The whole auth policy in one pure function:

    * no token configured  -> open table (the local default)
    * token configured     -> ``Authorization: Bearer <token>`` on every path
                               except GET /health (the ops/readiness probe;
                               it reveals only the pack inventory + counts)
    """
    if not required:
        return True
    if is_health:
        return True
    provided = header_auth or ""
    return hmac.compare_digest(provided, f"Bearer {required}")


class Handler(BaseHTTPRequestHandler):
    """The thin shell: parse -> route -> JSON. Nothing else."""

    server_version = "kainos-table/0.1"
    host: Host  # set in main()
    token: str = ""  # set in main(); "" = open table

    def _authorized(self, is_health: bool = False) -> bool:
        return auth_ok(
            Handler.token,
            self.headers.get("Authorization"),
            is_health)

    def _unauthorized(self) -> None:
        self._send(401, {"error": "unauthorized: this table requires a token "
                                   "(Authorization: Bearer …)"})

    def log_message(self, *a: object) -> None:  # quiet
        pass

    def _send(self, code: int, obj: dict) -> None:
        body = json.dumps(obj, indent=1).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except ValueError:
            raise ApiError(400, "body is not JSON")

    def _safe(self, fn) -> None:
        try:
            self._send(200, fn())
        except ApiError as e:
            self._send(e.code, {"error": e.msg})
        except Exception as e:  # noqa: BLE001 - API boundary: loud + typed 500
            self._send(500, {"error": f"{type(e).__name__}: {e}"})

    def do_OPTIONS(self) -> None:
        self._send(200, {"ok": True})

    def do_GET(self) -> None:
        is_health = urlsplit(self.path).path.rstrip("/") == "/health"
        if not self._authorized(is_health):
            return self._unauthorized()
        try:
            out = Handler.host.route_get(self.path)
        except ApiError as e:
            return self._send(e.code, {"error": e.msg})
        except Exception as e:  # noqa: BLE001 - loud + typed 500
            return self._send(500, {"error": f"{type(e).__name__}: {e}"})
        if "__static__" in out:
            body, ctype = out["__static__"]
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            if ctype.startswith("text/html"):
                self.send_header("Service-Worker-Allowed", "/")
            self.end_headers()
            self.wfile.write(body)
        else:
            self._send(200, out)

    def do_POST(self) -> None:
        if not self._authorized():
            return self._unauthorized()
        path = urlparse(self.path).path.rstrip("/")

        def run() -> dict:
            return Handler.host.route_post(path, self._body())

        self._safe(run)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="the D&D table API")
    ap.add_argument("--port", type=int, default=8788)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--token", default=None,
                    help="require Bearer auth (also via TABLE_TOKEN; CLI wins)"
                         "; leave unset for an open local table")
    args = ap.parse_args(argv)
    Handler.host = Host()
    Handler.token = args.token or os.environ.get("TABLE_TOKEN") or ""
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    mode = "auth on" if Handler.token else "open (no token)"
    print(f"the table is up: http://{args.host}:{args.port}   "
          f"(auth: {mode}, llm: {LLM.probe()})", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nthe table folds.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
