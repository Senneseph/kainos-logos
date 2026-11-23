"""Bench — experiment e7.dnd: a fully-fledged D&D table on the platform
(ADR-0020 contract, ADR-0021 session pattern, extended to a DM).

The narrative proves, on the public API only:

* the module IS the table: campaigns are content-addressed worlds with
  private working state (RNG, party, NPCs, live encounter); the host and
  the LLM boundary only trigger declared capabilities;
* the all-editions rule map is declared knowledge (installed to the board);
* the open5e OGC pack is hash-verified at install time (the rulebook pin);
* combat runs deterministically per SRD 5.1 (initiative, d20 vs AC, crits,
  rounds, terminal states) and rule violations are named first-class gaps;
* scenes and music are generated deterministically (and the music is real,
  playable bytes);
* close_campaign promotes the record (established, provenanced) and the
  working world dies;
* an identical script on a fresh Space reproduces the table byte-for-byte
  (twin run, canonical JSON of the consumer's history boards).

Run:  PYTHONPATH=src python3 -m kainos.dnd.bench_dnd
"""

from __future__ import annotations

import base64
import hashlib
import json
import sys
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from kainos.harness.runner import Result

from kainos.codex.models import EpistemicState
from kainos.dnd import data as dndata
from kainos.dnd.module import DndModule
from kainos.module.bench import WatcherModule
from kainos.module.space import Space

_SPEC: dict[str, Any] = {
    "name": "Copper Line", "edition": "dnd-5e", "seed": 41,
    "pcs": [{"name": "Miren", "class": "Rogue", "level": 3}],
}

_RESULTS: list[tuple[int, bool, str]] = []


def _check(n: int, ok: bool, label: str) -> None:
    _RESULTS.append((n, bool(ok), label))


class Drive:
    """The host's only move: trigger capabilities. No table knowledge beyond
    'attack someone alive on your turn' — the deterministic policy."""

    def __init__(self, space: Space) -> None:
        self.s = space
        space.install(DndModule())
        space.install(WatcherModule())
        space.grant("watcher", "dnd")

    def ask(self, cap: str, payload: dict[str, Any]) -> dict[str, Any]:
        from kainos.module.base import CapabilityGap

        try:
            ix = self.s.ask("watcher", "dnd", cap, payload)
        except CapabilityGap as e:
            return {"_gap": str(e)}
        if not ix.ok:
            reason = ix.gap.reason if ix.gap is not None else ix.reason or "?"
            return {"_gap": reason}
        return self.s.stores()["watcher"].get(ix.assertion_ids[-1]).context.data

    def drive(self, cid: str, bound: int = 150) -> None:
        for _ in range(bound):
            e = self.ask("state", {"campaign": cid})
            if "_gap" in e or e.get("encounter", {}).get("status"):
                break
            cur = e["encounter"]["current"]
            foes = [p for p in e["encounter"]["participants"]
                    if p["kind"] == "monster" and p["alive"]]
            allies = [p for p in e["encounter"]["participants"]
                      if p["kind"] == "pc" and p["alive"]]
            if cur.startswith("Miren") and foes:
                self.ask("attack", {"campaign": cid, "actor": cur,
                                    "target": foes[0]["label"]})
            elif not cur.startswith("Miren") and allies:
                self.ask("attack", {"campaign": cid, "actor": cur,
                                    "target": allies[0]["label"]})
            self.ask("end_turn", {"campaign": cid, "actor": cur})


def _scripted_first_hits(s: Space, drive: Drive) -> dict[str, Any]:
    """Open a fresh campaign, fight the pinned script, and return the exact
    deterministic facts of the OPENING (the golden values of e7.dnd)."""
    out = drive.ask("open_campaign", {"campaign": dict(_SPEC, pcs=list(_SPEC["pcs"]))})
    cid = out["cid"]
    n1 = drive.ask("spawn_npc", {"campaign": cid, "cr": 0.25})
    n2 = drive.ask("spawn_npc", {"campaign": cid, "cr": 0.25})
    drive.ask("declare_encounter", {"campaign": cid, "npcs": [n1["label"], n2["label"]],
                                    "location": "the mill", "time": "dusk", "mood": "tension"})
    # the deterministic opening move: the first combatant in initiative order
    st = drive.ask("state", {"campaign": cid})
    first = st["encounter"]["current"]
    foes = [p for p in st["encounter"]["participants"]
            if p["kind"] != {"monster": "pc", "pc": "monster"}[
                "pc" if first.startswith("Miren") else "monster"]]
    first_hit = drive.ask("attack", {
        "campaign": cid, "actor": first,
        "target": (foes[0]["label"] if foes else "")})
    return {"cid": cid, "npcs": [n1["label"], n2["label"]],
            "initiative": st["encounter"]["initiative"],
            "first": first, "first_hit": first_hit}


