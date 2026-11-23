"""D&D table module (ADR-0022) — unit tests.

Pins: the OGC pack (hash pin + citation-bearing lookups), the edition map,
the deterministic engine (dice, combat math, initiative, terminal states,
scene/music generation, close promotion), the rule gates (named CapabilityGaps,
never crashes), the session isolation, and the LLM boundary discipline (a
boundary that reads public cards and writes no state — and degrades
deterministically when no model is up).
"""

from __future__ import annotations

import hashlib
import json
import random
import urllib.parse
from typing import cast

import pytest

from kainos.codex.models import EpistemicState
from kainos.dnd import data as dndata
from kainos.dnd import engine as E
from kainos.dnd import llm as LLM
from kainos.dnd import module as M
from kainos.dnd.editions import (
    EDITION_ORDER,
    editions_map,
    playable_data_available,
)
from kainos.module.base import CapabilityGap
from kainos.module.bench import WatcherModule
from kainos.module.space import Space

# ── the OGC pack ───────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _isolated_table_home(tmp_path, monkeypatch) -> None:
    """Hosts persist worlds; tests never touch the real table home."""
    monkeypatch.setenv("KAINOS_TABLE_HOME", str(tmp_path / "table-home"))


def test_pack_verifies_against_manifest() -> None:
    ver = dndata.verify_pack()
    assert ver["ok"]
    assert ver["files_checked"] == 13
    assert not ver["mismatches"]


def test_pack_lookups_carry_source() -> None:
    g = dndata.DATA.monster("Goblin")
    assert g is not None and g["armor_class"] == 15
    assert g.get("document__title"), "every item must cite its OGC source"
    fb = dndata.DATA.spell("Fireball")
    assert fb is not None and fb["school"] == "Evocation"
    assert dndata.DATA.cls("Rogue") is not None
    assert set(dndata.DATA.classes_names()) >= {
        "Barbarian", "Fighter", "Wizard"}
    assert len(dndata.DATA.conditions_names()) >= 14
    assert len(dndata.DATA.monsters(cr=0.25)) > 5


def test_whole_pack_digest_is_stable() -> None:
    a = dndata.verify_pack()["whole_sha256"]
    b = dndata.verify_pack(expected=a)["whole_sha256"]
    assert a == b and a != ""
    assert dndata.verify_pack(expected=a)["ok"]
    assert not dndata.verify_pack(expected="0" * 64)["ok"]


def test_edition_map_covers_all_editions() -> None:
    m = editions_map()
    assert set(m) == set(EDITION_ORDER)
    assert len(EDITION_ORDER) == 9
    keys = {"od-and-d", "basic", "adnd-1e", "adnd-2e", "dnd-3e",
            "dnd-3.5", "dnd-4e", "essential", "dnd-5e"}
    assert set(m) == keys
    # every card has the four mechanical axes + a provenance line
    for c in m.values():
        assert c["resolution"] and c["abilities"] and c["combat"]
        assert c["progression"] and c["signature"] and c["source"]
    # only 5e has pack stat blocks (honest scope declaration)
    assert playable_data_available("dnd-5e")
    assert not playable_data_available("adnd-1e")


# ── the deterministic engine ───────────────────────────────────────────────


def test_dice_parse_and_roll() -> None:
    assert E.parse_dice("2d6+3") == (2, 6, 3)
    assert E.parse_dice("1d20-2") == (1, 20, -2)
    assert E.parse_dice("d4") == (1, 4, 0)
    with pytest.raises(ValueError):
        E.parse_dice("nonsense")
    rng = random.Random(9)
    r = E.roll_dice(rng, "2d6+3")
    assert r["total"] == sum(r["rolls"]) + 3
    assert all(1 <= x <= 6 for x in r["rolls"])
    adv = E.d20(rng, "advantage")
    dis = E.d20(random.Random(9), "disadvantage")
    assert adv.advantage == "advantage" and dis.advantage == "disadvantage"


