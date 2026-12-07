"""The project backbone loop: per-project codex context instances,
rehydration renders, document projection, world-codex inheritance,
and the service route.

    python3 -m unittest tests.test_agenda_context -v
"""
import json
import os
import sys
import tempfile
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))  # repo root (tools/)

from kainos.agenda.context import (  # noqa: E402
    CodexError,
    codex_add,
    make_assertion,
    markdown_context,
    render_context,
)
from kainos.agenda.model import Project  # noqa: E402
from kainos.agenda.serve import serve  # noqa: E402
from kainos.agenda.store import AgendaStore  # noqa: E402


def _a(aid, s, r, o, observer="owner"):
    return make_assertion(aid, s, r, o, observer=observer,
                          source_uri=f"test://src/{aid}")


class ContextTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.db = os.path.join(self._td.name, "agenda.sqlite")
        self.store = AgendaStore(self.db)
        self.store.upsert_project(
            Project(id="proj-x", name="Proj X", kind="repo", parent_id="world"),
            "local:test")

    def tearDown(self):
        self.store.close()
        self._td.cleanup()

    # ---- codification -------------------------------------------------
    def test_codex_add_stores_and_ledgers(self):
        aid = codex_add(self.store, self.db, "proj-x",
                        _a("ax1", "api", "uses", "loopback-only-broker"))
        self.assertEqual(aid, "ax1")
        evs = self.store.events(project_id="proj-x", name="codex_asserted")
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0].detail["assertion"], "ax1")
        # and it is in the rehydration render
        ctx = render_context(self.store, self.db, "proj-x")
        self.assertEqual([c["id"] for c in ctx["codex"]], ["ax1"])

    def test_codex_add_requires_provenance_observer(self):
        bad = make_assertion("ax2", "s", "r", "o", observer="owner")
        bad["provenance"] = {"observer": "", "source": None}
        with self.assertRaises(CodexError):
            codex_add(self.store, self.db, "proj-x", bad)

    def test_make_assertion_rejects_bad_status(self):
        with self.assertRaises(CodexError):
            make_assertion("x", "s", "r", "o", observer="o", status="vibes")

    def test_codex_add_rejects_unknown_project(self):
        with self.assertRaises(CodexError):
            render_context(self.store, self.db, "nope")

    # ---- inheritance --------------------------------------------------
    def test_world_codex_is_inherited(self):
        codex_add(self.store, self.db, "world",
                  _a("world1", "failure", "is", "named-never-silent"))
        codex_add(self.store, self.db, "proj-x",
                  _a("x1", "cache", "is", "ttl-bounded"))
        ctx = render_context(self.store, self.db, "proj-x")
        self.assertEqual([c["id"] for c in ctx["inherited"]], ["world1"])
        self.assertEqual([c["id"] for c in ctx["codex"]], ["x1"])

    # ---- render -------------------------------------------------------
    def test_render_has_all_backbone_sections(self):
        codex_add(self.store, self.db, "proj-x", _a("x1", "s", "r", "o"))
        self.store.upsert_task("proj-x", "Build it")
        self.store.add_change_request("proj-x", "proj-y", "need api", "body")
        ctx = render_context(self.store, self.db, "proj-x")
        for key in ("project", "inherited", "codex", "tasks", "workflows",
                    "change_requests", "recent_events", "fingerprint"):
            self.assertIn(key, ctx)
        self.assertEqual(ctx["project"]["id"], "proj-x")
        self.assertEqual(ctx["tasks"][0]["title"], "Build it")
        self.assertEqual(ctx["change_requests"][0]["state"], "filed")
        # fingerprint is stable for identical state, and changes on mutation
        again = render_context(self.store, self.db, "proj-x")
        self.assertEqual(ctx["fingerprint"], again["fingerprint"])
        codex_add(self.store, self.db, "proj-x", _a("x2", "s2", "r", "o"))
        changed = render_context(self.store, self.db, "proj-x")
        self.assertNotEqual(ctx["fingerprint"], changed["fingerprint"])

    # ---- projection ---------------------------------------------------
    def test_markdown_projection(self):
        codex_add(self.store, self.db, "world",
                  _a("w1", "invariant", "is", "tested-not-assumed"))
        codex_add(self.store, self.db, "proj-x", _a("x1", "api", "uses", "broker"))
        md = markdown_context(render_context(self.store, self.db, "proj-x"))
        self.assertIn("# Proj X — project context", md)
        self.assertIn("## Inherited (house style — world codex)", md)
        self.assertIn("**invariant** `is` → **tested-not-assumed**", md)
        self.assertIn("## Codex (this project's decisions)", md)
        self.assertIn("## Recent ledger", md)

    # ---- service route -------------------------------------------------
    def test_serve_context_route(self):
        codex_add(self.store, self.db, "proj-x", _a("x1", "s", "r", "o"))
        srv = serve(self.db, port=0)
        # serve() returns without serving; run the accept loop in a thread
        # or shutdown() would block forever (it waits on the loop's event).
        import threading
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            url = f"http://127.0.0.1:{srv.server_address[1]}/api/projects/proj-x/context"
            with urllib.request.urlopen(url, timeout=5) as r:
                body = json.loads(r.read())
            self.assertEqual(body["project"]["id"], "proj-x")
            self.assertEqual([c["id"] for c in body["codex"]], ["x1"])
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(
                    f"http://127.0.0.1:{srv.server_address[1]}/api/projects/ghost/context",
                    timeout=5)
        finally:
            srv.shutdown()
            srv.server_close()


class StyleSeedTests(unittest.TestCase):
    def test_seed_is_valid_and_idempotent(self):
        repo = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        seed = json.loads(open(
            os.path.join(repo, "specs", "style_codex", "seed.json")).read())
        self.assertGreater(len(seed), 10)
        ids = [a["id"] for a in seed]
        self.assertEqual(len(ids), len(set(ids)))
        for a in seed:
            self.assertIn("provenance", a)
            self.assertTrue(a["provenance"]["observer"])
            self.assertIn(a["status"], ("established", "candidate"))
        with tempfile.TemporaryDirectory() as td:
            db = os.path.join(td, "agenda.sqlite")
            store = AgendaStore(db)
            from tools.apply_style_codex import main as apply_main
            self.assertEqual(apply_main(["--db", db,
                                         "--seed", os.path.join(repo, "specs", "style_codex", "seed.json")]), 0)
            # idempotent: a second run adds nothing
            before = len(store.events(project_id="world", name="codex_asserted"))
            self.assertEqual(apply_main(["--db", db,
                                         "--seed", os.path.join(repo, "specs", "style_codex", "seed.json")]), 0)
            after = len(store.events(project_id="world", name="codex_asserted"))
            self.assertEqual(before, after)
            store.close()


if __name__ == "__main__":
    unittest.main()