def narrative() -> Space:
    """The 15-check narrative over one Space (+ twin Space for determinism)."""
    s = Space()
    d = Drive(s)

    # [1] install: declared knowledge on the module board
    own = s.stores()["dnd"].query()
    est = [a for a in own if a.status is EpistemicState.established]
    _check(
        1,
        len([a for a in est if a.relation.id == "edition_rule"]) == 9
        and len([a for a in est if a.relation.id == "pack_inventory"]) == 1,
        "install: the 9 edition rule cards + the pack inventory, established on the module board",
    )

    # [2] the rulebook pin: the open5e OGC pack verifies against its manifest
    ver = dndata.verify_pack()
    _check(
        2,
        ver["ok"] and ver["files_checked"] == 13,
        f"pack pin: all {ver['files_checked']} OGC files hash-verify against "
        f"the manifest (whole sha {ver['whole_sha256'][:12]}…)",
    )

    # [3] open_campaign: content-addressed + idempotent

    o1 = d.ask("open_campaign", {"campaign": dict(_SPEC)})
    from kainos.dnd.engine import campaign_id_for
    o2 = d.ask("open_campaign", {"campaign": dict(_SPEC)})
    _check(
        3,
        o1["cid"] == campaign_id_for(_SPEC["name"], _SPEC["edition"], _SPEC["seed"])
        and o2.get("reopened") is True and "_gap" not in o1,
        f"open_campaign: content-addressed id {o1['cid']} (stable + idempotent reopen)",
    )
    cid = o1["cid"]

    # [4] add_pc: seated with class-derived stats; bad input is a named gap.
    # (on a sacrificial campaign — the main table's RNG script must stay
    #  identical to the twin in check 14)
    cx = d.ask("open_campaign", {"campaign": {"name": "Gaps", "edition": "dnd-5e",
                                              "seed": 7}})["cid"]
    pc = d.ask("add_pc", {"campaign": cx,
                          "pc": {"name": "Vessa", "class": "Fighter", "level": 3}})
    dup = d.ask("add_pc", {"campaign": cx,
                           "pc": {"name": "Vessa", "class": "Fighter"}})
    bad_cls = d.ask("add_pc", {"campaign": cx, "pc": {"name": "X", "class": "Dragon"}})
    _check(
        4,
        pc.get("class") == "Fighter" and pc.get("level") == 3
        and len(pc.get("abilities", {})) == 6 and pc.get("max_hp", 0) > 0
        and "_gap" in dup and "already seated" in dup["_gap"]
        and "_gap" in bad_cls and "unknown class" in bad_cls["_gap"],
        "add_pc: class-derived abilities/hp/AC; duplicate + unknown class are named gaps",
    )

    # [5] spawn_npc: deterministic generation out of the OGC pack
    n1 = d.ask("spawn_npc", {"campaign": cid, "cr": 0.25})
    n2 = d.ask("spawn_npc", {"campaign": cid, "cr": 0.25})
    _check(
        5,
        bool("_gap" not in n1 and n1.get("cr") in ("0.25", "1/4")
             and n1.get("ac", 0) > 0 and n1.get("max_hp", 0) > 0
             and n1.get("source") and n1["label"] != n2["label"]),
        f"spawn_npc: pack-derived, cited ({n1['source']}), "
        f"'{n1['label']}' vs '{n2['label']}'",
    )

    # [6] npc_sheet: full stats + personality + citation; unknown NPC is a gap
    sheet = d.ask("npc_sheet", {"campaign": cid, "npc": n1["label"]})
    no = d.ask("npc_sheet", {"campaign": cid, "npc": "no one"})
    _check(
        6,
        bool(sheet.get("monster") and sheet.get("actions")
             and len(sheet.get("personality", [])) == 2
             and sheet.get("source")
             and (sheet.get("abilities") or {}).get("strength") is not None
             and "_gap" in no),
        f"npc_sheet: '{sheet['monster']}' — actions, traits, abilities + OGC source cited",
    )

    # [7] declare_encounter: initiative per SRD (d20 + DEX), gated
    no_enc = d.ask("declare_encounter", {"campaign": cid, "npcs": []})
    enc = d.ask("declare_encounter", {"campaign": cid,
                                      "npcs": [n1["label"], n2["label"]],
                                      "location": "the mill", "time": "dusk",
                                      "mood": "tension"})
    inits = enc.get("initiative", {})
    vals = list(inits.values())
    _check(
        7,
        "_gap" in no_enc and "npcs[]" in no_enc["_gap"]
        and len(inits) == 3
        and vals == sorted(vals, reverse=True),
        f"declare_encounter: initiative rolled & ordered ({vals}); empty npcs is a named gap",
    )

    # [8] turn gating: off-turn acts are named gaps (no die is rolled, state
    #  untouched); the DM fiat override is the only bypass
    who = enc["current"]
    others = [l for l in enc["initiative"] if l != who]
    off = d.ask("attack", {"campaign": cid, "actor": others[0],
                           "target": n1["label"]})
    st_after = d.ask("state", {"campaign": cid})
    _check(
        8,
        "_gap" in off and "turn" in off["_gap"]
        and st_after["encounter"]["current"] == who,
        f"turn gate: off-turn attack by '{others[0]}' refused by name (current: {who}), state untouched",
    )

    # [9] combat runs deterministically to a terminal state, 5e rules
    d.drive(cid)
    fin = d.ask("state", {"campaign": cid})
    status = fin["encounter"]["status"]
    npc_total = sum(1 for p in fin["encounter"]["participants"]
                    if p["kind"] == "monster")
    pc_total = sum(1 for p in fin["encounter"]["participants"]
                   if p["kind"] == "pc")
    dead_npcs = sum(1 for p in fin["encounter"]["participants"]
                    if p["kind"] == "monster" and not p["alive"])
    dead_pcs = sum(1 for p in fin["encounter"]["participants"]
                   if p["kind"] == "pc" and not p["alive"])
    _check(
        9,
        status in ("victory", "defeat")
        and ((status == "victory" and dead_npcs == npc_total) or
             (status == "defeat" and dead_pcs == pc_total)),
        f"combat to the finish: {status} (round {fin['encounter']['round']}, "
        f"{dead_npcs}/{npc_total} npc / {dead_pcs}/{pc_total} pc down) by the SRD rules",
    )

    # [10] terminal state is enforced; the DM brief is the table's own voice
    late = d.ask("end_turn", {"campaign": cid, "actor": fin["encounter"]["participants"][0]["label"]})
    brief = d.ask("dm_brief", {"campaign": cid})
    _check(
        10,
        bool("_gap" in late and status in late["_gap"]
             and brief.get("advice") and brief.get("party")),
        "terminal encounter: late action is a named gap; dm_brief reports state + advice",
    )

    # [11] scenes: structured card + prose; bad mood is a named gap
    sc1 = d.ask("scene", {"campaign": cid, "location": "the mill",
                          "time": "night", "weather": "clear", "mood": "calm"})
    bad_mood = d.ask("scene", {"campaign": cid, "location": "x",
                               "time": "x", "weather": "x", "mood": "rage"})
    _check(
        11,
        bool(sc1.get("mood") == "calm" and sc1.get("prose")
             and len(sc1.get("features", [])) >= 3
             and "_gap" in bad_mood and "unknown mood" in bad_mood["_gap"]),
        "scene: seeded features + prose (deterministic fields), bad mood is a named gap",
    )

    # [12] music: mood->mode pattern + real playable bytes
    mu = d.ask("music", {"campaign": cid, "mood": "triumph", "bars": 2,
                         "want_wav": True})
    wav = base64.b64decode(mu.get("wav_b64") or "")
    _check(
        12,
        mu.get("mode") == "mixolydian" and mu.get("bars") == 2
        and len(mu.get("chords", [])) == 8
        and wav[:4] == b"RIFF" and wav[8:12] == b"WAVE" and len(wav) > 10000,
        f"music: '{mu['mood']}' -> {mu['mode']} {mu['root']} at {mu['bpm']}bpm; "
        f"a real {len(wav)}-byte 16-bit WAV, synthesized in-process",
    )

    # [13] close: the record is promoted (the only thing that persists); the world dies.
    # (roll_dice sits here — between music and close — to keep the main table's
    #  op script byte-identical to the twin's; dice run through the campaign's
    #  seeded RNG: advantage = 2d20 keep-high)
    d20roll = d.ask("roll_dice", {"campaign": cid, "expr": "1d20", "adv": "advantage"})
    cl = d.ask("close_campaign", {"campaign": cid})
    recs = [a for a in s.stores()["dnd"].query(relation="campaign_record")]
    gone = d.ask("state", {"campaign": cid})
    hist = s.stores()["watcher"].query(subject=f"campaign-{cid}")
    _check(
        13,
        "_gap" not in cl
        and 1 <= d20roll.get("nat", 0) <= 20
        and d20roll.get("advantage") == "advantage"
        and d20roll.get("total") == d20roll.get("nat")
        and len(recs) == 1 and recs[0].status is EpistemicState.established
        and recs[0].context.data.get("outcome") == status
        and recs[0].provenance is not None
        and recs[0].provenance.source is not None
        and recs[0].provenance.source.uri.startswith("module://dnd/0.1.0/record/")
        and "_gap" in gone and "unknown campaign" in gone["_gap"]
        and len(hist) >= 15
        and all(a.status is EpistemicState.candidate for a in hist)
        and all(a.context.data.get("origin_module") == "dnd" for a in hist),
        "close: established campaign_record on the module board; the working world "
        "dies; the consumer history is cross-stamped candidates",
    )

    # [14] twin determinism: two FRESH spaces running the IDENTICAL clean
    # script produce byte-identical per-campaign histories (same content-
    # addressed id, same NPCs, same combat, same scene/music, same outcome).
    # This is the pure determinism proof, decoupled from the richer checks 3-13
    # (which add no-op/state polls that legitimately append extra history).
    def table_hist(space: Space, cid_: str) -> list[str]:
        return [
            json.dumps(
                {"id": x.id, "rel": x.relation.id,
                 "data": {k: v for k, v in sorted(x.context.data.items())}},
                sort_keys=True)
            for x in space.stores()["watcher"].query(subject=f"campaign-{cid_}")
        ]

    def run_table_script(driv: Drive) -> str:
        o = driv.ask("open_campaign", {"campaign": dict(_SPEC)})
        c = o["cid"]
        m1 = driv.ask("spawn_npc", {"campaign": c, "cr": 0.25})
        m2 = driv.ask("spawn_npc", {"campaign": c, "cr": 0.25})
        driv.ask("declare_encounter", {"campaign": c,
                                       "npcs": [m1["label"], m2["label"]],
                                       "location": "the mill", "time": "dusk",
                                       "mood": "tension"})
        driv.drive(c)
        driv.ask("scene", {"campaign": c, "location": "the mill",
                           "time": "night", "weather": "clear", "mood": "calm"})
        driv.ask("music", {"campaign": c, "mood": "triumph", "bars": 2,
                           "want_wav": True})
        driv.ask("roll_dice", {"campaign": c, "expr": "1d20", "adv": "advantage"})
        driv.ask("close_campaign", {"campaign": c})
        return c

    sa2, sb2 = Space(), Space()
    da2, db2 = Drive(sa2), Drive(sb2)
    ca = run_table_script(da2)
    cb = run_table_script(db2)
    ha, hb = table_hist(sa2, ca), table_hist(sb2, cb)
    _check(
        14,
        ca == cb and len(ha) >= 15 and ha == hb,
        f"twin determinism: two fresh spaces, identical script -> identical "
        f"campaign id ({ca}) and byte-identical table history ({len(ha)} ops)",
    )

    # [15] the rulebook: rule_lookup answers from the pinned SRD 5.2.1 with
    # verbatim spans — every returned slice re-checks against the pinned file
    # byte-for-byte, sections carry their own sha256, and a fresh module
    # instance reproduces the exact same citation (declared knowledge, not
    # state; no campaign needed).
    from kainos.dnd import rules as R

    text = R.srd_text()
    a_q = s._seats["dnd"].module.provide(
        "rule_lookup", {"query": "critical hits"}, s._seats["dnd"].board)[0]
    hits = a_q.context.data["hits"]
    a_s = s._seats["dnd"].module.provide(
        "rule_lookup", {"section": "Making an Attack"}, s._seats["dnd"].board)[0]
    sec = a_s.context.data["hits"][0]
    from kainos.codex.memory import InMemoryCodexStore
    from kainos.module.base import Board

    fresh = DndModule()
    fresh_board = Board(InMemoryCodexStore(), fresh.manifest)
    fresh.initialize(fresh_board)
    a_f = fresh.provide(
        "rule_lookup", {"query": "critical hits"}, fresh_board)[0]
    _check(
        15,
        a_q.status is EpistemicState.established and
        all(h["excerpt"] in text[h["chars"][0]:h["chars"][1]] for h in hits) and
        hashlib.sha256(
            text[sec["chars"][0]:sec["chars"][1]].encode()).hexdigest()
        == sec["sha256"] and
        "sha256" in a_q.context.data["pin"] and
        a_f.context.data["hits"][0]["citation"] == hits[0]["citation"],
        f"rule_lookup: verbatim span-cited SRD 5.2.1 (CC-BY) — {len(hits)} "
        f"search hits, section '{sec['section']}' sha-verified, fresh-module "
        "citation identical",
    )


    # [16] persistence: worlds outlive the process, byte-deterministic,
    # with exact RNG continuation (twin reloads roll identically).
    # Every provision is ledgered (op counter), so identity is checked at
    # the same ledger point: the reloaded world state must equal the live
    # world state, and two machines holding the same file must roll the
    # same next die.
    import os
    import tempfile
    from pathlib import Path

    from kainos.dnd import persist as P
    from kainos.dnd.serve import Host

    persist_ok = False
    with tempfile.TemporaryDirectory() as td1, \
            tempfile.TemporaryDirectory() as td2:
        os.environ["KAINOS_TABLE_HOME"] = td1
        h1 = Host()
        try:
            r = h1.route_post(
                "/campaigns",
                {"name": "Persistence Pin", "edition": "dnd-5e", "seed": 16})
            cid = r["cid"]
            h1.route_post(f"/campaigns/{cid}/pcs",
                          {"name": "Ozric", "class": "Fighter",
                           "level": 3, "race": "Human"})
            sp = h1.route_post(f"/campaigns/{cid}/npcs",
                               {"monster": "goblin", "count": 1})
            label = sp["npcs"][0]["label"]
            h1.route_post(f"/campaigns/{cid}/encounter",
                          {"npcs": [label], "location": "the bridge",
                           "time": "dusk"})
            h1.route_post(f"/campaigns/{cid}/attack",
                          {"actor": "Ozric", "target": label})
            h1.route_get(f"/campaigns/{cid}")  # ledger the final read
            f1 = (P.worlds_dir(Path(td1)) / f"{cid}.json").read_bytes()
            f1b = (P.worlds_dir(Path(td1)) / f"{cid}.json").read_bytes()
            same_file = f1 == f1b and len(f1) > 100
            # machine two: same home, fresh process-equivalent
            h2 = Host()
            s1 = json.dumps(h1.module.worlds()[cid].to_state(),
                            sort_keys=True)
            s2 = json.dumps(h2.module.worlds()[cid].to_state(),
                            sort_keys=True)
            same_state = s1 == s2
            d2 = h2.route_post(f"/campaigns/{cid}/dice", {"expr": "d20"})
            # machine three: a COPY of that world file, other home
            os.environ["KAINOS_TABLE_HOME"] = td2
            (Path(td2) / "worlds").mkdir(parents=True)
            (Path(td2) / "worlds" / f"{cid}.json").write_bytes(f1)
            h3 = Host()
            s3 = json.dumps(h3.module.worlds()[cid].to_state(),
                            sort_keys=True)
            d3 = h3.route_post(f"/campaigns/{cid}/dice", {"expr": "d20"})
            same_roll = json.dumps(d2, sort_keys=True) == \
                json.dumps(d3, sort_keys=True)
            persist_ok = (same_file and same_state and s3 == s2
                          and same_roll)
        finally:
            os.environ.pop("KAINOS_TABLE_HOME", None)
        _check(
        16,
        persist_ok,
        "persistence: world bytes deterministic, reloaded brief identical, "
        "RNG state continues exactly (twin reloads roll identically)")


    # [17] party seats: the declared sight of a player. Own sheet complete,
    # the other player's class hidden, no DM advice, your_turn honest, and
    # the join code resolves the table (and lists nothing when closed).
    seat_ok = False
    try:
        h = Host(persist=False)
        r = h.route_post("/campaigns",
                         {"name": "Seat Pin", "edition": "dnd-5e", "seed": 31})
        cid = r["cid"]
        h.route_post(f"/campaigns/{cid}/pcs",
                     {"name": "Ada", "class": "Fighter", "level": 3})
        h.route_post(f"/campaigns/{cid}/pcs",
                     {"name": "Bo", "class": "Wizard", "level": 3})
        sp = h.route_post(f"/campaigns/{cid}/npcs",
                          {"monster": "goblin", "count": 1})
        lab = sp["npcs"][0]["label"]
        h.route_post(f"/campaigns/{cid}/encounter", {"npcs": [lab]})
        v = h.route_get(f"/campaigns/{cid}/seat?name=Ada")
        own_ok = v["you"]["class"] == "Fighter" and "abilities" in v["you"]
        bo = next(x for x in v["party"] if x["label"] == "Bo")
        hidden_ok = bo == {"label": "Bo", "kind": "pc", "alive": True,
                           "you": False}
        dm_ok = "advice" not in v
        codes = {}
        for _ in range(8):
            vv = h.route_get(f"/campaigns/{cid}/seat?name=Ada")
            cur = vv["table"]["current"]
            codes[cur] = vv["your_turn"]
            if cur is None:
                break
            h.route_post(f"/campaigns/{cid}/end-turn", {"actor": cur})
        turn_ok = codes.get("Ada") is True
        rows = h.route_get("/campaigns")["campaigns"]
        row = next(x for x in rows if x["cid"] == cid)
        hit = h.route_get("/campaigns?join=" + row["code"])["campaigns"]
        join_ok = [x["cid"] for x in hit] == [cid]
        h.route_post(f"/campaigns/{cid}/close", {})
        join_ok = join_ok and \
            h.route_get("/campaigns?join=" + row["code"])["campaigns"] == []
        seat_ok = own_ok and hidden_ok and dm_ok and turn_ok and join_ok
    except Exception:  # noqa: BLE001 - reported as the check result
        seat_ok = False
    _check(
        17,
        seat_ok,
        "party seats: own sheet complete, other player's class hidden, no DM "
        "advice, your_turn honest, join code resolves the table (and not when "
        "closed)")

    return s