def test_campaign_ids_content_addressed() -> None:
    a = E.campaign_id_for("N1", "dnd-5e", 1)
    b = E.campaign_id_for("N1", "dnd-5e", 1)
    c = E.campaign_id_for("N1", "dnd-5e", 2)
    d = E.campaign_id_for("N2", "dnd-5e", 1)
    assert a == b and a != c and a != d
    assert a.startswith("dnd-")


def test_pc_derives_from_class_data() -> None:
    rng = random.Random(5)
    pc = E.Pc("Test", "Fighter", 5, None, rng)
    assert len(pc.abilities) == 6
    assert pc.max_hp > 0 and pc.hp == pc.max_hp
    assert pc.prof == 2  # level 5 -> +2 proficiency (5e)
    assert isinstance(pc.ac, int) and pc.ac >= 10


def test_combat_math_and_terminal_states() -> None:
    rng = random.Random(77)
    pcs = [E.Pc("H", "Fighter", 5, None, rng)]
    tpl = dndata.DATA.monsters(cr=1)[0]
    npcs = [E.MonsterNpc(tpl, "Foe", ["test"])]
    enc = E.Encounter(rng, "t", "d", "c", "tension", pcs, npcs)
    # initiative order is sorted desc (ties broken deterministically)
    labels_in_order = [enc._actor(l).initiative or 0 for l in enc.turn]
    assert labels_in_order == sorted(labels_in_order, reverse=True)
    # a swing with advantage: the d20 roll is present, damage non-negative,
    # state consistent after the swing (self-attack is barred)
    cur = enc.current
    tgt = enc.pcs[0].label if cur == enc.npcs[0].label else enc.npcs[0].label
    with pytest.raises(E.TableRule):
        enc.attack(cur, cur)
    line = enc.attack(cur, tgt, 0, "advantage")
    assert line["d20"] in range(1, 21)
    assert line["damage"] >= 0
    assert (tgt in line["detail"]) or ("CRITICAL" in line["detail"])
    # drive to a terminal state (attack the nearest living non-self)
    for _ in range(200):
        if enc.status is not None:
            break
        cur = enc.current
        if not enc._actor(cur).alive:
            enc.end_turn(cur)
            continue
        foe = next((n.label for n in enc.npcs if n.alive), None)
        ally = next((p.label for p in enc.pcs if p.alive), None)
        target = next((x for x in (foe, ally) if x and x != cur), None)
        if target is None:
            enc.end_turn(cur)
            continue
        enc.attack(cur, target)
        if enc.status is None:
            enc.end_turn(cur)
    assert enc.status in ("victory", "defeat")
    # after terminal state, further actions are TableRule (named at the surface)
    who = enc.pcs[0].label
    with pytest.raises(E.TableRule):
        enc.end_turn(who)


def test_scene_and_music_are_seeded() -> None:
    c1 = E.scene_card(random.Random(3), "mill", "dusk", "rain", "tension")
    c2 = E.scene_card(random.Random(3), "mill", "dusk", "rain", "tension")
    assert c1 == c2
    assert E.scene_prose(c1) == E.scene_prose(c2)
    with pytest.raises(KeyError):
        E.scene_card(random.Random(1), "x", "x", "x", "rage")
    m1 = E.music_card(random.Random(4), "danger", bars=2, bpm=100)
    m2 = E.music_card(random.Random(4), "danger", bars=2, bpm=100)
    assert m1 == m2 and m1["mode"] == "locrian"
    assert len(m1["chords"]) == 8  # 2 bars x 4 chords
    wav = E.music_wav(m1)
    assert wav[:4] == b"RIFF" and wav[8:12] == b"WAVE" and len(wav) > 10000


# ── the module surface (host triggers, gaps are named) ────────────────────


def _host() -> tuple[Space, M.DndModule]:
    s = Space()
    s.install(M.DndModule())
    s.install(WatcherModule())
    s.grant("watcher", "dnd")
    return s, cast(M.DndModule, s._seats["dnd"].module)  # host holds its own table directly


def test_install_files_edition_knowledge() -> None:
    s, _ = _host()
    est = [a for a in s.stores()["dnd"].query()
           if a.status is EpistemicState.established]
    assert len([a for a in est if a.relation.id == "edition_rule"]) == 9
    assert len([a for a in est if a.relation.id == "pack_inventory"]) == 1


