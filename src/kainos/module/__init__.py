"""Kainos module platform foundation (ADR-0020).

Modules are self-describing units (a :class:`Manifest` + the three verbs
``initialize``/``provide``/``ingest``) with a PRIVATE board each; a
:class:`Space` is the only router between boards — consent-mediated,
capability-scoped, ledger-logged, reversible, deterministic.

This foundation is intentionally LLM-free: the language organ (P2) attaches
AS A HOST SERVICE above the Space interface later and is not a
prerequisite. The reference modules in :mod:`kainos.module.toys` are the
contract's test fixtures.
"""

from .base import Board, CapabilityGap, Module, SpaceViolation
from .manifest import (
    SCHEMA_ID,
    Capability,
    IngestDecl,
    Manifest,
    ManifestError,
    canonical_json,
)
from .space import (
    CapabilityGapResult,
    IngestNotDeclaredError,
    Interaction,
    Space,
)
from .toys import FrenchieModule, GeoModule, LedgerModule

__all__ = [
    "SCHEMA_ID",
    "Board",
    "Capability",
    "CapabilityGap",
    "CapabilityGapResult",
    "FrenchieModule",
    "GeoModule",
    "IngestDecl",
    "IngestNotDeclaredError",
    "Interaction",
    "LedgerModule",
    "Manifest",
    "ManifestError",
    "Module",
    "Space",
    "SpaceViolation",
    "canonical_json",
]