def run_checks() -> tuple[Space, int]:
    _RESULTS.clear()
    space = narrative()
    passed = sum(1 for _, ok, _ in _RESULTS if ok)
    return space, passed


class E7_DndExperiment:
    """Registered experiment: the module platform's DM (e7.dnd) — the module
    is the table (state, rules, dice, scenes, music); the host and the LLM
    boundary only trigger and narrate (ADR-0020/0021 extended)."""

    name = "e7.dnd"
    hypothesis = (
        "a module can be a fully-fledged deterministic D&D table: campaigns are "
        "content-addressed worlds whose RNG/party/NPCs/encounter live in the "
        "module's private working state; the 9-edition rule map and the "
        "hash-pinned open5e OGC pack are declared knowledge; the host only "
        "triggers declared capabilities (open/state/add_pc/spawn_npc/npc_sheet/"
        "declare_encounter/attack/end_turn/roll_dice/scene/music/dm_brief/"
        "close); combat runs per SRD 5.1 with named first-class rule gaps; "
        "scenes and synthesized music are deterministic; close promotes the "
        "established record and the world dies; a twin run reproduces the "
        "table op-for-op"
    )
    metric = "passed narrative checks (of 14)"
    threshold = "== 17"

    def run(self) -> Result:
        import os

        from kainos.harness.paths import default_results_dir
        from kainos.harness.runner import Result

        _, passed = run_checks()
        commit = os.environ.get("KAINOS_GIT_COMMIT", "unknown")
        ev = {
            "checks": [
                {"n": n, "ok": ok, "label": label} for n, ok, label in _RESULTS
            ],
            "note": ("ADR-0022/0023: the module is the table (DM/NPC/scene/"
                     "music), OGC pack + pinned SRD 5.2.1 rulebook with "
                     "span citations, host and LLM trigger/narrate only"),
            "commit": commit,
            "passed": passed == 17,
        }
        out = default_results_dir()
        out.mkdir(parents=True, exist_ok=True)
        evidence = out / "e7.dnd.evidence.json"
        evidence.write_text(json.dumps(ev, indent=1, sort_keys=True) + "\n")
        return Result(
            name=self.name,
            passed=passed == 17,
            value=float(passed),
            evidence=[evidence],
        )


def main() -> int:
    run_checks()
    passed = sum(1 for _, ok, _ in _RESULTS if ok)
    for n, ok, label in _RESULTS:
        mark = "PASS" if ok else "FAIL"
        print(f"  [{n:2d}/17] {mark} - {label}")
    if passed != 17:
        print(f"\ne7.dnd FAILED: {passed}/17")
        return 1
    print("\ne7.dnd CLEAN: 17/17 (the module is the table: DM/NPC/scene/music, "
          "deterministic, host+LLM trigger and narrate only)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
