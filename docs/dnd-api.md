# The D&D table — API reference (v0.1)

The table is **API-first**: JSON in, JSON out. No UI (it is deferred to the
owner). Everything the table says is a deterministic module fact; the prose
fields (scene prose, NPC lines, music direction, DM voice) come from the LLM
boundary when a **local** model is up (Ollama-compatible; never the cloud),
and from a deterministic template otherwise. The `prose_source` /
`llm_available` fields tell you which organ wrote the words.

Run the table:

```bash
PYTHONPATH=src python -m kainos.dnd.serve --port 8788
# the table is up: http://127.0.0.1:8788   (llm: {...probe...})
```

A campaign is **content-addressed**: the same `{name, edition, seed}`
always yields the same campaign id (`dnd-<12 hex>`), and re-opening it is
idempotent. All state is per-campaign and in-process; `close` files the
record and drops the world. CRs are accepted in player notation
(`"1/4"`, `"2"`) **or** floats (`0.25`) — the module normalizes both to
the pack's float CRs.

The same process also serves the **PWA shell** (`GET /`, `/sw.js`,
`/manifest.json`, `/icons/*`, `docs/deploy.md`): the installable UI is a
pure JSON client of these endpoints and knows no rules — the API is the
product.

## Endpoints

| Method | Path | Body | Returns |
|---|---|---|---|
| GET | `/health` | — | pack inventory + LLM probe |
| GET | `/editions` | — | the 9-edition rule map (+ `pack_data` flag per edition) |
| POST | `/campaigns` | `{name, edition, seed?, pcs?[]}` | the opened campaign (cid) |
| GET | `/campaigns` | — | the list of open campaigns (the PWA home screen) |
| GET | `/campaigns` | — | the campaign list (the PWA home screen) |
| GET | `/campaigns?join=CODE` | — (query) | the join flow: open campaigns with that table code (last six cid chars; closed tables never join) |
| GET | `/campaigns/<cid>` | — | the DM screen (the brief) |
| GET | `/campaigns/<cid>` | — | the DM screen (the brief) |
| GET | `/campaigns/<cid>/seat?name=…` | — | one player's **declared sight**: own full sheet, the public table (combatants, HP, turn, round), `your_turn`. Hidden from them: other players' classes, DM advice, the RNG |
| POST | `/campaigns/<cid>/pcs` | `{name, class?, level?, race?, abilities?}` | the seated player |
| POST | `/campaigns/<cid>/npcs` | `{cr?, kind?, name?, count?}` | generated NPCs (pack-derived, cited) |
| GET | `/campaigns/<cid>/npcs/<label>` | — | the NPC sheet (stats + personality + source) |
| POST | `/campaigns/<cid>/encounter` | `{npcs:[labels], location?, time?, weather?, mood?}` | the encounter (initiative order) |
| POST | `/campaigns/<cid>/attack` | `{actor, target, action?, adv?, by_dm_fiat?}` | the resolved swing (d20, hit, damage) |
| POST | `/campaigns/<cid>/end-turn` | `{actor, by_dm_fiat?}` | next actor / round rollover |
| POST | `/campaigns/<cid>/dice` | `{expr, adv?}` | the roll (campaign's seeded RNG) |
| POST | `/campaigns/<cid>/scene` | `{location, time, weather, mood, features?, llm?}` | scene card + prose |
| POST | `/campaigns/<cid>/music` | `{mood, bars?, bpm?, wav?, llm?}` | music card (+ 16-bit WAV base64 if `wav`) |
| POST | `/campaigns/<cid>/dm-voice` | `{llm?}` | DM-voice paragraph + the brief |
| POST | `/campaigns/<cid>/close` | — | the campaign record (outcome, census, ops) |
| GET | `/rules?q=…[&limit=n]` | — (query string) | ranked verbatim rulebook spans (SRD 5.2.1) |
| GET | `/` `/app.js` `/sw.js` … | — | the PWA shell (same origin; installable; `docs/deploy.md`) |
| GET | `/rules?section=…` | — (query string) | one exact section, verbatim + span + sha256 |

Errors are `400 {"error": "<named capability gap>"}` (the module's own
first-class rule violations: unknown campaign, off-turn act, encounter over,
bad mood/dice/class, …) or `404` for unknown paths. `500` is a loud, typed
boundary exception (should not happen on a healthy table).

### moods

`calm · wonder · tension · danger · melancholy · eerie · triumph`
— each maps to a musical mode (ionian/lydian/phrygian/locrian/aeolian/dorian/
mixolydian) and a scene vocabulary.

## A full session in curl

```bash
B=http://127.0.0.1:8788

# 1 — open the table (seed pins the whole world; pcs optional here or later)
CID=$(curl -s $B/campaigns -H 'content-type: application/json' -d '{
  "name": "Copper Line", "edition": "dnd-5e", "seed": 41,
  "pcs": [{"name": "Miren", "class": "Rogue", "level": 3}]
}' | python3 -c 'import json,sys; print(json.load(sys.stdin)["cid"])')
echo $CID

# 2 — spawn the opposition (cr 1/4, two of them; pack-derived + cited)
curl -s $B/campaigns/$CID/npcs -H 'content-type: application/json' \
  -d '{"cr": 0.25, "count": 2}'
# -> {"npcs": [{"label": "RathMorthe the Shadow Elf Warrior", "cr": "1/4",
#    "ac": 15, "max_hp": 11, "personality": [...], "source": "SRD 5.1", ...}, ...]}

# 3 — the room
curl -s $B/campaigns/$CID/scene -H 'content-type: application/json' -d '{
  "location": "the mill", "time": "dusk", "weather": "drizzle", "mood": "tension"}'
# -> {... "prose": "The Mill, dusk. Drizzle over it, and ...",
#    "prose_source": "deterministic-template"}

# 4 — the opening cue
curl -s $B/campaigns/$CID/music -H 'content-type: application/json' \
  -d '{"mood": "tension", "bars": 2, "wav": true}' > /tmp/cue.json
python3 -c 'import json,base64; open("/tmp/cue.wav","wb").write(
  base64.b64decode(json.load(open("/tmp/cue.json"))["wav_b64"]))'

# 5 — declare the encounter (initiative rolls + orders, SRD 5.1)
curl -s $B/campaigns/$CID/encounter -H 'content-type: application/json' -d '{
  "npcs": ["<label1>", "<label2>"],
  "location": "the mill", "time": "dusk", "weather": "drizzle", "mood": "tension"}'
# -> {"current": "GrimMir the Great Gray Owl", "round": 1,
#    "initiative": {...}, "participants": [...], ...}

# 6 — fight: the DM screen says who is current; attack in order
curl -s $B/campaigns/$CID/dm-voice -H 'content-type: application/json' -d '{}'
curl -s $B/campaigns/$CID/attack -H 'content-type: application/json' -d '{
  "actor": "<current>", "target": "<opposing label>"}'
# -> {"d20": 14, "hit": true, "damage": 6,
#    "detail": "Miren hits RathMorthe the Shadow Elf Warrior for 6", ...}
curl -s $B/campaigns/$CID/end-turn -H 'content-type: application/json' \
  -d '{"actor": "<current>"}'
# ... repeat per the screen (advantage: "adv": "advantage"; DM fiat off-turn:
#     "by_dm_fiat": true) until the encounter's status is victory|defeat.

# 7 — close: the record is promoted (established on the module board),
#    the working world dies.
curl -s $B/campaigns/$CID/close -X POST
# -> {"outcome": "victory", "pcs": [...], "npcs_spawned": [...], "ops": 37, ...}
```

## The capability map (module ↔ API)

The API is a thin router over the module's **declared capabilities** — the
manifest is the contract; the host carries no table logic):