def _open(mod, board) -> str:
    assert isinstance(mod, M.DndModule)
    out = mod.provide("open_campaign", {
        "campaign": {"name": "T", "edition": "dnd-5e", "seed": 9}}, board)
    return out[0].context.data["cid"]


def test_open_missing_fields_are_named_gaps() -> None:
    s, mod = _host()
    board = s._seats["dnd"].board
    with pytest.raises(CapabilityGap, match="name, edition"):
        mod.provide("open_campaign", {"campaign": {}}, board)
    with pytest.raises(CapabilityGap, match="unknown edition"):
        mod.provide("open_campaign",
                    {"campaign": {"name": "X", "edition": "dnd-2.5e",
                                  "seed": 1}}, board)


def test_unknown_campaign_is_named_gap() -> None:
    s, mod = _host()
    board = s._seats["dnd"].board
    with pytest.raises(CapabilityGap, match="unknown campaign"):
        mod.provide("state", {"campaign": "dnd-nonexistent"}, board)


def test_combat_turn_gate_and_close_lifecycle() -> None:
    s, mod = _host()
    board = s._seats["dnd"].board

    def ask(cap: str, payload: dict) -> dict:
        # success path via the space (candidate facts land on the watcher)
        ix = s.ask("watcher", "dnd", cap, payload)
        assert ix.ok, f"{cap}: {ix.reason}" + (
            f" — {ix.gap.reason}" if ix.gap is not None else "")
        return s.stores()["watcher"].get(ix.assertion_ids[-1]).context.data

    cid = _open(mod, board)
    n1 = mod.provide("spawn_npc", {"campaign": cid, "cr": 0.25}, board)[0]
    label = n1.context.data["label"]
    # no party -> declare must be a named gap
    with pytest.raises(CapabilityGap, match="no player seated"):
        mod.provide("declare_encounter",
                    {"campaign": cid, "npcs": [label],
                     "location": "x", "time": "x", "weather": "x",
                     "mood": "x"}, board)
    ask("add_pc", {"campaign": cid,
                   "pc": {"name": "Solo", "class": "Monk", "level": 2}})
    ask("declare_encounter",
        {"campaign": cid, "npcs": [label], "location": "x",
         "time": "x", "weather": "x", "mood": "tension"})
    # duplicate declare is a gap
    with pytest.raises(CapabilityGap, match="already live"):
        mod.provide("declare_encounter",
                    {"campaign": cid, "npcs": [label], "location": "x",
                     "time": "x", "weather": "x", "mood": "x"}, board)
    who = ask("state", {"campaign": cid})
    cur = who["encounter"]["current"]
    other = next(l for l in who["encounter"]["initiative"] if l != cur)
    # off-turn attack is a named gap
    with pytest.raises(CapabilityGap, match="turn"):
        mod.provide("attack", {"campaign": cid, "actor": other,
                               "target": label}, board)
    # close (via the space, so the watcher history is stamped): the record is
    # promoted (established, provenanced) and the world dies
    ask("close_campaign", {"campaign": cid})
    recs = [a for a in s.stores()["dnd"].query(relation="campaign_record")]
    assert len(recs) == 1
    assert recs[0].status is EpistemicState.established
    prov = recs[0].provenance
    src = prov.source if prov else None
    assert src is not None
    assert src.uri.startswith("module://dnd/0.1.0/record/")
    with pytest.raises(CapabilityGap, match="unknown campaign"):
        mod.provide("state", {"campaign": cid}, board)
    # and the requester (watcher) holds the cross-stamped history
    hist = s.stores()["watcher"].query(subject=f"campaign-{cid}")
    assert len(hist) >= 4
    assert all(a.status is EpistemicState.candidate for a in hist)
    assert all(a.context.data.get("origin_module") == "dnd" for a in hist)


