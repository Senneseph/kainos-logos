"""Module manifest (kainos/module/1) — declared capabilities, not implied (P11).

A :class:`Manifest` is a module's self-description and the ONLY declaration
surface a :class:`~kainos.module.space.Space` consults before routing anything
(ADR-0020). It carries:

* identity — ``module_id`` + ``version`` (the module URI), plus a content
  digest that is the FULL identity used for idempotent install (ADR-0020 D1);
* the board namespace declaration (informational — isolation is structural);
* the advertised capabilities, each naming the EXACT relation ids its
  responses may carry (the host enforces the scope; P11);
* the document kinds the module ingests and the trust class of each
  (``untrusted`` ingests are host-capped to ``candidate``; P1);
* the module's own provenance (P1: no bare edges — a module without declared
  origin is a bare edge).

Contract: ``specs/module_manifest.schema.json`` (``kainos/module/1``) is the
structural mirror of these classes; the JSON schema is the wire contract, the
dataclasses are the implementation source of truth. ``from_dict`` validates
against the schema on every call (the boundary discipline of ADR-0008). Any
field change is *breaking*: schema version bump + ADR.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from typing import Any

from jsonschema import (  # type: ignore[import-untyped]  # no py.typed shipped; stubs would need a lockfile pin (IR-codec pattern)
    Draft7Validator,
)

__all__ = [
    "SCHEMA_ID",
    "Capability",
    "IngestDecl",
    "Manifest",
    "ManifestError",
]

SCHEMA_ID = "kainos/module/1"


class ManifestError(ValueError):
    """A manifest failed the kainos/module/1 contract. Message carries the JSON path."""

    def __init__(self, path: str, message: str) -> None:
        super().__init__(f"{path}: {message}")


@lru_cache(maxsize=1)
def _schema() -> dict[str, Any]:
    ref = resources.files("kainos.module").joinpath("_schemas/module_manifest.schema.json")
    return json.loads(ref.read_text(encoding="utf-8"))


def _validate(d: dict[str, Any]) -> None:
    errors = sorted(Draft7Validator(_schema()).iter_errors(d), key=lambda e: list(e.absolute_path))
    for error in errors:
        path = "/".join(map(str, error.absolute_path))
        raise ManifestError(path or "/", error.message) from None


@dataclass(frozen=True)
class Capability:
    """One advertised, routable function of a module (P11)."""

    name: str
    relation: str
    description: str


@dataclass(frozen=True)
class IngestDecl:
    """One document kind a module accepts, with its trust class."""

    kind: str
    trust: str  # "trusted" | "untrusted"
    description: str


@dataclass(frozen=True)
class Manifest:
    """The validated module self-description (see module docstring)."""

    module_id: str
    version: str
    title: str
    description: str
    board_prefix: str
    capabilities: tuple[Capability, ...]
    ingests: tuple[IngestDecl, ...]
    author: str
    license: str

    # -- lookup ----------------------------------------------------------

    def capability(self, name: str) -> Capability | None:
        for c in self.capabilities:
            if c.name == name:
                return c
        return None

    def ingest(self, kind: str) -> IngestDecl | None:
        for i in self.ingests:
            if i.kind == kind:
                return i
        return None

    # -- identity ---------------------------------------------------------

    @property
    def uri(self) -> str:
        """The module URI: ``module://{module_id}/{version}``."""
        return f"module://{self.module_id}/{self.version}"

    def digest(self) -> str:
        """SHA-256 over the canonical manifest JSON — the full install identity."""
        return hashlib.sha256(canonical_json(self.to_dict()).encode("utf-8")).hexdigest()

    # -- wire form ---------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA_ID,
            "module_id": self.module_id,
            "version": self.version,
            "title": self.title,
            "description": self.description,
            "board": {"prefix": self.board_prefix},
            "capabilities": [
                {"name": c.name, "relation": c.relation, "description": c.description}
                for c in self.capabilities
            ],
            "ingests": [
                {"kind": i.kind, "trust": i.trust, "description": i.description} for i in self.ingests
            ],
            "provenance": {"author": self.author, "license": self.license},
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Manifest:
        if not isinstance(d, dict):
            raise ManifestError("/", "manifest must be a JSON object")
        if d.get("schema") != SCHEMA_ID:
            raise ManifestError("/schema", f"unknown or missing schema id; expected {SCHEMA_ID}")
        _validate(d)
        names: set[str] = set()
        for cap in d["capabilities"]:
            if cap["name"] in names:
                raise ManifestError(f"/capabilities/name={cap['name']}", "duplicate capability name")
            names.add(cap["name"])
        kinds: set[str] = set()
        for ing in d["ingests"]:
            if ing["kind"] in kinds:
                raise ManifestError(f"/ingests/kind={ing['kind']}", "duplicate ingest kind")
            kinds.add(ing["kind"])
        return cls(
            module_id=d["module_id"],
            version=d["version"],
            title=d["title"],
            description=d["description"],
            board_prefix=d["board"]["prefix"],
            capabilities=tuple(
                Capability(name=c["name"], relation=c["relation"], description=c["description"])
                for c in d["capabilities"]
            ),
            ingests=tuple(
                IngestDecl(kind=i["kind"], trust=i["trust"], description=i["description"])
                for i in d["ingests"]
            ),
            author=d["provenance"]["author"],
            license=d["provenance"]["license"],
        )


def canonical_json(d: Any) -> str:
    """Deterministic byte form: sorted keys, no whitespace (digest identity)."""
    return json.dumps(d, sort_keys=True, separators=(",", ":"))