| API | Capability | Board relation |
|---|---|---|
| POST /campaigns | `open_campaign` | `campaign_opened` |
| GET /campaigns/<cid>, POST /dm-voice | `state` / `dm_brief` | `campaign_state` / `dm_brief` |
| POST /pcs | `add_pc` | `pc_added` |
| POST /npcs | `spawn_npc` | `npc_spawned` |
| GET /npcs/<label> | `npc_sheet` | `npc_sheet` |
| POST /encounter | `declare_encounter` | `encounter_declared` |
| POST /attack | `attack` | `attack_resolved` |
| POST /end-turn | `end_turn` | `turn_ended` |
| POST /dice | `roll_dice` | `dice_rolled` |
| POST /scene | `scene` | `scene_card` |
| POST /music | `music` | `music_card` |
| GET /campaigns | `list_campaigns` | `campaign_list` |
| POST /close | `close_campaign` | `campaign_closed` (+ established `campaign_record` on the module board) |
| GET /rules | `rule_lookup` | `rule_cited` |

Between *modules* (not for the API host), the same capabilities are exposed
through the Space's consent mediation: a requester module is granted `dnd`,
asks, and every response lands on its board as a cross-stamped **candidate**
with `origin_module: dnd` — inspectable history without knowing any rules.

## The LLM boundary (swap-in narration)