def test_two_campaigns_do_not_bleed() -> None:
    s, mod = _host()
    board = s._seats["dnd"].board
    c1 = _open(mod, board)  # seed 9
    out = mod.provide(
        "open_campaign",
        {"campaign": {"name": "T2", "edition": "dnd-5e", "seed": 9}}, board)
    c2 = out[0].context.data["cid"]
    assert c1 != c2
    mod.provide("add_pc",
                {"campaign": c1,
                 "pc": {"name": "A", "class": "Bard", "level": 1}}, board)
    e1 = mod.provide("state", {"campaign": c1}, board)[0].context.data
    e2 = mod.provide("state", {"campaign": c2}, board)[0].context.data
    assert [p["label"] for p in e1["party"]] == ["A"]
    assert e2["party"] == []
    # closing one leaves the other open
    mod.provide("close_campaign", {"campaign": c1}, board)
    e2b = mod.provide("state", {"campaign": c2}, board)[0].context.data
    assert e2b["campaign_info"]["state"] == "open"


# ── the LLM boundary (P2): reads public cards, writes no state ────────────


def test_llm_fallback_is_deterministic_and_card_bound() -> None:
    # force the template path (no model is up in tests)
    card = E.scene_card(random.Random(1), "cave", "night", "wind", "eerie")
    out = LLM.scene_prose(card, use_llm=False)
    assert out["source"] == "deterministic-template"
    again = LLM.scene_prose(card, use_llm=False)
    assert out["prose"] == again["prose"]  # same card -> same template prose
    # the prose stays inside the card's words
    assert card["location"].title().split()[0].capitalize() in out["prose"] or \
        "Cave" in out["prose"]
    sheet = {"name": "Gribb", "monster": "Goblin",
             "personality": ["owes a favor", "hums a song"]}
    line = LLM.npc_dialogue(sheet, "the door is jammed", use_llm=False)
    assert line["source"] == "deterministic-template"
    assert isinstance(line["line"], str) and line["line"].strip()
    mu = E.music_card(random.Random(2), "triumph")
    d = LLM.music_direction(mu, use_llm=False)
    assert "direction" in d and d["source"] == "deterministic-template"


def test_llm_probe_is_read_only_and_degrades() -> None:
    p = LLM.probe()
    assert p["up"] is False or isinstance(p.get("models"), list)
    # whatever the answer, the module never depends on it (the table runs
    # with the template; the probe is only reported to the API)
    assert "host" in p and "model" in p


def test_api_routes():
    """The pure route layer (serve.route_get/route_post) — no sockets."""
    from kainos.dnd.serve import ApiError, new_host
    h = new_host()
    o = h.route_post("/campaigns", {"name": "R", "edition": "dnd-5e",
                                    "seed": 1})
    cid = o["cid"]
    assert h.route_get(f"/campaigns/{cid}")["campaign_info"]["name"] == "R"
    n = h.route_post(f"/campaigns/{cid}/npcs", {"cr": 0.25})
    lab = n["npcs"][0]["label"]
    sh = h.route_get(f"/campaigns/{cid}/npcs/{urllib.parse.quote(lab)}")
    assert sh["monster"] and sh["source"]                      # cited sheet
    assert h.route_post(f"/campaigns/{cid}/dice",
                        {"expr": "1d20"})["expr"] == "1d20"
    assert "mode" in h.route_post(
        f"/campaigns/{cid}/music", {"mood": "danger"})
    assert "prose" in h.route_post(
        f"/campaigns/{cid}/scene",
        {"location": "x", "time": "y", "weather": "z", "mood": "calm"})
    for verb, path in (("GET", "/nope"),
                       ("POST", f"/campaigns/{cid}/nope"),
                       ("POST", "/campaigns/")):
        fn = h.route_get if verb == "GET" else h.route_post
        try:
            (fn(path) if verb == "GET" else fn(path, {}))
            raise AssertionError(f"{verb} {path} should 404")
        except ApiError as e:
            assert e.code == 404, e
    # a valid route against an unknown campaign is the module's named gap (400)
    try:
        h.route_get("/campaigns/deadbeef")
        raise AssertionError("expected the unknown-campaign gap")
    except ApiError as e:
        assert e.code == 400 and "unknown campaign" in e.msg
    # a rule violation surfaces as a typed 400, not a 500
    try:
        h.route_post(f"/campaigns/{cid}/attack", {"actor": "Nope", "target": "X"})
        raise AssertionError("expected the capability gap")
    except ApiError as e:
        assert e.code == 400 and "attack:" in e.msg
    assert "editions" in h.route_get("/editions")
    assert h.route_get("/health")["data"]["total_items"] == 6546


