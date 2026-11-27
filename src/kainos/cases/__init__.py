"""kainos.cases — the case-workflow layer (L5 "case brain", ADR-0033).

A matter ties one legal question to its owner, jurisdiction,
provenance-tiered evidence (T1 statute-span / T2 web-source / T3
model-note — T3 may inform, may not lead), the codex's answers (thin
over leddom.reason.consult), the owner's decisions, and its
deadlines as first-class facts. Local-only SQLite ledger; no wall
clock; deterministic.
"""
from .module import CASES_MODULE_ID, CasesModule
from .store import (
    TIER_FOR_KIND,
    CasesError,
    CasesStore,
    matter_id,
)

__all__ = [
    "CASES_MODULE_ID",
    "TIER_FOR_KIND",
    "CasesError",
    "CasesModule",
    "CasesStore",
    "matter_id",
]
