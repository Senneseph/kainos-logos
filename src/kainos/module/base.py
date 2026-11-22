"""Module base (ADR-0020) — what a module is, and what it may touch.

A *module* is a :class:`Manifest` (its declared identity; P11) bound to a
:class:`Module` object that knows exactly three verbs:

* ``initialize(board)`` — seed the module's own board at install time;
* ``provide(capability, payload, board)`` — answer one advertised capability;
* ``ingest(kind, doc_id, doc_text, board)`` — fold one declared document kind
  into the module's board.

The :class:`Board` is the module's ENTIRE WORLD: its private codex store
(ADR-0020 D1). A module never receives a reference to any other module's
store; isolation is structural, not conventional. The host enforces, the
module declares (P11): the Board rejects bare edges (provenance is
mandatory, ADR-0008) and cross-board writes (a source URI outside the
module's own ``module://...`` identity), and the Space caps untrusted
ingests and out-of-capability responses.

A *capability gap* (``CapabilityGap``) is a first-class outcome, never a
silent failure or a hallucinated fallback (P11 / ADR-0011): it names the
missing thing so the space can report it as such.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, ClassVar

from kainos.codex.memory import InMemoryCodexStore
from kainos.codex.models import Assertion, EpistemicState
from kainos.codex.store import CodexStore

from .manifest import Manifest

__all__ = [
    "Board",
    "CapabilityGap",
    "Module",
    "SpaceViolation",
]


class SpaceViolation(RuntimeError):
    """A host-side enforcement failure (bare edge, cross-board write,
    out-of-capability response, install conflict). The Space records the
    violation in its ledger BEFORE raising (P9: inspectable)."""


class CapabilityGap(RuntimeError):
    """A named capability gap (P11): the honest answer is "I cannot, here is
    the name of what is missing" — never a guessed or blended result."""


@dataclass(frozen=True)
class _BoardIdentity:
    module_id: str
    version: str
    uri: str

    @classmethod
    def from_manifest(cls, m: Manifest) -> _BoardIdentity:
        return cls(module_id=m.module_id, version=m.version, uri=m.uri)


class Board:
    """A module's private codex — its entire world (ADR-0020 D1).

    Enforcement lives HERE (host side, not module side): every assertion
    added must carry mandatory provenance whose source URI is inside this
    module's own ``module://{module_id}/{version}/`` identity, so a module —
    honest or misbehaving — cannot reach another board or store a bare edge.
    """

    def __init__(self, store: InMemoryCodexStore, manifest: Manifest) -> None:
        self._store = store
        self._identity = _BoardIdentity.from_manifest(manifest)
        self._prefix = self._identity.uri + "/"

    @property
    def store(self) -> CodexStore:
        return self._store

    def uri(self) -> str:
        return self._identity.uri

    def _check(self, a: Assertion) -> None:
        prov = a.provenance
        if prov is None or prov.source is None:
            raise SpaceViolation(
                f"bare edge at module board {self._identity.module_id!r} "
                "(provenance is mandatory — ADR-0008 / invariant #1)"
            )
        if not prov.source.uri.startswith(self._prefix):
            raise SpaceViolation(
                f"cross-board write by {self._identity.module_id!r}: "
                f"source {prov.source.uri!r} is outside {self._prefix!r}"
            )

    def add(self, a: Assertion) -> str:
        self._check(a)
        return self._store.add(a)

    def get(self, assertion_id: str) -> Assertion:
        return self._store.get(assertion_id)

    def query(self, **kw: Any) -> list[Assertion]:
        return self._store.query(**kw)

    def update_status(
        self, assertion_id: str, status: EpistemicState, evidence: list[str] | None = None
    ) -> None:
        self._store.update_status(assertion_id, status, evidence)

    def ids(self) -> list[str]:
        return sorted(a.id for a in self._store.query())



class Module(ABC):
    """A module: a manifest plus the three verbs (see module docstring).

    Subclasses set the class attribute :attr:`manifest`. The Space calls
    ``initialize`` exactly once at install; ``provide``/``ingest`` are
    routed through the Space only (consent + capability scope).
    """

    manifest: ClassVar[Manifest]

    @abstractmethod
    def initialize(self, board: Board) -> None:
        """Seed the module's own board. Runs once, at install, inside the
        host's provenance enforcement."""

    def provide(self, capability: str, payload: dict[str, Any], board: Board) -> list[Assertion]:
        """Answer one advertised capability; return the response assertions.

        Responses must carry the capability's declared relation (host
        enforced). Raising :class:`CapabilityGap` is the first-class "I
        cannot" answer (P11).
        """
        raise CapabilityGap(
            f"capability {capability!r} is not implemented by {self.manifest.module_id!r}"
        )

    def ingest(
        self, kind: str, doc_id: str, doc_text: str, board: Board
    ) -> list[str]:
        """Fold one declared document kind into the board; return the assertion
        ids created. Untrusted kinds are host-capped to ``candidate`` after
        the module returns (P1, ADR-0020 D3)."""
        raise CapabilityGap(
            f"ingest kind {kind!r} is not implemented by {self.manifest.module_id!r}"
        )