def test_rule_lookup_is_verbatim_and_pinned():
    """rule_lookup: the rulebook is declared knowledge — pinned spans."""
    from kainos.dnd import rules as R
    from kainos.dnd.serve import ApiError, new_host

    text = R.srd_text()
    assert R.pin()["sha256"] == hashlib.sha256(
        text.encode()).hexdigest()
    s = R.get("Making an Attack")
    assert s is not None
    assert text[s.start:s.end] == s.text  # verbatim slice
    assert s.sha256 == hashlib.sha256(s.text.encode()).hexdigest()

    h = new_host()
    r = h.route_get("/rules?q=critical hits")
    assert r["hits"] and all(
        hit["excerpt"] in text[hit["chars"][0]:hit["chars"][1]] for hit in r["hits"])
    assert "sha256" in r["pin"]
    exact = h.route_get("/rules?section=Combat")
    assert exact["hits"][0]["section"] == "Combat"
    assert exact["hits"][0]["text"] in text
    try:
        h.route_get("/rules?section=NoSuchThing")
        raise AssertionError("expected the unknown-section gap")
    except ApiError as e:
        assert e.code == 400 and "section matching" in e.msg
    try:
        h.route_get("/rules")
        raise AssertionError("expected a 400")
    except ApiError as e:
        assert e.code == 400


def test_cr_normalization_accepts_dnd_fractions():
    """CR matching: the pack stores floats; D&D thinks in '1/4' fractions."""
    assert len(dndata.DATA.monsters(cr=0.25)) > 0
    assert len(dndata.DATA.monsters(cr="1/4")) == len(dndata.DATA.monsters(cr=0.25))
    assert len(dndata.DATA.monsters(cr="1/8")) > 0
    assert dndata.DATA.monsters(cr="junk") == []          # never "everything"
    assert len(dndata.DATA.monsters(cr=None)) == 24       # default limit
    # module surface: spawn accepts the fraction a player would type
    from kainos.dnd.serve import new_host

    h = new_host()
    o = h.route_post("/campaigns", {"name": "crtest", "edition": "dnd-5e", "seed": 1})
    r = h.route_post(f"/campaigns/{o['cid']}/npcs", {"cr": "1/8"})
    assert r["npcs"][0]["label"]


def test_pwa_shell_and_list_campaigns():
    """The web surface: same-origin shell (content types!), manifest+sw,
    and the list capability the PWA's home screen uses."""
    from kainos.dnd.serve import new_host

    h = new_host()
    r = h.route_post("/campaigns", {"name": "PWATest", "edition": "dnd-5e",
                                    "seed": 3})
    listing = h.route_get("/campaigns")
    assert any(c["cid"] == r["cid"] and c["name"] == "PWATest"
               for c in listing["campaigns"])
    from kainos.dnd.serve import _static_file

    for rel, prefix in (
        ("index.html", b"<!doctype"),
        ("app.js", b"/*"),
        ("sw.js", b"/*"),
        ("styles.css", b"/*"),
        ("manifest.json", b"{"),
        ("icons/icon-192.png", b"\x89PNG"),
        ("icons/icon-maskable-512.png", b"\x89PNG"),
        ("icons/icon.svg", b"<svg"),
    ):
        got = _static_file(rel)
        assert got is not None, rel
        body, ctype = got
        assert body.startswith(prefix), rel
        assert ctype.startswith({
            "html": "text", "js": "text/jav", "css": "text/css",
            "json": "application/json", "png": "image/png",
            "svg": "image/svg",
        }[rel.rsplit(".", 1)[1]]), ctype
    assert _static_file("nope.html") is None
    assert _static_file("../pyproject.toml") is None  # no traversal
    mf = json.loads(_static_file("manifest.json")[0].decode())
    assert mf["webax"]["network"]["allowed"] == []     # honest offline claim


