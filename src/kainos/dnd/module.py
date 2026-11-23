"""D&D (kainos/module/1) — a stateful GAME/DM module on the platform
(ADR-0020 contract, ADR-0021 session pattern, extended).

The module is the DM and the table. The host (Space, and anything above it,
including the LLM boundary in llm.py) only TRIGGERS declared capabilities;
it never keeps a deck, a die, an HP pool, or a turn order. Rule knowledge
(5e combat, the edition map, the open5e OGC pack) and all session state
live HERE deterministically.

Design points (mirroring Pazaak, then widening it into a table):
* A Campaign is a content-addressed world (name+edition+seed -> cid) with
  PRIVATE working state: the campaign-local RNG, the party, the NPCs, the
  live encounter. As many open campaigns as wanted; none bleeds into any
  other.
* The board receives EXPLICIT PROMOTION only: declared knowledge at
  initialize() (the edition cards, established) and the campaign record on
  close_campaign (established, provenanced). Every op response lands as a
  candidate on the requester's board — an inspectable history without any
  rule knowledge.
* A rule violation is a named first-class CapabilityGap, never a guess.
* The LLM (llm.py) is a BOUNDARY: it reads the public cards this module
  emits and writes prose. It is never consulted for a number and writes no
  state. When no model is up, a deterministic template does the job, so the
  table always runs.
"""
from __future__ import annotations

import base64
import hashlib
import json
import random
import re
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

from . import data as dndata
from . import engine as E
from .editions import EDITION_ORDER, edition_card, playable_data_available

DATA = dndata.DATA

NPC_TRAIT_POOL = [
    "talks to settle nerves, and you can hear it in the flatness",
    "keeps one hand inside the belt and the other where you can see it",
    "counts everything twice, out loud, and gets more angry each time",
    "owes someone a favor it is actively trying to avoid",
    "has done this exact job before, badly, and learned almost nothing",
    "is braver about the small things and meanly scared of the big ones",
    "hums an old drinking song and will not stop when you ask",
    "has a name it would rather not be called by, and you have found it",
    "keeps glancing at the exit even though it is the one holding it",
    "is genuinely, stubbornly kind, which is the dangerous part",
    "has sold you something it did not own",
    "speaks in a voice a size too small for the body",
    "is waiting for a signal that may or may not come",
    "would rather you know the bad news from it than from the outcome",
    "has a grudge older than this job and it is not about you",
]


# Which pinned rulebook corpus serves which edition (the honest map).
EDITION_VOLUMES: dict[str, str] = {"dnd-5e": "srd521", "dnd-3.5": "srd35"}


