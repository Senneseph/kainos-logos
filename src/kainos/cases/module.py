"""CasesModule — matters, tiered evidence, owner decisions (ADR-0033).

Design rules the gates enforce:

* A **matter** ties a legal question to its owner, jurisdiction,
  provenance-tiered evidence, the codex's answers, the owner's
  decisions, and its deadlines — the L5 "case brain" legal-doom
  planned but never built, as a kainos/module/1 module.
* **Tier is a field, enforced at the boundary**: evidence kinds
  ``statute-span`` (T1, pinned codex text), ``web-source`` (T2,
  fetched + cited + cached), ``model-note`` (T3, untrusted — may
  inform, may not lead). A T3-only matter cannot produce a leading
  citation: the check runs on every answer and every report, and the
  failure is a named refusal, not a silent demotion.
* **ONE HOME for "what does the codex say"**: ``answer`` and
  ``deadlines`` are thin adapters over ``leddom.reason.consult`` —
  the same function the leddom PWA and the legal module call. The
  cases module stores and tier-checks; leddom reasons.
* **No wall clock**: every recorded date is the caller's ``as_of``.
  Twin-run determinism is a bench axis, not an aspiration.
* **The decision is the HITL point**: the owner's call lands as a
  provenanced ledger fact; the module never decides for the owner.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, ClassVar

from kainos.codex.models import (
    Assertion,
    Context,
    EpistemicState,
    Provenance,
    Source,
    TermRef,
)
from kainos.module.base import Board, CapabilityGap, Module
from kainos.module.manifest import Manifest

from .store import TIER_FOR_KIND, CasesStore

CASES_MODULE_ID = "cases"
DEFAULT_DB = Path("data/cases.sqlite")


def _as_of(payload: dict) -> str:
    v = payload.get("as_of")
    if not v or not isinstance(v, str):
        raise CapabilityGap(
            "cases: as_of (an ISO date) is required — the module keeps "
            "no wall clock of its own")
    return v


class CasesModule(Module):
    """Matter state + tiered provenance, with leddom as the reasoner."""

    manifest: ClassVar[Manifest] = Manifest.from_dict({
        "schema": "kainos/module/1",
        "module_id": "cases",
        "version": "1.0.0",
        "title": "Case matters (L5 case brain)",
        "description": (
            "The case-workflow layer legal-doom planned as L5: a matter "
            "is one legal question with an owner, a jurisdiction, "
            "provenance-tiered evidence (T1 statute-span / T2 "
            "web-source / T3 model-note — T3 may inform, may not "
            "lead), codex answers (thin over leddom.reason.consult), "
            "the owner's decisions (the HITL point), and first-class "
            "deadline facts. Local-only SQLite ledger; no wall clock; "
            "deterministic."
        ),
        "board": {"prefix": "cases"},
        "ingests": [
            {"kind": "statute-span", "trust": "trusted",
             "description": "T1: a span-locked slice of the pinned codex "
                            "(leddom) — verbatim, hash-pinned, the "
                            "leading class."},
            {"kind": "web-source", "trust": "trusted",
             "description": "T2: a fetched + cited + cached web source — "
                            "trusted for leading with its citation "
                            "attached."},
            {"kind": "model-note", "trust": "untrusted",
             "description": "T3: a model note (host-capped to "
                            "candidate) — may inform, may not lead: a "
                            "T3-only matter cannot produce a leading "
                            "citation (the standing provenance rule, "
                            "enforced at the module boundary)."},
        ],
        "capabilities": [
            {"name": "open_matter", "relation": "matter_opened",
             "description": "Payload {title, jurisdiction, owner, "
                            "question, as_of}; open (or return the "
                            "existing) matter. Idempotent by title "
                            "slug."},
            {"name": "add_evidence", "relation": "evidence_logged",
             "description": "Payload {matter, kind, source, quote?, "
                            "note?, as_of} with optional cross-check "
                            "{tier}; kind determines the tier "
                            "(statute-span=T1, web-source=T2, "
                            "model-note=T3); a mismatched tier is "
                            "refused at the boundary."},
            {"name": "answer", "relation": "matter_answered",
             "description": "Payload {matter, facts[], as_of, "
                            "fee_specs?}; run leddom.reason.consult "
                            "on the facts and record the answer. "
                            "Leading citations = the codex's own "
                            "(T1 by construction); T3 evidence is "
                            "reported as informing only. A T3-only "
                            "matter with no codex findings is refused "
                            "with a named gap, never answered from "
                            "T3."},
            {"name": "deadlines", "relation": "deadline_listed",
             "description": "Payload {matter, facts?, as_of}; the "
                            "matter's deadline rows plus the codex's "
                            "SOL-family oracles (sol_deadline, "
                            "contract_sol, ucc_filing_lapse, "
                            "fha_deadline) computed from the facts — "
                            "each computed deadline is recorded as a "
                            "row (idempotent) and is a first-class "
                            "fact the agenda module can alert on."},
            {"name": "decision", "relation": "decision_recorded",
             "description": "Payload {matter, choice, rationale?, "
                            "as_of}; the owner's call, recorded as a "
                            "provenanced ledger fact (the HITL point; "
                            "re-decision is a new fact — the ledger "
                            "keeps both)."},
            {"name": "matter_report", "relation": "matter_state",
             "description": "Payload {matter}; the full matter state: "
                            "evidence grouped by tier, answers with "
                            "their leading/informing split, decisions, "
                            "deadlines, open questions — plus the "
                            "tier_check verdict."},
            {"name": "open_question", "relation": "question_opened",
             "description": "Payload {matter, question, owner, due?, "
                            "as_of}; an open question with an owner "
                            "and due state (the memo pattern, as a "
                            "first-class fact)."},
            {"name": "matters", "relation": "matter_list",
             "description": "Payload {}; the ledger's matters."},
        ],
        "provenance": {"author": "senneseph", "license": "MIT"},
    })

    def __init__(self, db: str | Path | None = None,
                 pin: dict | None = None) -> None:
        self._db_path = Path(db) if db else DEFAULT_DB
        self._store: CasesStore | None = None
        # The pin is stamped when it resolves; None = codex-dependent
        # capabilities surface a named precondition (the P3.01 pattern).
        self._pin: dict | None = pin
        if pin is None:
            try:
                from kainos.legal.artifacts import resolve_pin
                self._pin = resolve_pin()
            except Exception:  # noqa: BLE001 - named gap, not a crash
                self._pin = None

    # -- plumbing --------------------------------------------------------
    def _store_handle(self) -> CasesStore:
        if self._store is None:
            self._store = CasesStore(self._db_path)
        return self._store

    def _tier_check(self, mid: str) -> dict[str, Any]:
        """The standing rule, machine-checked (ADR-0033)."""
        ev = self._store_handle().evidence(mid)
        t3 = [e for e in ev if e["tier"] == "T3"]
        trusted = [e for e in ev if e["tier"] in ("T1", "T2")]
        if not t3:
            return {"holds": True,
                    "note": "no T3 evidence — nothing to gate"}
        if trusted:
            return {
                "holds": True,
                "note": "T3 evidence is present but cannot lead; the "
                        "trusted (T1/T2) evidence carries the weight",
                "informing_only": [e["source"] for e in t3],
            }
        return {
            "holds": False,
            "note": "T3-only matter: model notes may inform, may not "
                    "lead — no trusted evidence exists to lead with",
            "informing_only": [e["source"] for e in t3],
        }

    def initialize(self, board: Board) -> None:
        if not self._pin:
            return
        board.add(
            Assertion(
                id="cases-pin",
                subject=TermRef(id="cases"),
                relation=TermRef(id="codex_pinned"),
                object=TermRef(id=f"codex:{self._pin['id']}"),
                status=EpistemicState.established,
                context=Context(data=dict(self._pin)),
                provenance=Provenance(
                    source=Source(uri=board.uri() + "/pin"),
                    observer="cases-adapter",
                ),
            )
        )

    def provide(self, capability: str, payload: dict[str, Any],
                board: Board) -> list[Assertion]:
        cap = self.manifest.capability(capability)
        if cap is None:
            raise CapabilityGap(
                f"cases: capability {capability!r} not declared")
        data = self._dispatch(capability, payload)
        return [self._respond(cap, board, data)]

    def _dispatch(self, capability: str, payload: dict) -> dict:
        if capability == "matters":
            return {"matters": self._store_handle().list_matters()}
        if capability == "open_matter":
            return self._open_matter(payload)
        if capability == "add_evidence":
            return self._add_evidence(payload)
        if capability == "answer":
            return self._answer(payload)
        if capability == "deadlines":
            return self._deadlines(payload)
        if capability == "decision":
            return self._decision(payload)
        if capability == "matter_report":
            return self._report(payload)
        if capability == "open_question":
            return self._open_question(payload)
        raise CapabilityGap(f"cases: unhandled capability {capability!r}")

    # -- capability bodies ------------------------------------------------
    def _open_matter(self, payload: dict) -> dict:
        for field in ("title", "jurisdiction", "owner", "question"):
            if not payload.get(field):
                raise CapabilityGap(f"cases: open_matter needs {field!r}")
        now = _as_of(payload)
        m = self._store_handle().open_matter(
            str(payload["title"]), str(payload["jurisdiction"]),
            str(payload["owner"]), str(payload["question"]), now)
        return {"matter": m}

    def _add_evidence(self, payload: dict) -> dict:
        mid = payload.get("matter")
        if not mid:
            raise CapabilityGap("cases: add_evidence needs 'matter'")
        kind = payload.get("kind")
        if kind not in TIER_FOR_KIND:
            raise CapabilityGap(
                "cases: add_evidence needs a kind (statute-span / "
                "web-source / model-note)")
        tier = payload.get("tier")
        if tier is not None and tier != TIER_FOR_KIND[kind]:
            raise CapabilityGap(
                f"cases: evidence kind {kind!r} is {TIER_FOR_KIND[kind]}, "
                f"not {tier!r} — the tier is enforced, not coerced")
        source = payload.get("source")
        if not source:
            raise CapabilityGap("cases: add_evidence needs 'source'")
        now = _as_of(payload)
        e = self._store_handle().add_evidence(
            mid, kind, str(source),
            payload.get("quote"), payload.get("note"), now)
        return {"evidence": e}

    def _consult(self, payload: dict) -> dict:
        """The thin adapter over the single answer home (ADR-0029)."""
        if not self._pin:
            raise CapabilityGap(
                "cases: the codex pin is unresolved (set LEGAL_DOOM_HOME "
                "and build the store) — no answer without the codex")
        facts_raw = payload.get("facts") or []
        if not facts_raw:
            raise CapabilityGap(
                "cases: answer needs facts[] — the codex answers from "
                "facts, not from vibes")
        from kainos.legal.artifacts import LegalPrecondition, open_store
        try:
            store = open_store(self._pin)  # also makes leddom importable
        except LegalPrecondition as e:
            raise CapabilityGap(f"cases: {e}")
        try:
            from leddom.reason import (  # type: ignore[import-not-found]
                CaseFact,
                consult,
            )
        except ImportError as e:
            raise CapabilityGap(
                f"cases: leddom is not importable from this interpreter "
                f"({e}); set up the legal-doom checkout")
        return consult(
            store, [CaseFact(**f) for f in facts_raw],
            fee_specs=payload.get("fee_specs") or [],
            as_of=payload.get("as_of"))

    @staticmethod
    def _codex_citations(out: dict) -> list[str]:
        """Every citation the codex produced — T1 by construction."""
        cites: list[str] = []
        for f in out.get("findings", []):
            c = f.get("citation") if isinstance(f, dict) else \
                getattr(f, "citation", None)
            if c:
                cites.append(c)
            for cit in (f.get("case_notes") if isinstance(f, dict)
                        else getattr(f, "case_notes", None)) or []:
                cites.append(str(cit))
        for oracle in (out.get("oracles") or {}).values():
            if not isinstance(oracle, dict):
                continue
            for cit in oracle.get("cited", []):
                if isinstance(cit, dict) and cit.get("citation"):
                    cites.append(cit["citation"])
                else:
                    cites.append(str(cit))
        # de-dup, stable order
        return sorted(set(cites))

    def _answer(self, payload: dict) -> dict:
        mid = payload.get("matter")
        if not mid:
            raise CapabilityGap("cases: answer needs 'matter'")
        now = _as_of(payload)
        store = self._store_handle()
        check = self._tier_check(mid)
        out = self._consult(payload)
        leading = self._codex_citations(out)
        t3 = [e["source"] for e in store.evidence(mid) if e["tier"] == "T3"]
        # The gate: T3 may inform, may not lead. A T3-only matter whose
        # codex produced no citations is refused with a named gap — the
        # answer is recorded as a refusal, not a guess.
        if not check["holds"] and not leading:
            refusal = {
                "status": "refused",
                "reason": "no_trusted_basis",
                "tier_check": check,
                "note": "the codex found nothing to cite and the "
                        "matter's only evidence is T3 (model notes) — "
                        "T3 may inform, may not lead",
            }
            row = store.record_answer(mid, now, refusal, [], t3, now)
            return {"answer": row, "tier_check": check}
        row = store.record_answer(mid, now, {
            "status": "answered",
            "findings_count": len(out.get("findings", [])),
            "conflicts": out.get("conflicts", []),
            "oracles": out.get("oracles", {}),
            "markdown": out.get("markdown", ""),
        }, leading, t3, now)
        return {"answer": row, "consult": out, "tier_check": check,
                "pin": self._pin}

    def _deadlines(self, payload: dict) -> dict:
        mid = payload.get("matter")
        if not mid:
            raise CapabilityGap("cases: deadlines needs 'matter'")
        now = _as_of(payload)
        store = self._store_handle()
        rows = store.deadlines(mid)
        computed: list[dict[str, Any]] = []
        out = self._consult(payload) if payload.get("facts") else None
        if out:
            sol_keys = ("sol_deadline", "contract_sol", "ucc_filing_lapse",
                        "fha_deadline")
            for key in sol_keys:
                oracle = (out.get("oracles") or {}).get(key)
                if not isinstance(oracle, dict) or oracle.get("status") != "ok":
                    continue
                value = oracle.get("value") or {}
                due = value.get("deadline")
                if not due:
                    continue
                cites = [str(c.get("citation")) for c in oracle.get("cited", [])
                         if isinstance(c, dict) and c.get("citation")]
                basis = "codex:" + ",".join(cites) if cites else "codex:"
                # idempotent by (label, due, basis)
                if any(r["label"] == key and r["due"] == due
                       and r["basis"] == basis for r in rows):
                    continue
                row = store.add_deadline(mid, key, str(due), basis, now)
                rows.append(row)
                computed.append({"row": row, "oracle": oracle})
        return {"deadlines": rows, "computed": computed,
                "pin": self._pin}

    def _decision(self, payload: dict) -> dict:
        mid = payload.get("matter")
        choice = payload.get("choice")
        if not mid or not choice:
            raise CapabilityGap(
                "cases: decision needs {matter, choice}")
        now = _as_of(payload)
        d = self._store_handle().record_decision(
            mid, str(choice), payload.get("rationale"), now)
        return {"decision": d}

    def _report(self, payload: dict) -> dict:
        mid = payload.get("matter")
        if not mid:
            raise CapabilityGap("cases: matter_report needs 'matter'")
        rep = self._store_handle().report(mid)
        rep["tier_check"] = self._tier_check(mid)
        return rep

    def _open_question(self, payload: dict) -> dict:
        mid = payload.get("matter")
        q = payload.get("question")
        owner = payload.get("owner")
        if not mid or not q or not owner:
            raise CapabilityGap(
                "cases: open_question needs {matter, question, owner}")
        now = _as_of(payload)
        row = self._store_handle().add_open_question(
            mid, str(q), str(owner), payload.get("due"), now)
        return {"open_question": row}

    def _respond(self, cap, board: Board, data: dict) -> Assertion:
        body = hashlib.sha256(
            json.dumps(data, sort_keys=True, default=str)
            .encode("utf-8")).hexdigest()[:12]
        return Assertion(
            id=f"cases-{cap.name}-{body}",
            subject=TermRef(id="cases"),
            relation=TermRef(id=cap.relation),
            object=TermRef(id=f"{cap.relation}:{body}"),
            status=EpistemicState.candidate,
            context=Context(data=data),
            provenance=Provenance(
                source=Source(uri=board.uri() + f"/ops/{cap.name}"),
                observer="cases-adapter",
            ),
        )
