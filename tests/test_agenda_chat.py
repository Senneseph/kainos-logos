"""The chat surface: POST /api/chat answers from the instance's context
(the codex render) through an injected LLM factory — the stand-alone
conversational arm of the agenda service.

    python3 -m unittest tests.test_agenda_chat -v
"""
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from kainos.agenda.model import Project  # noqa: E402
from kainos.agenda.serve import serve  # noqa: E402
from kainos.agenda.store import AgendaStore  # noqa: E402


class _FakeBackend:
    """Captures the messages it is given; replies with a canned string."""

    def __init__(self) -> None:
        self.seen: list[list[dict[str, str]]] = []

    def complete(self, messages, fmt="json"):  # noqa: ANN001
        self.seen.append(messages)
        assert fmt is None, "chat is prose, not constrained JSON"
        return f"echo:{messages[-1]['content']}"


class _UnconfiguredBackend:
    def __init__(self) -> None:
        raise ValueError("OLLAMA_ENDPOINT not set (owner's .env)")


def _post(url: str, body: dict) -> tuple[int, dict]:
    req = urllib.request.Request(
        url, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


class ChatTests(unittest.TestCase):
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

    def _serve_with(self, factory) -> ThreadingHTTPServer:
        srv = serve(self.db, port=0, llm_factory=factory)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        self.addCleanup(srv.shutdown)
        self.addCleanup(srv.server_close)
        return srv

    def test_chat_answers_from_context(self):
        backend = _FakeBackend()
        srv = self._serve_with(lambda: backend)
        url = f"http://127.0.0.1:{srv.server_address[1]}/api/chat"
        status, body = _post(url, {"message": "hello", "project": "proj-x"})
        self.assertEqual(status, 200)
        self.assertEqual(body["reply"], "echo:hello")
        self.assertEqual(body["project"], "proj-x")
        # the system prompt IS the rendered context document
        system = backend.seen[0][0]
        self.assertEqual(system["role"], "system")
        self.assertIn("Proj X", system["content"])
        self.assertIn("named gaps", system["content"])

    def test_chat_carries_history(self):
        backend = _FakeBackend()
        srv = self._serve_with(lambda: backend)
        url = f"http://127.0.0.1:{srv.server_address[1]}/api/chat"
        _post(url, {"message": "second", "project": "proj-x",
                    "history": [{"role": "user", "content": "first"},
                                {"role": "assistant", "content": "ack"}]})
        roles = [m["role"] for m in backend.seen[0]]
        self.assertEqual(roles, ["system", "user", "assistant", "user"])

    def test_chat_unknown_project_is_named_404(self):
        srv = self._serve_with(lambda: _FakeBackend())
        url = f"http://127.0.0.1:{srv.server_address[1]}/api/chat"
        status, body = _post(url, {"message": "hi", "project": "ghost"})
        self.assertEqual(status, 404)
        self.assertIn("ghost", body["error"])

    def test_chat_unconfigured_llm_is_named_503(self):
        def factory():
            raise ValueError("OLLAMA_ENDPOINT not set (owner's .env)")
        srv = self._serve_with(factory)
        url = f"http://127.0.0.1:{srv.server_address[1]}/api/chat"
        status, body = _post(url, {"message": "hi", "project": "proj-x"})
        self.assertEqual(status, 503)
        self.assertIn("llm not configured", body["error"])

    def test_chat_llm_failure_is_named_502(self):
        class _Down:
            def complete(self, messages, fmt="json"):  # noqa: ANN001
                raise ConnectionError("no route to host")
        srv = self._serve_with(lambda: _Down())
        url = f"http://127.0.0.1:{srv.server_address[1]}/api/chat"
        status, body = _post(url, {"message": "hi", "project": "proj-x"})
        self.assertEqual(status, 502)
        self.assertIn("llm call failed", body["error"])

    def test_chat_empty_message_is_400(self):
        srv = self._serve_with(lambda: _FakeBackend())
        url = f"http://127.0.0.1:{srv.server_address[1]}/api/chat"
        status, _ = _post(url, {"message": "  ", "project": "proj-x"})
        self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()