Env (all optional, all local): `OLLAMA_HOST` (default
`http://127.0.0.1:11434`), `DND_LLM_MODEL` (default `llama3.2:3b` — any
stock 3–8B model that fits the laptop is fine), `DND_LLM_OFF=1` to force
templates. `GET /health` reports `llm: {up, host, model, models?}`. When
`up: true`, the `prose` / `line` / `direction` / `voice` fields are rendered
from the module's public cards by the model (the prompts are card-bound:
no hidden facts, no rules, no numbers); otherwise the deterministic
templates write them. Every prose field carries its `prose_source`
(`llm:<model>` or `deterministic-template`).

## The rulebook (verbatim, span-cited)

The module also *is the rulebook's citation layer*. Two corpora are pinned
in-repo and hash-verified at install (a broken pin hard-fails install, the
legal-doom discipline):

| Pack | Text | License | Used for |
|---|---|---|---|
| `data/dnd/open5e/` | 6,546 structured items (SRD 5.1 + OGL supplements) | OGL-1.0a | stat blocks, spells, classes, equipment (cited per item) |
| `data/dnd/srd521/` | the full SRD **5.2.1**, one 1.6 MB verbatim markdown | CC-BY-4.0 | rule *prose* for **5e** (span-cited per query) |
| `data/dnd/srd35/` | the full **Revised (v.3.5) SRD**, 87 pinned section files (5.9 MB) | OGL-1.0a | rule *prose* for **3.5** (span-cited per query) |

```bash
curl -s "$B/rules?q=advantage"                      # 5e by default
curl -s "$B/rules?section=Making an Attack"
curl -s "$B/rules?q=critical+hits&edition=dnd-3.5"  # the 3.5 rulebook
```

`GET /editions` advertises the pins honestly: `rulebook: true` for
`dnd-5e` and `dnd-3.5`, `false` for the rest (and `pack_data: true`
only for 5e — 3.5 has the rulebook, not yet stat-block depth).

Every response carries `citation` (`SRD 5.2.1, "Making an Attack" (chars
a:b of SRD_CC_v5.2.1.untouched.md, doc sha256 …)` — 3.5 the same shape,
measured in its section file), the section's own `sha256`, and the
volume pin (`pin.sha256`, source repo + commit) — so any quote the table
shows is checkable byte-for-byte against the pinned doc. The required CC
attribution lives in `data/dnd/srd521/LICENSE.md`; the 3.5 OGL legal
information is `data/dnd/srd35/basic-rules-and-legal/legal-information.md`
(with the pin note in `data/dnd/srd35/LICENSE.md`).

## Honesty notes

- Stat blocks, spells, classes, equipment come from the **pinned open5e
  OGC pack** (SRD 5.1 + OGL supplements; see `data/dnd/open5e/LICENSES.md`
  and `manifest.json`); every card cites its source document.
- Monsters whose stat block lacks parsed actions get a **derived** basic
  attack (flagged `"derived": true`) — declared, not invented-as-pack.
- The all-editions map (`GET /editions`) is mechanics-level for the pre-5e
  editions (their product text is not OGC); 5e is the deep, playable layer.
  Rulebook prose is pinned for **5e (SRD 5.2.1, CC-BY-4.0)** and **3.5
  (Revised SRD, OGL-1.0a)**; 3.5 stat-block depth is the tracked next
  data layer (the rulebook alone makes 3.5 citations real).
- D&D, Advanced D&D, and the d20 marks belong to their owners; this product
  is Open Game Content under the OGL/CC terms above plus an MIT engine.
