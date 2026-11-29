"""Task dispatch to the MGMT broker (the shelf's common utility surface).

kainos-logos is a baseline personality/orchestration system: identities,
agenda, contracts, deterministic core. The HEAVY lifting — including any
modality (text, image-in, later audio/video) — is DISPATCHED to LLM
resources through MGMT. Nothing in this module holds a provider
endpoint, key, or URL of its own: it speaks only the broker wire
(``kainos/module/1`` adapter surface: llm_chat / resource_status /
resource_acquire / resource_release).

Contract (deterministic by default, named failures only — P11):

- ``temperature: 0`` unless the caller says otherwise;
- a task that declares ``expects: "json"`` is parsed before it is
  returned — a malformed document is a NAMED error, never a string;
- broker down -> :class:`BrokerDown`; the broker says a resource cannot
  serve the modality -> :class:`NoCapability`; no healthy resource ->
  :class:`NoResource` (all named, none silent).

Env: ``MGMT_URL`` (default ``http://127.0.0.1:7900``), optional
``MGMT_RESOURCE`` (pin the resource; else the broker routes).

Stdlib only — runs in the pinned image and any venv alike.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

__all__ = [
    "BrokerDown",
    "DispatchError",
    "Dispatcher",
    "MalformedDocument",
    "NoCapability",
    "NoResource",
]

DEFAULT_URL = "http://127.0.0.1:7900"
DEFAULT_TIMEOUT = 600.0  # fleet completions are slow; be patient, be named


class DispatchError(RuntimeError):
    """Base for named dispatch failures (never silent, never invented)."""


class BrokerDown(DispatchError):
    """The MGMT broker service itself is unreachable."""


class NoCapability(DispatchError):
    """The broker refuses: the resource does not serve the requested
    modality (its 409 ModalityUnsupported, carried as a name)."""


class NoResource(DispatchError):
    """The broker has no usable resource (no registration / all down)."""


class MalformedDocument(DispatchError):
    """The model answered, but not with the document the task asked for."""


def _image_part(image: str | os.PathLike, mime: str | None = None) -> dict[str, Any]:
    import base64
    import mimetypes

    p = os.fspath(image)
    if mime is None:
        mime, _ = mimetypes.guess_type(p)
        mime = mime or "image/png"
    b64 = base64.b64encode(Path(p).read_bytes()).decode()
    return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}


class Dispatcher:
    """One broker behind the dispatch face. Construct with an explicit
    URL for tests; otherwise the env contract above."""

    def __init__(self, url: str | None = None,
                 resource: str | None = None,
                 timeout: float = DEFAULT_TIMEOUT) -> None:
        self.url = (url or os.environ.get("MGMT_URL") or DEFAULT_URL).rstrip("/")
        self.resource = resource or os.environ.get("MGMT_RESOURCE") or None
        self.timeout = timeout

    # ------------------------------------------------------ raw wire

    def _request(self, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path, data=data,
                                     headers={"Content-Type": "application/json"},
                                     method="POST" if data else "GET")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            try:
                err = json.load(e)
            except Exception:  # noqa: BLE001 — a named error, whatever the body
                err = {"error": {"type": "Upstream", "message": str(e)}}
            etype = (err.get("error") or {}).get("type", "Upstream")
            msg = (err.get("error") or {}).get("message", str(e))
            if etype == "ModalityUnsupported":
                raise NoCapability(msg) from None
            if etype in ("NoResource", "ResourceDown"):
                raise NoResource(msg) from None
            raise DispatchError(f"broker {etype}: {msg}") from None
        except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
            raise BrokerDown(f"broker unreachable at {self.url}: {e}") from None

    # ---------------------------------------------------- the surface

    def resource_status(self) -> list[dict[str, Any]]:
        """What the broker has right now: name, base, modalities, up,
        cost (public fields only — the wire never carries secrets)."""

        return self._request("/v1/status").get("resources", [])

    def resource_acquire(self, modality: str | None = None) -> str | None:
        """What the broker would route to: the first UP resource that
        serves the modality (None when nothing can). The lease is
        implicit in the next call (stateless HTTP; release is the
        contract's no-op)."""

        up = [r["name"] for r in self.resource_status()
              if r.get("up")
              and (modality is None or modality in (r.get("modalities") or ["text"]))]
        return up[0] if up else None

    def resource_release(self, *_: Any) -> None:  # contract no-op
        return None

    def llm_chat(self, prompt: str, *,
                 images: list[str | os.PathLike] | None = None,
                 modality: str | None = None,
                 model: str | None = None,
                 temperature: float = 0.0,
                 max_tokens: int = 2048) -> str:
        """One completion through the broker. ``images`` upgrades the
        prompt to a multimodal content list (text + image parts) — the
        same OpenAI shape the provider wire uses, so any resource that
        serves ``image_in`` answers it; the modality routes the acquire."""

        content: Any = prompt
        if images:
            parts: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
            parts += [_image_part(img) for img in images]
            content = parts
        body: dict[str, Any] = {
            "messages": [{"role": "user", "content": content}],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if self.resource:
            body["name"] = self.resource
        if modality:
            body["modality"] = modality
        if model:
            body["model"] = model
        card = self._request("/v1/chat", body)
        return card["content"]

    def dispatch(self, task: dict[str, Any], *,
                 modality: str | None = None,
                 model: str | None = None,
                 max_tokens: int = 2048) -> Any:
        """Run ONE complex task on the fleet and hand back its result.

        A task is a plain dict (it IS the contract)::

            {"instructions": str,          # what to do
             "inputs": {...},              # structured material (JSON)
             "images": [paths...],         # optional, image_in
             "expects": "json" | "text"}   # default "text"

        ``expects: "json"`` demands a strict JSON document back — the
        deterministic core of the personality system parses and
        validates it here, so no downstream code ever trusts a raw
        model string. A malformed document is :class:`MalformedDocument`
        (named), never a guess.
        """

        if not isinstance(task, dict) or not task.get("instructions"):
            raise DispatchError("a task needs 'instructions'")
        expects = task.get("expects", "text")
        prompt = task["instructions"]
        if task.get("inputs"):
            prompt += "\n\nINPUTS (JSON):\n" + json.dumps(task["inputs"], sort_keys=True)
        if expects == "json":
            prompt += ("\n\nRespond with ONLY a JSON document — no prose, "
                       "no code fences.")
        raw = self.llm_chat(prompt,
                            images=task.get("images") or None,
                            modality=modality,
                            model=model,
                            max_tokens=max_tokens)
        if expects != "json":
            return raw
        try:
            return _parse_document(raw)
        except json.JSONDecodeError as e:
            raise MalformedDocument(
                f"task expected a JSON document; the model answered: {raw[:200]!r}") from e


def _parse_document(raw: str) -> Any:
    """Parse a strict JSON document, tolerating ONE common model habit:
    wrapping it in a code fence. Fence-stripping is a deterministic,
    reversible normalization — if the result is not a document, the
    named error still fires (validate before trusting, never a guess)."""

    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        s = raw.strip()
        if s.startswith("```"):
            s = s.split("\n", 1)[1] if "\n" in s else ""
            if s.rstrip().endswith("```"):
                s = s.rstrip()[:-3]
            return json.loads(s)
        raise
