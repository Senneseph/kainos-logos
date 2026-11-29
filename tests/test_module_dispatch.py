"""The dispatch surface (kainos/module/1 adapter): kainos as the baseline
personality system, MGMT as the broker, the fleet as the hands.

The fake broker is a stdlib HTTP server that speaks the MGMT wire and
enforces the contract the way the real one does: temperature 0 is what
the dispatcher sends, modality routes, 409 is named, down is named.
"""

from __future__ import annotations

import json
import os
import socket
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kainos.lang.dispatch import (  # noqa: E402
    BrokerDown,
    Dispatcher,
    MalformedDocument,
    NoCapability,
    NoResource,
)


class FakeBroker:
    """Speaks /v1/status, /v1/resources, /v1/chat; records what it saw."""

    def __init__(self, down: bool = False) -> None:
        self.down = down
        self.seen: list[dict] = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, payload):
                body = json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # noqa: N802
                if self.path == "/v1/status" or self.path == "/v1/resources":
                    rs = [{"name": "fleet", "kind": "llm", "up": True,
                           "modalities": ["text", "image_in"], "cost_dph": 1.82},
                          {"name": "text-only", "kind": "llm", "up": True,
                           "modalities": ["text"], "cost_dph": 0.0}]
                    return self._send(200, {"resources": rs})
                self._send(200, {"up": True, "resources": 2})

            def do_POST(self):  # noqa: N802
                if self.path != "/v1/chat":
                    return self._send(404, {"error": {"type": "NotFound", "message": "x"}})
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                outer.seen.append(body)
                if body.get("modality") == "image_in" and body.get("name") == "text-only":
                    return self._send(409, {"error": {"type": "ModalityUnsupported",
                                                      "message": "text-only serves ['text']"}})
                if body.get("name") == "missing":
                    return self._send(404, {"error": {"type": "NotRegistered",
                                                      "message": "no such resource"}})
                if body.get("name") == "nodown":
                    return self._send(503, {"error": {"type": "ResourceDown",
                                                      "message": "down"}})
                content = body["messages"][-1]["content"]
                if isinstance(content, list):
                    imgs = sum(1 for p in content if p.get("type") == "image_url")
                    text = " ".join(p.get("text", "") for p in content if p.get("type") == "text")
                    content = f"[{imgs}img] {text}"
                if "JSON document" in str(content):  # expects: json
                    if "broken-json" in str(content):
                        reply = "{not json"
                    elif "fenced" in str(content):
                        reply = "```json\n" + json.dumps({"ok": True, "fenced": True}) + "\n```"
                    else:
                        reply = json.dumps({"ok": True, "echo": str(content)[:80]})
                else:
                    reply = f"done: {content}"
                self._send(200, {"content": reply, "resource": body.get("name") or "fleet",
                                 "raw": {}})

        self._sock = socket.socket()
        self._sock.bind(("127.0.0.1", 0))
        port = self._sock.getsockname()[1]
        self._sock.close()
        self.server = ThreadingHTTPServer(("127.0.0.1", port), H)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{port}"

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def _png(path: Path) -> Path:
    import struct
    import zlib

    w = h = 4
    raw = b"".join(b"\x00" + b"\xff\x00\x00" * w for _ in range(h))

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    path.write_bytes(b"\x89PNG\r\n\x1a\n"
                     + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw))
                     + chunk(b"IEND", b""))
    return path


class DispatchTest(unittest.TestCase):
    def setUp(self) -> None:
        self.broker = FakeBroker()
        self.d = Dispatcher(url=self.broker.url)
        self.tmp = Path(__file__).parent
        self.png = _png(self.tmp / "_dispatch_test.png")

    def tearDown(self) -> None:
        self.broker.stop()
        self.png.unlink(missing_ok=True)

    def test_llm_chat_sends_deterministic_contract(self):
        reply = self.d.llm_chat("hello")
        self.assertIn("done:", reply)
        body = self.broker.seen[-1]
        self.assertEqual(body["temperature"], 0)  # deterministic by default
        self.assertIn("max_tokens", body)

    def test_images_flow_as_multimodal_content_list(self):
        reply = self.d.llm_chat("describe", images=[self.png], modality="image_in")
        self.assertIn("[1img]", reply)
        self.assertIn("describe", reply)

    def test_dispatch_json_task_returns_a_document(self):
        doc = self.d.dispatch({"instructions": "classify",
                               "inputs": {"label": "housing"},
                               "expects": "json"})
        self.assertIsInstance(doc, dict)
        self.assertTrue(doc["ok"])
        # the wire carried the JSON inputs, deterministically keyed
        self.assertIn("INPUTS (JSON):", self.broker.seen[-1]["messages"][-1]["content"])

    def test_dispatch_fenced_json_is_normalized_deterministically(self):
        doc = self.d.dispatch({"instructions": "fenced please", "expects": "json"})
        self.assertEqual(doc, {"ok": True, "fenced": True})

    def test_dispatch_malformed_json_is_named(self):
        with self.assertRaises(MalformedDocument):
            self.d.dispatch({"instructions": "broken-json please", "expects": "json"})

    def test_dispatch_requires_instructions(self):
        from kainos.lang.dispatch import DispatchError
        with self.assertRaises(DispatchError):
            self.d.dispatch({"inputs": {}})

    def test_modality_refusal_is_named_not_silent(self):
        d = Dispatcher(url=self.broker.url, resource="text-only")
        with self.assertRaises(NoCapability):
            d.llm_chat("x", modality="image_in")

    def test_resource_down_is_named(self):
        d = Dispatcher(url=self.broker.url, resource="nodown")
        with self.assertRaises(NoResource):
            d.llm_chat("x")

    def test_broker_down_is_named(self):
        d = Dispatcher(url="http://127.0.0.1:1", timeout=2.0)  # nothing there
        with self.assertRaises(BrokerDown):
            d.llm_chat("x")

    def test_resource_status_and_acquire(self):
        rs = self.d.resource_status()
        self.assertEqual({r["name"] for r in rs}, {"fleet", "text-only"})
        self.assertEqual(self.d.resource_acquire(modality="image_in"), "fleet")
        self.assertIsNone(self.d.resource_acquire(modality="audio_out"))


if __name__ == "__main__":
    unittest.main()