def test_close_outcome_semantics():
    """Close mid-combat is 'abandoned' — never reported as a loss."""
    from kainos.dnd.serve import new_host

    h = new_host()
    o = h.route_post("/campaigns", {"name": "S1", "edition": "dnd-5e", "seed": 2})
    c1 = h.route_post(f"/campaigns/{o['cid']}/close", {})
    assert c1.get("outcome", "concluded") in ("concluded",)  # no encounter

    o2 = h.route_post("/campaigns", {"name": "S2", "edition": "dnd-5e", "seed": 3,
                                     "pcs": [{"name": "P", "class": "Fighter", "level": 3}]})
    sp = h.route_post(f"/campaigns/{o2['cid']}/npcs", {"cr": "1"})
    h.route_post(f"/campaigns/{o2['cid']}/encounter",
                 {"npcs": [sp["npcs"][0]["label"]], "location": "x",
                  "time": "y", "weather": "z", "mood": "tension"})
    c2 = h.route_post(f"/campaigns/{o2['cid']}/close", {})
    assert c2["outcome"] == "abandoned"  # folded mid-combat, not a defeat

# ── the 3.5 rulebook volume (pinned SRD 3.5, OGL) ───────────────────────


def test_srd35_pin_verifies_and_spans_are_verbatim():
    """srd35: 87 pinned files, every section a verbatim slice of the doc."""
    from kainos.dnd import rules as R

    assert R.volumes() == ["srd521", "srd35"]
    pin = R.pin_for("srd35")
    assert pin["srd_version"] == "3.5" and pin["files"] == 87
    assert pin["license"].startswith("Open Game Content")
    assert "1.0a" in pin["license"]
    assert len(pin["source_commit"]) == 40

    doc = R.text_of("srd35")
    assert pin["sha256"] == hashlib.sha256(doc.encode()).hexdigest()
    secs = R.sections_of("srd35")
    assert len(secs) > 2000, f"expected a deep 3.5 corpus, got {len(secs)}"
    for s in (secs[0], secs[len(secs) // 2], secs[-1]):
        assert doc[s.start:s.end] == s.text          # verbatim slice
        assert s.sha256 == hashlib.sha256(
            s.text.encode()).hexdigest()
        assert s.citation.startswith("SRD 3.5, ")
    # get by file-qualified AND bare heading
    s = R.get_in("srd35", "THE BASICS / Dice")
    assert s is not None and doc[s.start:s.end] == s.text
    assert R.get_in("srd35", "Dice") is not None
    assert R.get_in("srd35", "NoSuchHeading") is None


def test_rule_lookup_routes_by_edition():
    """?edition=dnd-3.5 searches the 3.5 corpus; unknown edition is a gap."""
    from kainos.dnd.serve import ApiError, new_host

    h = new_host()
    r35 = h.route_rules("q=barter+price+alignment&edition=dnd-3.5")
    assert r35["hits"]
    assert all(x["citation"].startswith("SRD 3.5") for x in r35["hits"])
    assert "sha256" in r35["pin"] and r35["pin"]["srd_version"] == "3.5"
    r5 = h.route_rules("q=critical+hits&edition=dnd-5e")
    assert all(x["citation"].startswith("SRD 5.2.1") for x in r5["hits"])
    # default stays 5e (backward compatible)
    rdef = h.route_rules("q=critical+hits")
    assert all(x["citation"].startswith("SRD 5.2.1") for x in rdef["hits"])
    try:
        h.route_rules("q=anything&edition=dnd-4e")
        raise AssertionError("expected the no-pinned-rulebook gap")
    except ApiError as e:
        assert e.code == 400 and "no pinned rulebook" in e.msg


def test_editions_advertise_their_rulebook_pins():
    from kainos.dnd.serve import new_host

    h = new_host()
    ed = h.route_get("/editions")["editions"]
    assert ed["dnd-5e"]["rulebook"] is True
    assert ed["dnd-3.5"]["rulebook"] is True
    assert ed["dnd-4e"]["rulebook"] is False
    assert ed["dnd-3e"]["rulebook"] is False
    # stat-block depth stays 5e-only (3.5 is rulebook, not pack data)
    assert ed["dnd-5e"]["pack_data"] is True
    assert ed["dnd-3.5"]["pack_data"] is False

# ── party seats (declared sight) ─────────────────────────────────────────


def _seated_campaign(h) -> tuple[str, str, str]:
    """A campaign with two PCs + one goblin encounter; returns (cid, pc_a, pc_b)."""
    r = h.route_post("/campaigns",
                     {"name": "Seat Pin", "edition": "dnd-5e", "seed": 30})
    cid = r["cid"]
    h.route_post(f"/campaigns/{cid}/pcs",
                 {"name": "Ada", "class": "Fighter", "level": 3})
    h.route_post(f"/campaigns/{cid}/pcs",
                 {"name": "Bo", "class": "Wizard", "level": 3})
    sp = h.route_post(f"/campaigns/{cid}/npcs", {"monster": "goblin", "count": 1})
    g = sp["npcs"][0]["label"]
    h.route_post(f"/campaigns/{cid}/encounter", {"npcs": [g]})
    return cid, "Ada", "Bo"


def test_seat_view_is_declared_sight():
    from kainos.dnd.serve import Host

    h = Host()
    cid, ada, bo = _seated_campaign(h)
    v = h.route_get(f"/campaigns/{cid}/seat?name=Ada")
    # own sheet is complete
    assert v["seat"] == ada
    assert v["you"]["label"] == ada and v["you"]["class"] == "Fighter"
    assert "abilities" in v["you"]
    # the other player's sheet is THEIRS: label + alive, nothing else
    bo_row = next(p for p in v["party"] if p["label"] == bo)
    assert bo_row == {"label": bo, "kind": "pc", "alive": True, "you": False}
    # no DM advice, no rng, no private generation material
    assert "advice" not in v and "rng" not in v
    # the table is public
    enc = v["table"]
    assert enc and enc["participants" in enc and "combatants" or "combatants"]
    labels = {c["label"] for c in enc["combatants"]}
    assert {ada, bo} <= labels
    # your_turn is honest at every point of the wrap
    seen = set()
    for _ in range(6):
        vv = h.route_get(f"/campaigns/{cid}/seat?name=Ada")
        cur = vv["table"]["current"]
        if cur is None:  # encounter resolved during the wrap
            break
        seen.add((vv["your_turn"], cur))
        h.route_post(f"/campaigns/{cid}/end-turn", {"actor": cur})
    # ada must have been the acting side at least once in six wraps
    assert any(yt for yt, _ in seen)


def test_seat_unknown_player_is_named_gap():
    from kainos.dnd.serve import ApiError, Host

    h = Host()
    cid, _, _ = _seated_campaign(h)
    with pytest.raises(ApiError, match="not a seated player") as e:
        h.route_get(f"/campaigns/{cid}/seat?name=Ghost")
    assert e.value.code == 400


def test_join_code_filters_the_list():
    from kainos.dnd.serve import Host

    h = Host()
    cid, _, _ = _seated_campaign(h)
    rows = h.route_get("/campaigns")["campaigns"]
    row = next(r for r in rows if r["cid"] == cid)
    code = row["code"]
    assert code == cid[-6:].upper() and len(code) == 6
    hit = h.route_get(f"/campaigns?join={code}")["campaigns"]
    assert [r["cid"] for r in hit] == [cid]
    # lowercase code also works; a ghost code lists nothing (not an error)
    hit2 = h.route_get(f"/campaigns?join={code.lower()}")["campaigns"]
    assert [r["cid"] for r in hit2] == [cid]
    ghost = h.route_get("/campaigns?join=ZZZZZZ")["campaigns"]
    assert ghost == []
    # a closed table does not join
    h.route_post(f"/campaigns/{cid}/close", {})
    hit3 = h.route_get(f"/campaigns?join={code}")["campaigns"]
    assert hit3 == []