class DndModule(Module):
    """The D&D table as a module: stateful, deterministic, multi-campaign."""

    manifest: ClassVar[Manifest] = Manifest.from_dict(
        {
            "schema": "kainos/module/1",
            "module_id": "dnd",
            "version": "0.1.0",
            "title": "D&D (table module)",
            "description": (
                "A fully-fledged, deterministic D&D table. Campaigns are "
                "content-addressed worlds with private working state (RNG, "
                "party, NPCs, live encounter); the open5e OGC pack (SRD 5.1 + "
                "OGL) is the rulebook and the board only receives explicit "
                "promotion (edition cards at install, the campaign record on "
                "close). Combat, dice, checks, scenes, and music synthesis run "
                "deterministically; the LLM is a prose boundary only."
            ),
            "board": {"prefix": "dnd"},
            "capabilities": [
                {"name": "open_campaign", "relation": "campaign_opened",
                 "description": "Payload {campaign:{name, edition, seed, pcs?[]}; open (or idempotently reopen) a content-addressed campaign."},
                {"name": "list_campaigns", "relation": "campaign_list",
                 "description": "Payload {join?}; list campaigns (open + closed), optionally filtered by a TABLE CODE (the last six cid chars, case-insensitive) — the PWA's home join flow. No world internals."},
                {"name": "seat_view", "relation": "seat_view",
                 "description": "Payload {campaign, seat}; the declared sight of ONE player: their own sheet, the public table (combatants, HP, turn order, round), and your_turn. Hidden from them: other players' classes, DM advice, the RNG."},
                {"name": "state", "relation": "campaign_state",
                 "description": "Payload {campaign}; the declared DM screen (party, live encounter snapshot, history tail, advice). Never the campaign RNG or private NPC generation material."},
                {"name": "add_pc", "relation": "pc_added",
                 "description": "Payload {campaign, pc:{name, class?, level?, race?, abilities?}}; seat a player (abilities 4d6-drop-1 if not given)."},
                {"name": "spawn_npc", "relation": "npc_spawned",
                 "description": "Payload {campaign, cr?, kind?, name?, count?}; generate deterministic NPC(s) from the OGC pack (5e-format editions only)."},
                {"name": "npc_sheet", "relation": "npc_sheet",
                 "description": "Payload {campaign, npc}; an NPC's full sheet (monster stats + generated personality + source citation)."},
                {"name": "declare_encounter", "relation": "encounter_declared",
                 "description": "Payload {campaign, npcs:[labels], location, time, weather, mood}; start the encounter and roll initiative."},
                {"name": "attack", "relation": "attack_resolved",
                 "description": "Payload {campaign, actor, target, action?, adv?}; resolve a 5e attack (d20 vs AC, crit on nat 20, double dice damage)."},
                {"name": "end_turn", "relation": "turn_ended",
                 "description": "Payload {campaign, actor}; end the turn and advance the initiative order (rounds count)."},
                {"name": "roll_dice", "relation": "dice_rolled",
                 "description": "Payload {campaign, expr, adv?}; roll NdM(+/-K) or a d20 (advantage/disadvantage) on the campaign's seeded RNG."},
                {"name": "scene", "relation": "scene_card",
                 "description": "Payload {campaign, location, time, weather, mood, features?}; a structured scene card + deterministic prose (the LLM boundary can re-render this card)."},
                {"name": "music", "relation": "music_card",
                 "description": "Payload {campaign, mood, bars?, bpm?, want_wav?}; a deterministic mood->mode progression + (optionally) a synthesized 16-bit WAV (stdlib-only)."},
                {"name": "dm_brief", "relation": "dm_brief",
                 "description": "Payload {campaign}; the full DM-facing surface: campaign, party, encounter, known-NPC count, history, and deterministic advice lines."},
                {"name": "close_campaign", "relation": "campaign_closed",
                 "description": "Payload {campaign}; ends the campaign, records the outcome, and promotes the campaign record to the module board (established)."},
                {"name": "rule_lookup", "relation": "rule_cited",
                 "description": "Payload {query?, section?, edition?}; verbatim, span-cited rulebook prose from the pinned corpora (edition dnd-5e -> SRD 5.2.1, CC-BY-4.0; edition dnd-3.5 -> SRD 3.5, OGL-1.0a; dnd-5e is the default) — no campaign needed; the rulebook is the module's declared knowledge (section spans carry char offsets + sha256, so every quote is checkable against the pinned doc)."},
            ],
            "ingests": [],
            "provenance": {"author": "kainos", "license": "MIT"},
        }
    )

    def __init__(self) -> None:
        super().__init__()
        self._campaigns: dict[str, E.Campaign] = {}

    # ── worlds: the module's private state, exported for persistence ────
    def worlds(self) -> dict[str, E.Campaign]:
        return dict(self._campaigns)

    def import_worlds(self, worlds: dict[str, E.Campaign]) -> int:
        """Rehydrate persisted worlds (idempotent; the host does file I/O)."""
        n = 0
        for cid, camp in worlds.items():
            if cid not in self._campaigns:
                self._campaigns[cid] = camp
                n += 1
        return n

    # ─ declared knowledge at install (the board's only standing facts) ───

    def initialize(self, board: Board) -> None:
        uri = board.uri()
        for key in EDITION_ORDER:
            card = edition_card(key)
            board.add(
                Assertion(
                    id=f"dnd-edition-{key}",
                    subject=TermRef(id="dnd"),
                    relation=TermRef(id="edition_rule"),
                    object=TermRef(id=key),
                    status=EpistemicState.established,
                    context=Context(data={"edition": key, **card}),
                    provenance=Provenance(
                        source=Source(uri=uri + f"/editions/{key}"),
                        observer="dnd-editions",
                    ),
                )
            )
        inv = DATA.inventory()
        board.add(
            Assertion(
                id="dnd-pack-inventory",
                subject=TermRef(id="dnd"),
                relation=TermRef(id="pack_inventory"),
                object=TermRef(id="open5e-v1"),
                status=EpistemicState.established,
                context=Context(data={
                    "pack": "data/dnd/open5e (pinned, hash-manifested OGC)",
                    **inv,
                }),
                provenance=Provenance(
                    source=Source(uri=uri + "/pack/open5e-v1"),
                    observer="dnd-pack",
                ),
            )
        )
        from . import rules as R

        pin35 = R.pin_for("srd35")  # a broken 3.5 pin hard-fails too
        board.add(
                Assertion(
                    id="dnd-rules-pack-35",
                    subject=TermRef(id="dnd"),
                    relation=TermRef(id="rules_pack"),
                    object=TermRef(id="srd-3.5-ogl"),
                    status=EpistemicState.established,
                    context=Context(data={
                        "pack": "data/dnd/srd35 (pinned, hash-manifested)",
                        "srd_version": "3.5",
                        "edition": "dnd-3.5",
                        "license": "OGL-1.0a",
                        "sha256": pin35["sha256"],
                        "source_commit": pin35["source_commit"],
                        "source_repo": pin35["source_repo"],
                        "files": pin35["files"],
                    }),
                    provenance=Provenance(
                        source=Source(uri=uri + "/rules/srd35"),
                        observer="dnd-rules",
                    ),
                )
        )
        pin = R.pin()  # a broken pin hard-fails install (loud, legal-doom style)
        board.add(
                Assertion(
                    id="dnd-rules-pack",
                    subject=TermRef(id="dnd"),
                    relation=TermRef(id="rules_pack"),
                    object=TermRef(id="srd-5.2.1-cc"),
                    status=EpistemicState.established,
                    context=Context(data={
                        "pack": "data/dnd/srd521 (pinned, hash-manifested)",
                        "srd_version": "5.2.1",
                        "license": "CC-BY-4.0",
                        "sha256": pin["sha256"],
                        "source_commit": pin["source_commit"],
                        "source_repo": pin["source_repo"],
                    }),
                    provenance=Provenance(
                        source=Source(uri=uri + "/rules/srd521"),
                        observer="dnd-rules",
                    ),
                )
            )

    # ─ helpers ───────────────────────────────────────────────────────────

    def _campaign(self, payload: dict[str, Any], capability: str) -> E.Campaign:
        cid = payload.get("campaign")
        if not cid or cid not in self._campaigns:
            raise CapabilityGap(
                f"{capability}: unknown campaign {cid!r} "
                f"(open_campaign first; known: {list(self._campaigns)})")
        return self._campaigns[cid]

    def _respond(self, camp: E.Campaign, capability: str, board: Board,
                 context: dict[str, Any]) -> Assertion:
        cap = self.manifest.capability(capability)
        if cap is None:  # pragma: no cover — manifest is fixed
            raise CapabilityGap(f"capability {capability!r} not declared")
        seq = camp.op()
        return Assertion(
            id=f"dnd-{camp.cid}-{seq:05d}",
            subject=TermRef(id=f"campaign-{camp.cid}"),
            relation=TermRef(id=cap.relation),
            object=TermRef(id=f"{cap.relation}-{camp.cid}-{seq:05d}"),
            status=EpistemicState.candidate,
            context=Context(data=dict(context, campaign=camp.cid)),
            provenance=Provenance(
                source=Source(uri=board.uri() + f"/ops/{camp.cid}"),
                observer="dnd-op",
            ),
        )

    def _new_npc(self, camp: E.Campaign, cr: Any | None = None,
                 kind: str | None = None, name: str | None = None) -> E.MonsterNpc:
        pool = DATA.monsters(cr=cr, kind=kind, limit=400)
        if not pool:
            raise CapabilityGap(
                f"spawn_npc: no monsters in the OGC pack match "
                f"cr={cr!r} kind={kind!r}")
        template = pool[camp.rng.randrange(len(pool))]
        final_name = name or E.gen_name(camp.rng, n=2)
        label = name or f"{final_name} the {template.get('name')}"
        traits = camp.rng.sample(NPC_TRAIT_POOL, k=2)
        npc = E.MonsterNpc(template, final_name, traits)
        npc.label = label
        camp.npcs[label] = npc
        camp.history.append({"op": "spawn_npc", "npc": label,
                             "monster": template.get("name"), "cr": str(template.get("cr"))})
        return npc

    # ─ rulebook lookups (declared knowledge, not campaign state) ─────────

    def _rule_lookup(self, payload: dict[str, Any],
                     board: Board) -> list[Assertion]:
        from . import rules as R
        edition = str(payload.get("edition") or "dnd-5e")
        vol = EDITION_VOLUMES.get(edition)
        if vol is None:
            raise CapabilityGap(
                f"rule_lookup: no pinned rulebook for edition {edition!r}; "
                f"pinned: {', '.join(sorted(EDITION_VOLUMES))}")
        section = payload.get("section")
        query = payload.get("query")
        if section:
            s = R.get_in(vol, str(section))
            if s is None:
                raise CapabilityGap(
                    f"rule_lookup: no {vol} section matching {str(section)!r} "
                    f"(query with ?section=, e.g. 'Making an Attack')")
            hits: list[dict[str, Any]] = [{
                "section": s.title, "chars": [s.start, s.end],
                "sha256": s.sha256, "citation": s.citation,
                "text": s.text[:4000], "truncated": len(s.text) > 4000,
            }]
        elif query:
            hits = R.search_of(vol, str(query),
                               int(payload.get("limit") or 5))
            if not hits:
                raise CapabilityGap(
                    f"rule_lookup: the {vol} rulebook has nothing matching "
                    f"{str(query)!r}")
        else:
            raise CapabilityGap(
                "rule_lookup: payload needs query or section")
        body_id = hashlib.sha256(
            json.dumps(hits, sort_keys=True).encode("utf-8")).hexdigest()[:12]
        cap = self.manifest.capability("rule_lookup")
        rel = cap.relation if cap else "rule_cited"
        safe = re.sub(r"[^a-z0-9]+", "_", hits[0]["section"]
                      if isinstance(hits[0].get("section"), str)
                      else str(hits[0].get("section"))).lower()[:60]
        return [Assertion(
            id=f"dnd-rule-{body_id}",
            subject=TermRef(id="dnd"),
            relation=TermRef(id=rel),
            object=TermRef(id=f"{vol}:{safe}"),
            status=EpistemicState.established,
            context=Context(data={
                "edition": edition, "query": query, "section": section,
                "hits": hits, "pin": R.pin_for(vol),
            }),
            provenance=Provenance(
                source=Source(uri=board.uri() + f"/rules/{vol}/{body_id}"),
                observer="dnd-rules",
            ),
        )]

    # ─ the verbs (host triggers these; nothing else enters the world) ────

    def provide(self, capability: str, payload: dict[str, Any],
                board: Board) -> list[Assertion]:
        if capability == "open_campaign":
            return [self._open(payload, board)]
        if capability == "rule_lookup":
            return self._rule_lookup(payload, board)
        if capability == "list_campaigns":
            rows = [{
                "cid": c.cid, "name": c.name, "edition": c.edition,
                "seed": c.seed, "state": "closed" if c.closed else "open",
                "outcome": c.outcome, "ops": c.seq,
                "round": c.encounter.round if c.encounter else None,
                "status": c.encounter.status if c.encounter else None,
                "pcs": [p.label for p in c.pcs],
                "code": self.table_code(c.cid),
            } for c in self._campaigns.values()]
            join = str(payload.get("join") or "").strip()
            if join:
                # exact table code, case-insensitive; a join is about
                # SITTING DOWN, so closed tables are noise
                want = join.upper()
                rows = [r for r in rows
                        if r["code"] == want and r["state"] == "open"]
            id_ = hashlib.sha256(
                json.dumps(rows, sort_keys=True).encode()).hexdigest()[:12]
            return [Assertion(
                id=f"dnd-campaigns-{id_}",
                subject=TermRef(id="dnd"),
                relation=TermRef(id="campaign_list"),
                object=TermRef(id=f"campaigns-{id_}"),
                status=EpistemicState.candidate,
                context=Context(data={"campaigns": rows}),
                provenance=Provenance(
                    source=Source(uri=board.uri() + f"/campaigns/{id_}"),
                    observer="dnd-table",
                ),
            )]
        camp = self._campaign(payload, capability)
        try:
            return self._verb(camp, capability, payload, board)
        except E.TableRule as e:
            # a rule violation in the world is a NAMED first-class gap at the
            # surface — never a crash, never a guess.
            raise CapabilityGap(str(e))
        except (KeyError, ValueError) as e:
            # input validation from the engine (bad mood, bad dice, bad cr...)
            msg = e.args[0] if e.args else type(e).__name__
            if isinstance(msg, str):
                raise CapabilityGap(f"{capability}: {msg}")
            raise CapabilityGap(f"{capability}: bad input ({type(e).__name__})")

    def _verb(self, camp: E.Campaign, capability: str, payload: dict[str, Any],
              board: Board) -> list[Assertion]:
        if capability == "seat_view":
            camp = self._campaign(payload, "seat_view")
            return [self._respond(camp, capability, board,
                                  self._seat(camp, payload))]
        if capability == "state":
            return [self._respond(camp, capability, board, camp.dm_brief())]
        if capability == "dm_brief":
            return [self._respond(camp, capability, board, camp.dm_brief())]
        if capability == "add_pc":
            pc = self._add_pc(camp, payload)
            return [self._respond(camp, capability, board, pc.snap())]
        if capability == "spawn_npc":
            npc = self._new_npc(camp, payload.get("cr"), payload.get("kind"),
                                payload.get("name"))
            return [self._respond(camp, capability, board, npc.snap())]
        if capability == "npc_sheet":
            npc = self._npc(camp, payload, capability)
            return [self._respond(camp, capability, board, self._sheet(npc))]
        if capability == "declare_encounter":
            enc = self._encounter(camp, payload, capability)
            return [self._respond(camp, capability, board, enc.snap())]
        if capability == "attack":
            line = self._attack(camp, payload, capability)
            camp.history.append({"op": "attack", **{k: line[k] for k in
                                                    ("actor", "what", "hit", "damage")}})
            return [self._respond(camp, capability, board, line)]
        if capability == "end_turn":
            line = self._end_turn(camp, payload, capability)
            return [self._respond(camp, capability, board, line)]
        if capability == "roll_dice":
            roll = self._roll(camp, payload)
            return [self._respond(camp, capability, board, roll)]
        if capability == "scene":
            card = E.scene_card(camp.rng, payload.get("location") or "an unnamed place",
                                payload.get("time") or "midday",
                                payload.get("weather") or "clear skies",
                                payload.get("mood") or "tension",
                                payload.get("features"))
            camp.history.append({"op": "scene", "location": card["location"],
                                 "mood": card["mood"]})
            out = dict(card)
            out["prose"] = E.scene_prose(card)
            return [self._respond(camp, capability, board, out)]
        if capability == "music":
            card = E.music_card(camp.rng, payload.get("mood") or "tension",
                                int(payload.get("bars") or 2),
                                int(payload.get("bpm") or 92))
            camp.history.append({"op": "music", "mood": card["mood"],
                                 "mode": card["mode"], "root": card["root"]})
            out = dict(card)
            if payload.get("want_wav"):
                out["wav_b64"] = base64.b64encode(E.music_wav(card)).decode("ascii")
            return [self._respond(camp, capability, board, out)]
        if capability == "close_campaign":
            return self._close(camp, board, payload)

        raise CapabilityGap(f"capability {capability!r} not handled")

    # ─ per-verb bodies ───────────────────────────────────────────────────

    def table_code(self, cid: str) -> str:
        """The human-joinable table code: the last six cid chars, upper."""
        return cid[-6:].upper()

    def _seat(self, camp: E.Campaign, payload: dict[str, Any]) -> dict[str, Any]:
        seat = payload.get("seat")
        pc = next((p for p in camp.pcs if p.label == seat), None)
        if pc is None:
            want = [p.label for p in camp.pcs]
            raise CapabilityGap(
                f"seat_view: {seat!r} is not a seated player; "
                f"seated: {', '.join(want) if want else '(nobody)'}")
        e = camp.encounter
        party = []
        for p in camp.pcs:
            if p is pc:
                party.append({**p.snap(), "you": True})
            else:
                # declared sight: the other player's sheet is THEIRS
                party.append({"label": p.label, "kind": "pc",
                              "alive": p.alive, "you": False})
        view: dict[str, Any] = {
            "seat": pc.label,
            "you": pc.snap(),
            "party": party,
            "known_npc_count": len(camp.npcs),
            "table": None,
            "your_turn": False,
        }
        if e is not None:
            view["table"] = {
                "location": e.location, "time": e.time, "weather": e.weather,
                "mood": e.mood, "round": e.round, "status": e.status,
                "current": None if e.status else e.current,
                "initiative": {l: e._actor(l).initiative for l in e.turn},
                "combatants": [a.snap() for a in [*e.pcs, *e.npcs]],
            }
            view["your_turn"] = (e.status is None and e.current == pc.label)
        return view

    def _open(self, payload: dict[str, Any], board: Board) -> Assertion:
        spec = payload.get("campaign") or {}
        name, edition = spec.get("name"), spec.get("edition")
        if not name or not edition:
            raise CapabilityGap("open_campaign: payload needs campaign{name, edition}")
        if edition not in EDITION_ORDER:
            raise CapabilityGap(f"open_campaign: unknown edition {edition!r}; "
                                f"valid: {', '.join(EDITION_ORDER)}")
        seed = int(spec.get("seed") or 1)
        cid = E.campaign_id_for(name, edition, seed)
        camp = self._campaigns.get(cid)
        if camp is None:
            camp = E.Campaign(cid=cid, name=name, edition=edition, seed=seed,
                              rng=random.Random(seed))
            self._campaigns[cid] = camp
            for p in spec.get("pcs") or []:
                self._add_pc(camp, {"pc": p})
        ctx: dict[str, Any] = {
            "reopened": camp.seq != 0, "cid": cid, "name": camp.name,
            "edition": camp.edition, "seed": camp.seed,
            "data_available": playable_data_available(camp.edition),
            "pcs": [p.label for p in camp.pcs],
        }
        return self._respond(camp, "open_campaign", board, ctx)

    def _add_pc(self, camp: E.Campaign, payload: dict[str, Any]) -> E.Pc:
        spec = payload.get("pc") or {}
        name = spec.get("name")
        if not name:
            raise CapabilityGap("add_pc: pc.name required")
        if any(p.label == name for p in camp.pcs):
            raise CapabilityGap(f"add_pc: {name} is already seated")
        cls = spec.get("class") or "Rogue"
        if cls not in DATA.classes_names():
            raise CapabilityGap(f"add_pc: unknown class {cls!r}; valid: "
                                f"{', '.join(DATA.classes_names())}")
        level = int(spec.get("level") or 1)
        pc = E.Pc(name, cls, level, spec.get("race"), camp.rng, spec.get("abilities"))
        camp.pcs.append(pc)
        camp.history.append({"op": "add_pc", "pc": name, "class": cls,
                             "level": level})
        return pc

    def _npc(self, camp: E.Campaign, payload: dict[str, Any],
             capability: str) -> E.MonsterNpc:
        label = payload.get("npc")
        if not label or label not in camp.npcs:
            raise CapabilityGap(f"{capability}: unknown NPC {label!r}; known: "
                                f"{list(camp.npcs)}")
        return camp.npcs[label]

    def _sheet(self, npc: E.MonsterNpc) -> dict:
        t = npc.template or {}
        return {
            "name": npc.name, "label": npc.label, "monster": t.get("name"),
            "cr": str(t.get("cr")), "type": t.get("type"),
            "size": t.get("size"), "alignment": t.get("alignment"),
            "armor_class": t.get("armor_class"), "hit_points": t.get("hit_points"),
            "speed": t.get("speed"), "abilities": {
                k: t.get(k) for k in ("strength", "dexterity", "constitution",
                                      "intelligence", "wisdom", "charisma")},
            "skills": t.get("skills") or {},
            "saves": {k: v for k, v in t.items() if k.endswith("_save")},
            "actions": npc.actions(),
            "special": t.get("special_abilities") or "",
            "languages": t.get("languages") or "",
            "personality": npc.personality,
            "alive": npc.alive, "hp": max(0, npc.hp), "max_hp": npc.max_hp,
            "source": dndata._src(t),
        }

    def _encounter(self, camp: E.Campaign, payload: dict[str, Any],
                   capability: str) -> E.Encounter:
        if camp.encounter and camp.encounter.status is None:
            raise CapabilityGap("declare_encounter: an encounter is already live "
                                f"(current: {camp.encounter.current})")
        labels = payload.get("npcs") or []
        if not labels:
            raise CapabilityGap("declare_encounter: npcs[] required (spawn_npc first)")
        npcs = [self._npc(camp, {"npc": l}, capability) for l in labels]
        if not camp.pcs:
            raise CapabilityGap("declare_encounter: no player seated (add_pc first)")
        camp.encounter = E.Encounter(
            camp.rng,
            payload.get("location") or "an unnamed place",
            payload.get("time") or "midday",
            payload.get("weather") or "clear skies",
            payload.get("mood") or "tension",
            list(camp.pcs), npcs)
        camp.history.append({"op": "declare_encounter", "npcs": labels,
                             "location": camp.encounter.location})
        return camp.encounter

    def _actor_in_enc(self, camp: E.Campaign, label: str | None,
                      capability: str) -> tuple[E.Encounter, Any]:
        enc = camp.encounter
        if enc is None:
            raise CapabilityGap(f"{capability}: no encounter live")
        try:
            return enc, enc._actor(label or "")
        except KeyError:
            raise CapabilityGap(
                f"{capability}: no combatant {label!r} (init: {list(enc.turn)})")

    def _attack(self, camp: E.Campaign, payload: dict[str, Any],
                capability: str) -> dict:
        enc, actor = self._actor_in_enc(camp, payload.get("actor"), capability)
        enc, target = self._actor_in_enc(camp, payload.get("target"), capability)
        if enc.status is not None:
            raise CapabilityGap(
                f"attack: the encounter is over ({enc.status})")
        if not actor.alive:
            raise CapabilityGap(f"attack: {actor.label} is down")
        if not target.alive:
            raise CapabilityGap(f"attack: {target.label} is already down")
        # the module is the table: it enforces turn order (the DM screen shows
        # who is current; a real player may act off-turn by DM fiat, but the
        # deterministic default is strict).
        if enc.current != actor.label and not payload.get("by_dm_fiat"):
            raise CapabilityGap(
                f"attack: it is {enc.current}'s turn, not "
                f"{actor.label}'s (pass by_dm_fiat=true to override)")
        return enc.attack(actor.label, target.label,
                          int(payload.get("action") or 0),
                          payload.get("adv") or "none")

    def _end_turn(self, camp: E.Campaign, payload: dict[str, Any],
                  capability: str) -> dict:
        enc, actor = self._actor_in_enc(camp, payload.get("actor"), capability)
        if enc.status is not None:
            raise CapabilityGap(
                f"end_turn: the encounter is over ({enc.status})")
        if enc.current != actor.label and not payload.get("by_dm_fiat"):
            raise CapabilityGap(f"end_turn: it is "
                                f"{enc.current}'s turn, not "
                                f"{actor.label}'s")
        return enc.end_turn(actor.label)

    def _roll(self, camp: E.Campaign, payload: dict[str, Any]) -> dict:
        expr = payload.get("expr") or "1d20"
        adv = payload.get("adv")
        if "d20" in str(expr).lower() and adv:
            r = E.d20(camp.rng, adv)
            return {"expr": expr, "d20": r.total, "nat": r.nat,
                    "advantage": r.advantage, "total": r.total}
        return E.roll_dice(camp.rng, str(expr))

    def _close(self, camp: E.Campaign, board: Board,
               payload: dict[str, Any]) -> list[Assertion]:
        if camp.closed:
            raise CapabilityGap("close_campaign: campaign already closed")
        enc = camp.encounter
        if enc and enc.status:
            camp.outcome = enc.status  # victory|defeat — resolved by the rules
        elif enc is not None:
            camp.outcome = "abandoned"  # folded mid-combat; not a loss, stated as such
        else:
            camp.outcome = "concluded"  # no live encounter at close
        camp.closed = True
        seq = camp.op()
        record = {
            "cid": camp.cid, "name": camp.name, "edition": camp.edition,
            "seed": camp.seed, "outcome": camp.outcome,
            "pcs": [p.label for p in camp.pcs],
            "npcs_spawned": list(camp.npcs),
            "encounters": sum(1 for h in camp.history if h.get("op") == "declare_encounter"),
            "ops": camp.seq,
        }
        board.add(
            Assertion(
                id=f"dnd-{camp.cid}-{seq:05d}-record",
                subject=TermRef(id=f"campaign-{camp.cid}"),
                relation=TermRef(id="campaign_record"),
                object=TermRef(id=f"campaign-record-{camp.cid}"),
                status=EpistemicState.established,
                context=Context(data=record),
                provenance=Provenance(
                    source=Source(uri=board.uri() + f"/record/{camp.cid}"),
                    observer="dnd-close",
                    evidence=[f"closed@seq{seq}"],
                ),
            )
        )
        # the working world dies on close (Pazaak parity): the durable
        # artifact is the board record, not the in-memory world.
        self._campaigns.pop(camp.cid, None)
        return [Assertion(
            id=f"dnd-{camp.cid}-{seq:05d}-closed",
            subject=TermRef(id=f"campaign-{camp.cid}"),
            relation=TermRef(id="campaign_closed"),
            object=TermRef(id=f"campaign-closed-{camp.cid}-{seq:05d}"),
            status=EpistemicState.candidate,
            context=Context(data=record),
            provenance=Provenance(
                source=Source(uri=board.uri() + f"/ops/{camp.cid}"),
                observer="dnd-close",
            ),
        )]
