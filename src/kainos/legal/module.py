"""LegalDoomModule — the module surface over legal-doom (ADR-0029).

Design rules the gates enforce:

* ONE HOME for "what does the codex say": every answer flows through
  ``leddom.reason.consult`` (the same function the leddom PWA API
  handler calls). The adapter cannot drift from the web surface.
* NO LAW IS RE-IMPLEMENTED here. This module declares capabilities and
  translates payloads; leddom does the reasoning. A capability that
  leddom cannot answer is a *named* :class:`CapabilityGap`, never a
  guess.
* LOCAL + READ-ONLY by default: the module opens the codex store
  ``readonly=`` where the driver allows it and writes nothing. The
  contract *ingest* lane (loading a private document) is a declared
  capability, but it writes only into the same local store — private
  documents never leave the machine (the legal-doom red line).
* DETERMINISTIC: no RNG, no wall clock inside a reasoning path
  (deadlines are computed from *given* dates, as_of is explicit).
* PROVENANCE on everything: the pin record (leddom commit + store
  identity) is stamped at install and rides every response.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import ModuleType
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

from .artifacts import LegalPrecondition, leddom_section, open_store, resolve_pin

LEGAL_MODULE_ID = "legal"


class LegalDoomModule(Module):
    """The legal-doom codex, exposed as declared capabilities."""

    manifest: ClassVar[Manifest] = Manifest.from_dict({
        "schema": "kainos/module/1",
        "module_id": "legal",
        "version": "1.0.0",
        "title": "Legal codex (legal-doom adapter)",
        "description": (
            "Thin adapter over the legal-doom deterministic codex (TN/FL "
            "statute span-locks, UCC/contract verticals, private-document "
            "lane). The module declares capabilities; leddom.reason.consult "
            "is the single home for every answer. Local-only: the codex "
            "store is a local SQLite file, private documents never leave "
            "the machine, and every finding carries its span-locked "
            "citation."
        ),
        "board": {"prefix": "legal"},
        "capabilities": [
            # ── reasoning surface (read-only over the codex) ──
            {"name": "ask", "relation": "legal_answer",
             "description": "Payload {facts[], fee_specs?} or "
                            "{vertical, answers, fee_specs?}, plus optional "
                            "{mode: general|counsel|forum} and {as_of}: run "
                            "the deterministic wizard/answer and return cited "
                            "findings + oracles + the renderer memo. A mode "
                            "adds the leddom.modes brief (a presentation "
                            "layer — the law layer is identical in every "
                            "mode). Local-only, span-locked, no network."},
            {"name": "citations", "relation": "legal_citings",
             "description": "Payload {section}; fetch one pinned statute "
                            "section verbatim (text + provenance) — a "
                            "human-checkable quote."},
            {"name": "verticals", "relation": "vertical_list",
             "description": "Payload {}; the list of wizard verticals the "
                            "codex can answer."},
            {"name": "coverage", "relation": "coverage_status",
             "description": "Payload {jurisdiction?}; the coverage gate — "
                            "which pinned releases are COMPLETE for the "
                            "jurisdiction(s) (honesty: the module reports "
                            "gaps instead of pretending completeness)."},
            # ── private-document lane (local write, never leaves) ──
            {"name": "ingest_contract", "relation": "contract_ingested",
             "description": "Payload {name, content, title?}; load a "
                            "PRIVATE contract into the local docstore "
                            "(untrusted input — lands as a local L0 "
                            "source only; the file stays on this machine). "
                            "Declared trust class: untrusted ingest."},
            {"name": "contract_terms", "relation": "contract_terms",
             "description": "Payload {doc}; the span-locked obligations "
                            "extracted from a loaded contract (quote "
                            "verbatim per term, kind + section)."},
            {"name": "contract_deadlines", "relation": "contract_deadline",
             "description": "Payload {doc, dates}; actionable deadlines "
                            "computed deterministically from the contract "
                            "terms + GIVEN dates (no wall clock)."},
            # ── case-law layer (pinned opinions; token-gated ingest) ──
            {"name": "case_search", "relation": "case_hits",
             "description": "Payload {query, limit?}; offline FTS over the "
                            "pinned opinion sections (jurisdiction "
                            "'caselaw'). Hits carry citation + verbatim "
                            "snippet. 0 hits is an honest answer."},
            {"name": "case_cite", "relation": "case_quote",
             "description": "Payload {citation, quote?}; one pinned "
                            "opinion verbatim (+ sha256); with quote, "
                            "the span-locked proof (the citation redline "
                            "extends to case law)."},
            # ── modes of operation (ADR-0030; read-only, pure) ──
            {"name": "modes", "relation": "mode_registry",
             "description": "Payload {}; the three operation modes (general "
                            "inquiry / law office / courtroom-meeting) with "
                            "their quick features, in stable order. The "
                            "registry the host UI renders from — the host "
                            "never re-presents law itself."},
            {"name": "compare", "relation": "section_compare",
             "description": "Payload {a, b}; courtroom quick feature — two "
                            "citations or section ids, both returned full "
                            "verbatim with body sha256 + version (what you "
                            "quote is what's there)."},
        ],
        "ingests": [
            # the document lane is a declared ingest kind too (Space can
            # route untrusted contract prose to it); trust class says
            # untrusted -> candidate cap on any cross-module surface.
            {"kind": "contract", "trust": "untrusted",
             "description": "A private contract document (text)."},
        ],
        "provenance": {"author": "leddom", "license": "MIT"},
    })

    # ── the local artifacts ─────────────────────────────────────────────
    def __init__(self, leddom: ModuleType | None = None,
                 pin: dict | None = None) -> None:
        super().__init__()
        # leddom is injected (or resolved from the env) so tests and the
        # bench control exactly which codex they reason over.
        self._leddom = leddom
        self._pin: dict[str, Any]
        if pin is not None:
            self._pin = pin
        else:
            try:
                self._pin = resolve_pin()
            except LegalPrecondition as e:
                # construction never crashes the host: the named gap comes
                # out of provide() instead
                self._pin = {"unresolved": str(e)}
        self._store = None  # opened lazily, cached per module instance

    def _guard(self):
        """The pin is a precondition, not a convention."""
        if not isinstance(self._pin, dict) or "home" not in self._pin:
            reason = self._pin.get("unresolved", "codex pin unresolved") \
                if isinstance(self._pin, dict) else "codex pin unresolved"
            raise CapabilityGap(
                f"legal: cannot reason without the codex — {reason} "
                f"(set LEGAL_DOOM_HOME)")

    # -- artifact access ----------------------------------------------------
    def _le(self) -> ModuleType:
        if self._leddom is None:
            from .artifacts import _ensure_importable

            _ensure_importable(Path(self._pin["home"]))
            try:
                import leddom  # type: ignore[import-not-found]
            except ImportError as e:
                raise CapabilityGap(
                    "legal: leddom is not importable from this "
                    f"interpreter ({e}); set up the legal-doom checkout "
                    "(see docs/deploy.md 'developing it')")
            self._leddom = leddom
        return self._leddom

    def _store_handle(self):
        if self._store is None:
            try:
                self._store = open_store(self._pin)
            except LegalPrecondition as e:
                raise CapabilityGap(f"legal: {e}")
        return self._store

    # -- the platform verbs -------------------------------------------------
    def initialize(self, board: Board) -> None:
        # Stamp the pin (provenance) as an established fact on our board —
        # only when it resolved; an unresolved pin is refused at provide().
        if not isinstance(self._pin, dict) or "id" not in self._pin:
            return
        board.add(
            Assertion(
                id="legal-pin",
                subject=TermRef(id="legal"),
                relation=TermRef(id="codex_pinned"),
                object=TermRef(id=f"codex:{self._pin['id']}"),
                status=EpistemicState.established,
                context=Context(data=dict(self._pin)),
                provenance=Provenance(
                    source=Source(uri=board.uri() + "/pin"),
                    observer="legal-adapter",
                ),
            )
        )

    def provide(self, capability: str, payload: dict[str, Any],
                board: Board) -> list[Assertion]:
        self._guard()
        cap = self.manifest.capability(capability)
        if cap is None:
            raise CapabilityGap(
                f"legal: capability {capability!r} not declared")
        data = self._dispatch(capability, payload)
        return [self._respond(cap, board, data)]

    # -- capability bodies (translation only; leddom reasons) --------------
    def _dispatch(self, capability: str, payload: dict) -> dict:
        le = self._le()
        if capability == "verticals":
            from leddom.lang.wizard import VERTICALS  # type: ignore[import-not-found]
            return {
                "verticals": [
                    {"id": v.get("id"), "name": v.get("name"),
                     "tagline": v.get("tagline"),
                     "questions": [q.get("id") for q in v.get("questions", [])]}
                    for v in VERTICALS
                ],
                "pin": self._pin,
            }
        if capability == "ask":
            return self._ask(le, payload)
        if capability == "citations":
            return self._cite(le, payload)
        if capability == "coverage":
            return self._coverage(le, payload)
        if capability == "ingest_contract":
            return self._ingest(le, payload)
        if capability == "contract_terms":
            from leddom.ingest.contracts import contract_report  # type: ignore[import-not-found]
            doc = (payload.get("doc") or "").strip()
            if not doc:
                raise CapabilityGap("legal: contract_terms needs {doc}")
            store = self._store_handle()
            out = contract_report(store, doc)
            out["pin"] = self._pin
            return out
        if capability == "contract_deadlines":
            return self._deadlines(le, payload)
        if capability == "case_search":
            return self._case_search(le, payload)
        if capability == "case_cite":
            return self._case_cite(le, payload)
        if capability == "modes":
            from leddom.modes import mode_list  # type: ignore[import-not-found]
            return {"modes": mode_list(), "pin": self._pin}
        if capability == "compare":
            return self._compare(le, payload)
        raise CapabilityGap(f"legal: no body for {capability!r}")

    def _ask(self, le: ModuleType, payload: dict) -> dict:
        from leddom.modes import MODES  # type: ignore[import-not-found]
        from leddom.modes import brief as brief_fn
        from leddom.reason import CaseFact, consult, consult_wizard  # type: ignore[import-not-found]

        store = self._store_handle()
        as_of = payload.get("as_of")
        facts_for_brief = None
        if payload.get("vertical") is not None and "answers" in payload:
            out = consult_wizard(
                store, str(payload["vertical"]),
                {str(k): v for k, v in payload["answers"].items()},
                fee_specs=payload.get("fee_specs") or [], as_of=as_of)
            facts_for_brief = [p for (p, _args) in
                               out.get("compiled_facts", [])]
        else:
            raw = payload.get("facts") or []
            if not raw:
                raise CapabilityGap(
                    "legal: ask needs {facts[]} or {vertical, answers}")
            facts = [CaseFact(**f) for f in raw]
            facts_for_brief = [f.get("predicate") for f in raw]
            out = consult(store, facts,
                          fee_specs=payload.get("fee_specs") or [],
                          as_of=as_of)
        # The mode is a presentation layer over this one answer: the
        # findings/oracles/case_law/markdown above are computed exactly
        # once, in the core, and are identical in every mode (the bench
        # asserts it). One home for the brief too: leddom.modes.
        mode = payload.get("mode") or "general"
        if mode not in MODES:
            raise CapabilityGap(
                f"legal: unknown mode {mode!r} (expected one of "
                f"{sorted(MODES)})")
        out["mode"] = mode
        out["brief"] = brief_fn(out, mode, as_of=as_of,
                                facts=facts_for_brief)
        out["pin"] = self._pin
        return out

    def _cite(self, le: ModuleType, payload: dict) -> dict:
        section = payload.get("section")
        if not section:
            raise CapabilityGap("legal: citations needs {section}")
        store = self._store_handle()
        try:
            out = leddom_section(store, str(section))
        except LegalPrecondition as e:
            raise CapabilityGap(f"legal: {e}")
        out["pin"] = self._pin
        return out

    def _coverage(self, le: ModuleType, payload: dict) -> dict:
        from leddom.ingest.coverage import audit, audit_fl  # type: ignore[import-not-found]
        store = self._store_handle()
        home = Path(self._pin["home"])
        jur = str(payload.get("jurisdiction") or "tn")
        try:
            if jur == "fl":
                corpus = Path(payload.get("corpus_dir") or
                              home / "data" / "vendor" / "FLiberator" /
                              "output")
                if not corpus.exists():
                    raise CapabilityGap(
                        f"legal: FL coverage corpus not present at {corpus} "
                        f"(ops/fl-pinning.md documents the pin)")
                out = audit_fl(store, corpus, payload.get("version"))
            else:
                vendor = Path(payload.get("vendor_dir") or
                              home / "data" / "vendor" / "cic-code-tn")
                if not vendor.exists():
                    raise CapabilityGap(
                        f"legal: TN vendor release not present at {vendor}")
                out = audit(store, vendor, "r76", payload.get("version"))
        except CapabilityGap:
            raise
        except Exception as e:  # noqa: BLE001 - named, not a crash
            raise CapabilityGap(
                f"legal: coverage audit failed: {type(e).__name__}: {e}")
        return {"jurisdiction": jur, "coverage": out, "pin": self._pin}

    def _ingest(self, le: ModuleType, payload: dict) -> dict:
        from leddom.ingest.contracts import load_contract_text  # type: ignore[import-not-found]
        name = (payload.get("name") or "").strip()
        content = payload.get("content")
        if not name or not isinstance(content, str) or not content.strip():
            raise CapabilityGap(
                "legal: ingest_contract needs {name, content}")
        store = self._store_handle()
        dest = Path(self._pin["store"]).resolve().parent / "contracts"
        out = load_contract_text(
            store, name, content.encode("utf-8"),
            title=(payload.get("title") or None), dest_dir=dest)
        out["pin"] = self._pin
        return out


    def _deadlines(self, le: ModuleType, payload: dict) -> dict:
        from leddom.reason import contract_deadlines  # type: ignore[import-not-found]
        doc = (payload.get("doc") or "").strip()
        dates = payload.get("dates") or {}
        if not doc:
            raise CapabilityGap("legal: contract_deadlines needs {doc, dates}")
        store = self._store_handle()
        out = contract_deadlines(store, doc, dates).to_dict()
        out["pin"] = self._pin
        return out

    def _compare(self, le: ModuleType, payload: dict) -> dict:
        """Courtroom side-by-side: same resolution as the citations
        capability, for two pins at once, each hashed."""
        import hashlib

        a = (payload.get("a") or "").strip()
        b = (payload.get("b") or "").strip()
        if not a or not b:
            raise CapabilityGap("legal: compare needs {a, b}")
        store = self._store_handle()

        def _one(c: str) -> dict:
            try:
                s = leddom_section(store, c)
            except LegalPrecondition as e:
                raise CapabilityGap(f"legal: {e}")
            s = dict(s)
            s["requested_as"] = c
            s["body_sha256"] = hashlib.sha256(
                (s.get("body") or "").encode("utf-8")).hexdigest()
            return s

        return {"a": _one(a), "b": _one(b), "pin": self._pin}

    def _case_search(self, le: ModuleType, payload: dict) -> dict:
        from leddom.ingest import caselaw  # type: ignore[import-not-found]

        q = (payload.get("query") or "").strip()
        if not q:
            raise CapabilityGap("legal: case_search needs {query}")
        store = self._store_handle()
        lim = int(payload.get("limit") or 10)
        hits = caselaw.search_opinions(store, q, limit=min(lim, 25))
        return {
            "query": q,
            "hits": [
                {"id": h.get("id"), "citation": h.get("citation"),
                 "title": h.get("title"), "snippet": h.get("snippet"),
                 "jurisdiction": h.get("jurisdiction")}
                for h in hits
            ],
            "note": "offline FTS over the pinned opinions; 0 hits is an "
                    "honest answer (nothing matching is loaded)",
            "pin": self._pin,
        }

    def _case_cite(self, le: ModuleType, payload: dict) -> dict:
        from leddom.ingest import caselaw  # type: ignore[import-not-found]
        from leddom.ingest.caselaw import (  # type: ignore[import-not-found]
            CaselawError,
        )

        citation = (payload.get("citation") or "").strip()
        if not citation:
            raise CapabilityGap("legal: case_cite needs {citation[, quote]}")
        store = self._store_handle()
        try:
            if payload.get("quote"):
                r = caselaw.cite_span(store, citation,
                                      str(payload["quote"]))
                r["pin"] = self._pin
                return r
            r = caselaw.get_opinion(store, citation)
        except CaselawError as e:
            raise CapabilityGap(f"legal: {e}")
        r["pin"] = self._pin
        return r

    # -- response shaping ---------------------------------------------------
    def _respond(self, cap, board: Board, data: dict) -> Assertion:
        body = hashlib.sha256(
            json.dumps(data, sort_keys=True, default=str)
            .encode("utf-8")).hexdigest()[:12]
        return Assertion(
            id=f"legal-{cap.name}-{body}",
            subject=TermRef(id="legal"),
            relation=TermRef(id=cap.relation),
            object=TermRef(id=f"{cap.relation}:{body}"),
            status=EpistemicState.candidate,
            context=Context(data=data),
            provenance=Provenance(
                source=Source(uri=board.uri() + f"/ops/{cap.name}"),
                observer="legal-adapter",
            ),
        )
