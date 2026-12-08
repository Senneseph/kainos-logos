"""The agenda service: ``kainos agenda serve`` (S1c).

A small stdlib HTTP server that is the machine side of the HITL loop:

- **JSON API** for every client — the PWA, 3rd-party projectors, live
  monitors (``GET /api/projects`` ``GET /api/tasks`` ``GET /api/alerts``
  (open HITL cards) ``GET /api/activities`` ``GET /api/dayplan``
  ``GET /api/cr`` + ``POST /api/cr[/\u003cid\u003e/\u003caction\u003e]`` (inter-project
  change requests) ``GET /api/events`` (the ledger stream) ``GET /api/protocol`` (the
  ``kainos/agenda/api/1`` document) ``POST /api/alerts/<id>/decide``
  ``POST /api/activities/start``).
- **the tick loop**: a background thread ticks the ActivityEngine once a
  second (real clock), so overrun cards fire exactly once and stay open
  until decided.
- **the PWA shell**: static files from ``agenda/web/`` (TypeScript,
  built per ledger 07) — installable, service-worker cache for the
  Pixi's idle-maximized profile (long poll interval, no websockets).
- **optional Kanboard mirror**: open HITL cards become tasks on the
  world board (reference ``hitl-<id>``) so the phone's cards are also on
  the human board; decided cards close. Idempotent by reference.

The server is deliberately small and dependency-free (stdlib only); it
is Python *by architecture* (platform core, ledger 07 row "kainos-logos
platform core"), while everything a human touches — the PWA — is
TypeScript.
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from kainos.agenda.alerts import (
    ActivityEngine,
    AlertEngine,
    CardSync,
    deadline_risk_sync,
)
from kainos.agenda.change_requests import InvalidTransition as CrInvalidTransition
from kainos.agenda.change_requests import (
    acknowledge as cr_acknowledge,
    decide as cr_decide,
    escalate as cr_escalate,
    file as cr_file,
    get as cr_get,
    list_requests as cr_list,
    resolve as cr_resolve,
)
from kainos.agenda.dayplan import plan_day
from kainos.agenda.kanboard import KanboardClient, KanboardError
from kainos.agenda.store import AgendaStore

__all__ = ["build_handler", "serve"]

WEB_DIR = Path(__file__).parent / "web" / "dist"

#: The ``kainos/agenda/api/1`` document, served at ``GET /api/protocol``.
#: The spec of record is ``specs/agenda_api/1.md`` — keep the two in sync.
PROTOCOL: dict[str, Any] = {
    "api": "kainos/agenda/api/1",
    "version": 1,
    "description": (
        "The kainos Agenda protocol. Every consumer — the built-in PWA, "
        "the Kanboard mirror, third-party projectors, and live monitors "
        "(the Pixi endpoint line) — is the same client of the same "
        "protocol; no privileged UI exists. The append-only event ledger "
        "is the source of truth; everything else is a view."
    ),
    "endpoints": {
        "GET /api/protocol": "this document",
        "GET /api/projects": "the world tree (non-stale projects, manifest facts merged)",
        "GET /api/tasks?project=<id>": "task rows (all projects or one)",
        "GET /api/alerts": "open HITL cards (the human's queue)",
        "POST /api/alerts/<id>/decide": "decide a card {option, by}",
        "GET /api/activities": "in-flight activities",
        "POST /api/activities/start": "start an activity {project, task, identity}",
        "GET /api/dayplan?project=<id>": "the deterministic day plan (fingerprinted)",
        "GET /api/cr?state=&project=": "inter-project change requests (FOSS-style negotiation)",
        "GET /api/cr/<id>": "one change request",
        "POST /api/cr": "file a change request {from_project, to_project, subject, body, refs}",
        "POST /api/cr/<id>/ack": "recipient acknowledges {by}",
        "POST /api/cr/<id>/decide": "recipient decides {decision: accepted|rejected|deferred, note, by}",
        "POST /api/cr/<id>/resolve": "close an accepted request {ref, by}",
        "POST /api/cr/<id>/escalate": "escalate to the owner seat {reason, by} (opens a HITL card)",
        "GET /api/events": "the append-only ledger stream (the sync primitive)",
        "GET /api/health": "liveness",
    },
    "stream": {
        "endpoint": "GET /api/events?since=<id>&project=<id>&name=<name>&limit=<n>",
        "cursor": "since: event id, integer; 0 = the full ledger",
        "ordering": "ascending by id; ids are monotonically increasing with no gaps (append-only — no deletes, no rewrites)",
        "polling": "a client polls with since=last_seen_id and advances its cursor to the response's last; when count == limit, another page follows (poll again with since=last)",
        "filters": "optional project=<project-id>, name=<event-name>, limit (default 200, max 1000)",
        "response": "{since, count, events: [{id, name, project_id, detail, at}], last}",
        "transport": (
            "v1 is plain HTTP polling (proxy-friendly; sized for the Pixi's "
            "idle-maximized Wi-Fi profile). A streaming transport (SSE/WebSocket) "
            "MAY be added later provided it preserves since-id ordering and "
            "completeness; clients must not depend on transport-specific behavior."
        ),
    },
    "errors": "non-2xx responses are JSON {error: <message>}",
    "versioning": "a breaking change bumps the version (kainos/agenda/api/2); new event names and new fields are non-breaking",
}


def _mirror_hitl(store: AgendaStore, client: KanboardClient) -> None:
    """Open cards -> world-board tasks (reference hitl-<id>); decided
    cards close. Idempotent by reference."""
    world = store.get_project("world")
    if world is None:
        return
    try:
        kb = client.get_project_by_name(world.name)
    except KanboardError:
        return
    if kb is None:
        return
    kb_id = int(kb["id"])
    for card in store.hitl_cards(status="open"):
        ref = f"hitl-{card['id']}"
        if client.get_task_by_reference(kb_id, ref) is None:
            tid = client.create_task(
                kb_id,
                f"HITL: {card['what']}",
                description=card["context"] + f"\noptions: {', '.join(card['options'])}",
                reference=ref,
            )
            store.upsert_task("world", f"HITL: {card['what']}", reference=ref, source="module", kb_id=tid)
    # close decided cards that are still open on the board
    for card in store.hitl_cards(status="decided"):
        t = client.get_task_by_reference(kb_id, f"hitl-{card['id']}")
        if t and t.get("status") != 3:
            client.close_task(int(t["id"]))


def build_handler(store: AgendaStore, alerts: AlertEngine, activity: ActivityEngine, kanboard: KanboardClient | None, db_path: str = "data/agenda.sqlite", llm_factory: Any = None):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:  # quiet
            pass

        # ------------------------------------------------------------ json

        def _json(self, code: int, obj: Any) -> None:
            body = json.dumps(obj, ensure_ascii=True).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _body(self) -> dict[str, Any]:
            n = int(self.headers.get("Content-Length") or 0)
            if not n:
                return {}
            try:
                return json.loads(self.rfile.read(n).decode("utf-8"))
            except json.JSONDecodeError:
                return {}

        # ------------------------------------------------------------ GET

        def do_GET(self) -> None:
            p = self.path.split("?", 1)[0]
            if p == "/api/projects":
                self._json(200, [x.to_dict() for x in store.list_projects(include_stale=False)])
                return
            if p == "/api/tasks":
                project = None
                if "?" in self.path:
                    for kv in self.path.split("?", 1)[1].split("&"):
                        if kv.startswith("project="):
                            project = kv.split("=", 1)[1]
                self._json(200, store.list_tasks(project))
                return
            if p == "/api/alerts":
                self._json(200, store.hitl_cards(status="open"))
                return
            if p == "/api/activities":
                self._json(200, store.activities())
                return
            if p == "/api/dayplan":
                project = ""
                if "?" in self.path:
                    for kv in self.path.split("?", 1)[1].split("&"):
                        if kv.startswith("project="):
                            project = kv.split("=", 1)[1]
                if not project:
                    self._json(400, {"error": "project required"})
                    return
                plan = plan_day(store, project, time.time(), time.time() + 8 * 3600)
                self._json(
                    200,
                    {
                        "fingerprint": plan.fingerprint(),
                        "fits": plan.fits,
                        "blocks": [
                            {"start": b.start, "end": b.end, "kind": b.kind, "ref": b.ref, "label": b.label}
                            for b in plan.blocks
                        ],
                        "carryover": list(plan.carryover),
                    },
                )
                return
            if p == "/api/health":
                self._json(200, {"ok": True})
                return
            if p == "/api/protocol":
                self._json(200, PROTOCOL)
                return
            if p.startswith("/api/projects/") and p.endswith("/context"):
                from urllib.parse import unquote as _unquote

                pid = _unquote(p[len("/api/projects/"):-len("/context")])
                if not pid:
                    self._json(400, {"error": "bad project id"})
                    return
                from kainos.agenda.context import CodexError, render_context
                try:
                    self._json(200, render_context(store, db_path, pid))
                except CodexError as e:
                    self._json(404, {"error": str(e)})
                return
            if p == "/api/cr":
                qs = parse_qs(self.path.split("?", 1)[1]) if "?" in self.path else {}
                self._json(
                    200,
                    cr_list(
                        store,
                        state=(qs.get("state") or [""])[0] or None,
                        project=(qs.get("project") or [""])[0] or None,
                    ),
                )
                return
            if p.startswith("/api/cr/"):
                parts = p.split("/")
                # /api/cr/<id> (GET fetch only; actions are POST)
                try:
                    cr_id = int(parts[3])
                except (IndexError, ValueError):
                    self._json(400, {"error": "bad change-request id"})
                    return
                if len(parts) > 4:
                    self._json(404, {"error": "not found"})
                    return
                cr = cr_get(store, cr_id)
                if cr is None:
                    self._json(404, {"error": f"no change request {cr_id}"})
                    return
                self._json(200, cr)
                return
            if p == "/api/events":
                qs = parse_qs(self.path.split("?", 1)[1]) if "?" in self.path else {}
                try:
                    since = int((qs.get("since") or ["0"])[0])
                    limit = min(max(int((qs.get("limit") or ["200"])[0]), 1), 1000)
                except ValueError:
                    self._json(400, {"error": "since and limit must be integers"})
                    return
                evs = store.events_since(
                    since,
                    limit=limit,
                    project_id=(qs.get("project") or [""])[0] or None,
                    name=(qs.get("name") or [""])[0] or None,
                )
                self._json(
                    200,
                    {
                        "since": since,
                        "count": len(evs),
                        "events": [
                            {"id": e.id, "name": e.name, "project_id": e.project_id, "detail": e.detail, "at": e.at}
                            for e in evs
                        ],
                        "last": evs[-1].id if evs else since,
                    },
                )
                return
            self._static(p)

        def _static(self, p: str) -> None:
            if p in ("", "/"):
                p = "/index.html"
            f = (WEB_DIR / p.lstrip("/")).resolve()
            if WEB_DIR.resolve() not in f.parents and f != WEB_DIR.resolve():
                self._json(404, {"error": "not found"})
                return
            if not f.is_file():
                self._json(404, {"error": "not found"})
                return
            data = f.read_bytes()
            ctype = {
                ".html": "text/html",
                ".js": "text/javascript",
                ".css": "text/css",
                ".webmanifest": "application/manifest+json",
                ".svg": "image/svg+xml",
                ".png": "image/png",
                ".ico": "image/x-icon",
            }.get(f.suffix, "application/octet-stream")
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            if f.suffix in (".js", ".html", ".css"):
                self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)

        # ----------------------------------------------------------- POST

        def do_POST(self) -> None:
            p = self.path.split("?", 1)[0]
            if p == "/api/chat":
                b = self._body()
                msg = str(b.get("message", "")).strip()
                if not msg:
                    self._json(400, {"error": "message is required"})
                    return
                pid = str(b.get("project") or "kainos-logos")
                from kainos.agenda.context import CodexError, markdown_context, render_context
                try:
                    ctx = render_context(store, db_path, pid)
                except CodexError as e:
                    self._json(404, {"error": str(e)})
                    return
                factory = llm_factory or _default_llm
                try:
                    backend = factory()
                except ValueError as e:
                    # named refusal, never silent: the LLM arm is unconfigured
                    self._json(503, {"error": f"llm not configured: {e}"})
                    return
                system = (
                    "You are Kainos, the kainos-logos instance running on the "
                    "owner's machine. Your entire state is the context document "
                    "below, rendered from the codex. Answer from it; when it "
                    "does not contain the answer, say so plainly — named gaps, "
                    "never invented facts.\n\n" + markdown_context(ctx)
                )
                messages: list[dict[str, str]] = [{"role": "system", "content": system}]
                for m in (b.get("history") or [])[-20:]:
                    if m.get("role") in ("user", "assistant") and m.get("content"):
                        messages.append({"role": str(m["role"]), "content": str(m["content"])})
                messages.append({"role": "user", "content": msg})
                try:
                    reply = backend.complete(messages, fmt=None)
                except Exception as e:  # noqa: BLE001 - an LLM failure is a 502
                    self._json(502, {"error": f"llm call failed: {e}"})
                    return
                self._json(200, {
                    "reply": reply,
                    "project": pid,
                    "fingerprint": str(ctx["fingerprint"])[:12],
                })
                return
            if p == "/api/cr":
                b = self._body()
                try:
                    cr_id = cr_file(
                        store,
                        str(b.get("from_project", "")),
                        str(b.get("to_project", "")),
                        str(b.get("subject", "")),
                        str(b.get("body", "")),
                        [str(r) for r in (b.get("refs") or [])],
                    )
                    self._json(201, {"ok": True, "cr": cr_get(store, cr_id)})
                except CrInvalidTransition as e:
                    self._json(409, {"error": str(e)})
                return
            if p.startswith("/api/cr/"):
                parts = p.split("/")
                # /api/cr/<id>/<action> (POST actions)
                try:
                    cr_id = int(parts[3])
                except (IndexError, ValueError):
                    self._json(400, {"error": "bad change-request id"})
                    return
                action = parts[4] if len(parts) > 4 else ""
                b = self._body()
                try:
                    if action == "ack":
                        cr_acknowledge(store, cr_id, str(b.get("by", "")))
                    elif action == "decide":
                        cr_decide(
                            store, cr_id, str(b.get("decision", "")), str(b.get("note", "")), str(b.get("by", ""))
                        )
                    elif action == "resolve":
                        cr_resolve(store, cr_id, str(b.get("ref", "")), str(b.get("by", "")))
                    elif action == "escalate":
                        cr_escalate(store, cr_id, str(b.get("reason", "")), str(b.get("by", "")), alerts.open_card)
                    else:
                        self._json(404, {"error": "not found"})
                        return
                    self._json(200, {"ok": True, "cr": cr_get(store, cr_id)})
                except CrInvalidTransition as e:
                    self._json(409, {"error": str(e)})
                return
            if p.startswith("/api/alerts/") and p.endswith("/decide"):
                try:
                    cid = int(p.split("/")[3])
                except (IndexError, ValueError):
                    self._json(400, {"error": "bad card id"})
                    return
                b = self._body()
                try:
                    alerts.decide(cid, str(b.get("option", "")), str(b.get("by", "owner")))
                    # activity cards route to the activity engine
                    card = store.hitl_get(cid)
                    if card and card["card_class"] == "activity_overrun":
                        activity.resolve(cid, str(b.get("option", "")), str(b.get("by", "owner")))
                    self._json(200, {"ok": True})
                except Exception as e:  # noqa: BLE001 - a card error is a 4xx
                    self._json(409, {"error": str(e)})
                return
            if p == "/api/activities/start":
                b = self._body()
                aid = activity.start(str(b.get("project", "")), str(b.get("task", "")), str(b.get("identity", "")))
                self._json(200, {"activity": aid})
                return
            self._json(404, {"error": "not found"})

    return Handler


def _default_llm():
    """The production LLM arm: ANY externally provided server speaking the
    standard OpenAI chat-completions API (vLLM today), from the environment
    (LLM_BASE_URL / LLM_MODEL / optional LLM_API_KEY). The LLM is never
    bundled — the instance takes a URL. Raises ValueError when
    unconfigured; the route turns that into a named 503, never silent."""
    from kainos.lang.llm import OpenAICompatBackend
    return OpenAICompatBackend()


def serve(
    db_path: str,
    port: int = 8095,
    kanboard_base: str | None = None,
    kanboard_token: str | None = None,
    llm_factory: Any = None,
) -> ThreadingHTTPServer:
    """Start the agenda service (blocking). Returns the server (the
    caller may serve_forever or, in tests, shut it down)."""
    store = AgendaStore(db_path)
    alerts = AlertEngine(store, now=time.time)
    activity = ActivityEngine(store, alerts, now=time.time)
    cards = CardSync(store, alerts)
    kb: KanboardClient | None = None
    if kanboard_base and kanboard_token:
        kb = KanboardClient(kanboard_base, kanboard_token)

    def tick_loop() -> None:
        while True:
            try:
                cards.sync()
                deadline_risk_sync(store, alerts, time.time())
                activity.tick()
                if kb is not None:
                    _mirror_hitl(store, kb)
            except Exception:  # noqa: BLE001 S110 - the loop must never die
                pass
            time.sleep(1.0)

    threading.Thread(target=tick_loop, daemon=True).start()
    handler = build_handler(store, alerts, activity, kb, db_path, llm_factory)
    httpd = ThreadingHTTPServer(("0.0.0.0", port), handler)
    return httpd


def main(argv: list[str] | None = None) -> int:
    import argparse
    import os

    ap = argparse.ArgumentParser(prog="kainos agenda serve")
    ap.add_argument("--db", default="data/agenda.sqlite")
    ap.add_argument("--port", type=int, default=int(os.environ.get("AGENDA_PORT", "8095")))
    ap.add_argument("--kanboard", default=os.environ.get("AGENDA_KANBOARD", ""))
    ap.add_argument("--kanboard-token", default=os.environ.get("KANBOARD_API_TOKEN", ""))
    args = ap.parse_args(argv)
    httpd = serve(args.db, args.port, args.kanboard or None, args.kanboard_token or None)
    print(f"agenda service on :{args.port} (db {args.db}; kanboard {'on' if args.kanboard else 'off'})")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
