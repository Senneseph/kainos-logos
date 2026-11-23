"""The DETERMINISTIC campaign world (the module's private state).

Nothing here touches the wall clock or an unseeded RNG: a Campaign is
seeded once (content-addressed, like the Pazaak session id) and every
operation advances exactly one campaign-local RNG in a declared order.
Twin campaigns with the same operations byte-match. The LLM boundary
(llm.py) only READS the public surface cards rendered from here — it never
writes state and is never consulted for a number.

5e combat follows SRD 5.1 (the pinned open5e pack): attack = d20 + bonus vs
AC (nat 20 always hits and crits; nat 1 always misses), crit = double damage
dice, initiative = d20 + DEX, death saves at 0 HP, death at 3 failures.
"""
from __future__ import annotations

import hashlib
import json
import math
import random
import re
import struct
import wave
from dataclasses import dataclass, field
from typing import Any

from . import data as dndata

DATA = dndata.DATA

# 5e XP by CR (DMG xp table — mechanics, not product text)
XP_BY_CR = {0: 50, "1/8": 10, "1/4": 25, "1/2": 50, 1: 200, 2: 450, 3: 700,
            4: 1100, 5: 1800, 6: 2300, 7: 2900, 8: 3900, 9: 5000, 10: 5900,
            11: 7200, 12: 8400, 13: 10000, 14: 11500, 15: 13000, 16: 15000,
            17: 18000, 18: 21000, 19: 25000, 20: 30000, 21: 33000, 22: 36000,
            23: 40000, 24: 45000, 25: 50000, 26: 55000, 27: 60000, 28: 65000,
            29: 70000, 30: 75000}


def _xp_for_cr(cr: Any) -> int:
    if isinstance(cr, str):
        if cr in XP_BY_CR:
            return XP_BY_CR[cr]
        a, b = cr.split("/")
        return int(int(a) / int(b) * 50)  # fractional: 1/8=10 ... 3/4=37.5->37
    try:
        return XP_BY_CR.get(int(cr), 50 * int(cr) or 50)
    except (ValueError, TypeError):
        return 50


# ── dice ─────────────────────────────────────────────────────────────────

_DICE_RE = re.compile(r"^\s*(\d*)\s*d\s*(\d+)(?:\s*([+-])\s*(\d+))?\s*$", re.IGNORECASE)


def parse_dice(expr: str) -> tuple[int, int, int]:
    m = _DICE_RE.match(expr)
    if not m:
        raise ValueError(f"bad dice expression {expr!r} (expected e.g. '2d6+3')")
    n, sides, sign, mod = m.group(1) or "1", m.group(2), m.group(3), m.group(4)
    return int(n), int(sides), (1 if sign != "-" else -1) * int(mod or 0)


def roll_dice(rng: random.Random, expr: str) -> dict:
    n, sides, mod = parse_dice(expr)
    if not (1 <= n <= 100 and 2 <= sides <= 1000):
        raise ValueError(f"dice bounds exceeded in {expr!r}")
    rolls = [rng.randint(1, sides) for _ in range(n)]
    return {"expr": expr, "rolls": rolls, "total": sum(rolls) + mod}


@dataclass
class D20:
    total: int
    nat: int
    advantage: str  # "none" | "advantage" | "disadvantage"


def d20(rng: random.Random, adv: str = "none") -> D20:
    if adv not in ("none", "advantage", "disadvantage"):
        raise ValueError(f"bad advantage flag {adv!r}")
    if adv == "advantage":
        a, b = rng.randint(1, 20), rng.randint(1, 20)
        return D20(max(a, b), max(a, b), adv)
    if adv == "disadvantage":
        a, b = rng.randint(1, 20), rng.randint(1, 20)
        return D20(min(a, b), min(a, b), adv)
    a = rng.randint(1, 20)
    return D20(a, a, "none")


def _mod(score: int) -> int:
    return (score - 10) // 2


# ── deterministic name/word generators ───────────────────────────────────

_SYL = ["ka", "rath", "bel", "thor", "mir", "dun", "grel", "sol", "vex", "nor",
        "ash", "fen", "dra", "mor", "cel", "grim", "tor", "il", "an", "esh"]
_EPI = ["-", "the", " of", "’s"]  # name tails
_GIVEN = ["Aldric", "Brenna", "Cassius", "Dara", "Edric", "Fenn", "Greta", "Hawk",
          "Isolde", "Jorian", "Kessa", "Lorcan", "Miren", "Nyx", "Orin", "Perrin",
          "Quill", "Rhea", "Sable", "Tamsin", "Ulf", "Vesper", "Wren", "Xan"]
_SURE = ["Blackbriar", "Copper", "Duskwood", "Emberfall", "Fallow", "Grimhollow",
         "Harrow", "Ithil", "Kestrel", "Lockemont", "Moor", "Needle", "Oakenshield",
         "Palfrey", "Quarrystone", "Ravenscar", "Silverleaf", "Thorn", "Underhill",
         "Vale", "Wolfsbane", "Yarrow"]
_PLACES = ["mill", "crossroads", "bridge", "hollow", "gate", "stead", "ford",
           "watch", "hold", "deep", "spire", "den", "shrine", "pit", "rookery"]


def gen_name(rng: random.Random, n: int = 2) -> str:
    parts = [rng.choice(_SYL).capitalize() for _ in range(n)]
    tail = "" if rng.random() < 0.7 else rng.choice(_EPI)
    return "".join(parts) + tail


# ── actors ───────────────────────────────────────────────────────────────


@dataclass
class Actor:
    label: str
    kind: str  # "pc" | "monster"
    hp: int
    max_hp: int
    ac: int
    alive: bool = True
    conditions: list[str] = field(default_factory=list)
    death_fails: int = 0
    death_saves_ok: int = 0
    # shared by every combatant (set by the Encounter at declaration)
    initiative: int | None = None
    # kind-specific slots with safe defaults so the union type-checks:
    # PCs carry abilities/prof, monsters carry the OGC template.
    abilities: dict[str, int] = field(default_factory=dict)
    template: dict | None = None
    prof: int = 0

    def snap(self) -> dict:
        return {"label": self.label, "kind": self.kind, "hp": max(0, self.hp),
                "max_hp": self.max_hp, "ac": self.ac, "alive": self.alive,
                "conditions": list(self.conditions)}

    def dex_mod(self) -> int:
        if self.abilities:
            return _mod(self.abilities.get("dexterity", 10))
        tpl = self.template or {}
        return _mod(int(tpl.get("dexterity") or 10))

    def check_mod(self, ability: str) -> int:
        """Base check modifier (monsters use the raw ability mod; PCs
        override with proficiency handling)."""
        return _mod(self.abilities.get(ability, 10)) if self.abilities else \
            _mod(int((self.template or {}).get(ability) or 10))


class Pc(Actor):
    def __init__(self, name: str, cls: str, level: int, race: str | None,
                 rng: random.Random, abilities: dict[str, int] | None = None):
        self.name = name
        self.cls = cls
        self.level = level
        self.race = race
        if abilities is None:
            abilities = {}
            for ab in ("strength", "dexterity", "constitution", "intelligence",
                       "wisdom", "charisma"):
                four = sorted((rng.randint(1, 6) for _ in range(4)), reverse=True)
                abilities[ab] = sum(four[:3])
        c = DATA.cls(cls) if cls else None
        c = c or {}
        m = re.search(r"(\d*)d(\d+)", c.get("hit_dice") or "d10")
        die = int(m.group(2)) if m else 10
        base = re.match(r"(\d+)", c.get("hp_at_1st_level") or "")
        base_hp = int(base.group(1)) if base else die // 2 + 1
        con = max(0, _mod(abilities["constitution"]))
        hp = base_hp + con + sum(int(rng.randint(1, die)) + con for _ in range(level - 1))
        dex_mod = _mod(abilities["dexterity"])
        ac = max(10, 10 + dex_mod)
        super().__init__(label=name, kind="pc", hp=hp, max_hp=hp, ac=ac,
                         abilities=abilities)  # super FIRST: the dataclass
        self.prof = min(5, 1 + (level - 1) // 4)  # __init__ RESETS base fields
        self.skills = c.get("prof_skills") or []  # that were passed as kwargs

    def snap(self) -> dict:
        base = super().snap()
        base.update({"abilities": dict(self.abilities), "class": self.cls,
                     "level": self.level, "race": self.race, "prof": self.prof})
        return base

    def check_mod(self, ability: str) -> int:
        return _mod(self.abilities[ability]) + (self.prof if _skill_for(ability) in self.skills else 0)


def _skill_for(ability: str) -> str:
    return {
        "strength": "Athletics", "dexterity": "Acrobatics", "constitution": "",
        "intelligence": "Arcana", "wisdom": "Insight", "charisma": "Performance",
    }.get(ability, ability)


class MonsterNpc(Actor):
    def __init__(self, template: dict, name: str, personality: list[str]):
        self.name = name
        self.personality = personality
        cr = template.get("cr")
        hp = template.get("hit_points")
        if hp is None:
            hp = _hp_from_die(template.get("hit_dice") or "1d6", 0)
        super().__init__(label=f"{name} the {template.get('name')}",
                         kind="monster", hp=int(hp), max_hp=int(hp),
                         ac=int(template.get("armor_class") or 10),
                         conditions=list(template.get("condition_immunities") or []),
                         template=template)  # super FIRST: the dataclass
        self.cr = cr                        # __init__ RESETS base fields
        self.xp = _xp_for_cr(cr)            # that were passed as kwargs

    def actions(self) -> list[dict]:
        """The actions this monster may take in the engine. Pack-parsed
        actions are authoritative; some OGC stat blocks carry their attacks
        as free text only — those get a DERIVED basic attack (declared as
        derived on every card that shows it, never passed off as pack data)."""
        parsed = (self.template or {}).get("actions") or []
        if parsed:
            return parsed
        st = int((self.template or {}).get("strength") or 10)
        return [{"name": "Basic attack (derived)", "derived": True,
                 "attack_bonus": 2 + _mod(st), "damage_dice": "1d6",
                 "damage_bonus": _mod(st)}]

    def snap(self) -> dict:
        tpl = self.template or {}
        base = super().snap()
        base.update({"monster": tpl.get("name"), "cr": str(self.cr),
                     "xp": self.xp, "personality": list(self.personality),
                     "source": dndata._src(tpl)})
        return base


def _hp_from_die(hp: str, con_mod: int) -> int:
    m = re.match(r"(\d+)d(\d+)(?:\s*\+\s*(\d+))?", hp)
    if not m:
        return 10
    n, s, bonus = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
    return n * (s // 2 + 1) + bonus + n * max(0, con_mod)


# ── the encounter ────────────────────────────────────────────────────────


class TableRule(Exception):
    """A rule violation inside the world (the module translates it into a
    first-class CapabilityGap at the surface)."""


class Encounter:
    def __init__(self, rng: random.Random, location: str, time: str,
                 weather: str, mood: str, pcs: list, npcs: list[MonsterNpc]):
        self.rng = rng
        self.location = location
        self.time = time
        self.weather = weather
        self.mood = mood
        self.pcs = pcs
        self.npcs = npcs
        self.round = 0
        self.turn: list[str] = []
        self.turn_idx = 0
        self.log: list[dict] = []
        self.status: str | None = None  # "victory" | "defeat" | None
        for a in [*pcs, *npcs]:
            a.initiative = d20(rng).total + a.dex_mod()
        # order: initiative desc; tie -> higher dex; tie -> pc first; tie -> name
        def key(a: Actor):
            return (-(a.initiative or 0), -a.dex_mod(),
                    0 if a.kind == "pc" else 1, a.label)
        self.turn = [a.label for a in sorted([*pcs, *npcs], key=key)]
        self.round = 1
        self._init_line()
    def _init_line(self) -> None:
        self.log.append({"round": 1, "actor": "—", "what":
                         "encounter begins", "detail":
                         "initiative: " + ", ".join(
                             f"{l} ({self._actor(l).initiative})" for l in self.turn)})

    # actors
    def _actor(self, label: str) -> Actor:
        for a in [*self.pcs, *self.npcs]:
            if a.label == label:
                return a
        raise KeyError(f"no combatant {label!r}")

    @property
    def current(self) -> str:
        return self.turn[self.turn_idx % len(self.turn)]

    def _living_turns(self) -> list[str]:
        return [l for l in self.turn if self._actor(l).alive]

    def _advance(self, from_idx: int) -> None:
        """Move to the next living actor; a full wrap increments the round.
        Dead actors are skipped (their turn passes)."""
        for step in range(1, len(self.turn) + 1):
            i = (from_idx + step) % len(self.turn)
            if self._actor(self.turn[i]).alive:
                self.turn_idx = i
                if from_idx + step >= len(self.turn):
                    self.round += 1
                    self.log.append({"round": self.round, "actor": "—",
                                     "what": "round begins", "detail":
                                     f"round {self.round} begins"})
                return
        raise TableRule("no living combatants left to act")

    def attack(self, src: str, dst: str, action_idx: int = 0,
               adv: str = "none") -> dict:
        a, t = self._actor(src), self._actor(dst)
        if a.label == t.label:
            raise TableRule(f"{src} cannot attack itself")
        if self.status is not None:
            raise TableRule(f"the encounter is over ({self.status})")
        if not a.alive:
            raise TableRule(f"{src} is not acting (down)")
        if not t.alive:
            raise TableRule(f"{t.label} is already down")
        if isinstance(a, MonsterNpc):
            acts = a.actions()
            if action_idx >= len(acts):
                raise TableRule(f"{src} has {len(acts)} action(s), not index {action_idx}")
            atk = acts[action_idx]
            bonus = atk.get("attack_bonus") or 0
            die_expr = atk.get("damage_dice") or "1d6"
            dmg_bonus = atk.get("damage_bonus") or 0
            label = atk.get("name")
        else:
            bonus = a.prof + a.check_mod("strength")  # weapon attack, simple
            die_expr = "1d8"
            dmg_bonus = a.check_mod("strength")
            label = f"{src}'s weapon"
        roll = d20(self.rng, adv)
        hit = (roll.nat == 20) or (roll.nat != 1 and roll.total + bonus >= t.ac)
        crit = roll.nat == 20
        n, sides, m = parse_dice(die_expr)
        dmg = sum(self.rng.randint(1, sides) for _ in range(n * (2 if crit else 1))) + m * (2 if crit else 1) + dmg_bonus
        if hit:
            t.hp -= dmg
            if t.hp <= 0:
                t.hp = 0
                t.death_fails = 3  # monsters & PCs at 0 and below: the SRD's
                # instant-death-for-monsters rule (monsters); PCs get death
                # saves — for v1 both drop and the encounter resolves.
                t.alive = False
            outcome = (f"CRITICAL! {src} hits {t.label} for {dmg}" if crit
                       else f"{src} hits {t.label} for {dmg}")
        else:
            outcome = f"{src} misses {t.label} (rolls {roll.total}, needs {t.ac - bonus})"
        line = {"round": self.round, "actor": src, "what": f"attack ({label})",
                "d20": roll.total, "advantage": roll.advantage, "hit": hit,
                "damage": dmg if hit else 0, "detail": outcome}
        self.log.append(line)
        self._check_end()
        return line

    def end_turn(self, src: str) -> dict:
        if self.status is not None:
            raise TableRule(f"the encounter is over ({self.status})")
        self._actor(src)  # must exist (KeyError -> module gap)
        self._advance(self.turn_idx)
        line = self.log[-1] if self.log[-1]["what"] == "round begins" else {
            "round": self.round, "actor": src, "what": "turn ends",
            "detail": f"next: {self.current}"}
        self.log.append(line)
        return line

    def _check_end(self) -> None:
        if all(not n.alive for n in self.npcs):
            self.status = "victory"
            total = sum(n.xp for n in self.npcs)
            self.log.append({"round": self.round, "actor": "—", "what": "encounter ends",
                             "detail": f"VICTORY — all foes down (xp ≈ {total})"})
        elif all(not p.alive for p in self.pcs):
            self.status = "defeat"
            self.log.append({"round": self.round, "actor": "—", "what": "encounter ends",
                             "detail": "DEFEAT — the party is down"})

    def snap(self) -> dict:
        return {"status": self.status, "round": self.round,
                "current": None if self.status else self.current,
                "initiative": {l: self._actor(l).initiative for l in self.turn},
                "participants": [a.snap() for a in [*self.pcs, *self.npcs]],
                "log_tail": self.log[-8:], "log_len": len(self.log)}


# ── scenes & music ───────────────────────────────────────────────────────

_MOODS: dict[str, dict[str, Any]] = {
    "calm": {"mode": "ionian", "desc": "open, unhurried", "words": ["dappled light", "distant bells", "warm stone", "settled dust"]},
    "wonder": {"mode": "lydian", "desc": "vast, luminous", "words": ["light falling like water", "air that hums", "edges of the unknown", "something immense"]},
    "tension": {"mode": "phrygian", "desc": "coiled, breathless", "words": ["a held breath", "shadows that lean", "the creak one floor up", "knuckles white"]},
    "danger": {"mode": "locrian", "desc": "bristling, close", "words": ["wet grass and iron", "eyes in the dark", "a sound that was not wind", "no good places to hide"]},
    "melancholy": {"mode": "aeolian", "desc": "low, grey, patient", "words": ["rain on roof-tiles", "a door left open", "names on a wall", "the road home"]},
    "eerie": {"mode": "dorian", "desc": "wrong in a small way", "words": ["candle-smoke standing still", "a clock that runs backward", "footprints that don't pair", "cold air where none should be"]},
    "triumph": {"mode": "mixolydian", "desc": "bright, swelling", "words": ["banners catching wind", "laughter over steel", "the hall full of voice", "sun back over the ridge"]},
}
_ROOTS = [0, 2, 4, 7, 10, 1, 3, 6, 8, 11]  # semitone offsets for the seeded root
_SCALE_STEPS = {  # semitone content of the modes
    "ionian": [0, 2, 4, 5, 7, 9, 11], "dorian": [0, 2, 3, 5, 7, 9, 10],
    "phrygian": [0, 1, 3, 5, 7, 8, 10], "lydian": [0, 2, 4, 6, 7, 9, 11],
    "mixolydian": [0, 2, 4, 5, 7, 9, 10], "aeolian": [0, 1, 3, 5, 7, 8, 10],
    "locrian": [0, 1, 3, 5, 6, 8, 10],
}
_PROG = {  # chord degrees per mood (1-based scale degrees), 2 chords/bar
    "calm": [1, 4, 1, 5], "wonder": [1, 4, 6, 5], "tension": [2, 1, 4, 2],
    "danger": [1, 7, 1, 5], "melancholy": [6, 2, 5, 1], "eerie": [2, 5, 1, 4],
    "triumph": [1, 5, 6, 4],
}
_NOTES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def scene_card(rng: random.Random, location: str, time: str, weather: str,
               mood: str, features: list[str] | None = None) -> dict:
    if mood not in _MOODS:
        raise KeyError(f"unknown mood {mood!r}; valid: {', '.join(_MOODS)}")
    m = _MOODS[mood]
    picks = rng.sample(m["words"], k=2 if len(features or []) else 3)
    return {"location": location, "time_of_day": time, "weather": weather,
            "mood": mood, "mood_desc": m["desc"], "features":
            list(features or []) + picks, "source": "module scene generator "
            "(deterministic, seeded)"}


def scene_prose(card: dict) -> str:
    """Deterministic 2-3 sentence template prose from the card (fallback;
    the LLM boundary can replace this when a local model is up)."""
    feats = ", ".join(card["features"][:3])
    return (f"{card['location'].title()}, {card['time_of_day']}. "
            f"{card['weather'].capitalize()} over it, and {feats}. "
            f"The air is {card['mood_desc']} — {card['mood']}.")


def _triad(root: int, scale: list[int], deg: int) -> list[int]:
    """Diatonic triad on scale degree `deg` (1-based), ascending from `root`."""
    pos = (deg - 1) % len(scale)
    notes = []
    for k in (0, 2, 4):
        step = scale[(pos + k) % len(scale)]
        octs = (pos + k) // len(scale)
        notes.append((root + octs * 12 + step) % 12)
    return notes


def music_card(rng: random.Random, mood: str, bars: int = 2,
               bpm: int = 92) -> dict:
    if mood not in _MOODS:
        raise KeyError(f"unknown mood {mood!r}; valid: {', '.join(_MOODS)}")
    if not (1 <= bars <= 16 and 40 <= bpm <= 200):
        raise ValueError(f"bad bars/bpm: {bars}/{bpm}")
    mode = _MOODS[mood]["mode"]
    scale = _SCALE_STEPS[mode]
    root = _ROOTS[rng.randrange(len(_ROOTS))]
    prog = _PROG[mood]
    chords = [_triad(root, scale, deg)
              for _bar in range(bars) for deg in prog]
    arp = [x for chord in chords for x in (chord[0], chord[2], chord[1], chord[2])]
    bass = [c[0] for c in chords]
    return {"mood": mood, "mode": mode, "root": _NOTES[root], "bpm": bpm,
            "bars": bars,
            "chords": [[_NOTES[x] for x in c] for c in chords],
            "arp": [_NOTES[x % 12] for x in arp],
            "bass": [_NOTES[x % 12] for x in bass],
            "arp_midi": arp, "bass_midi": bass,
            "source": "deterministic pattern generator (seeded)"}


def music_wav(card: dict) -> bytes:
    """Synthesize the pattern: triangle-wave arps over a sine bass.
    Stdlib-only (wave + struct), 22050 Hz 16-bit mono."""
    import io

    rate = 22050
    eighth = 60.0 / card["bpm"] / 2

    def freq(m: int) -> float:
        return 440.0 * (2 ** ((m - 69) / 12))

    def tri(t: float, f: float) -> float:  # triangle wave, period 1/f
        p = (t * f) % 1.0
        return 1.0 - 4.0 * abs(p - 0.5)

    arp_midi = [m + 52 for m in card["arp_midi"]]   # register: ~middle C
    bass_midi = [m + 36 for m in card["bass_midi"]]  # register: low
    n_eighth = len(arp_midi)
    total = n_eighth * eighth
    buf = bytearray()
    for i in range(int(rate * total)):
        t = i / rate
        k = int(t / eighth)
        if k < n_eighth:
            f = freq(arp_midi[k])
            decay = max(0.0, 1.0 - (t - k * eighth) / eighth) ** 0.7
            v = 0.40 * tri(t, f) * (0.55 + 0.45 * decay)
            bk = k // 4
            if bk < len(bass_midi):
                v += 0.22 * math.sin(2 * math.pi * freq(bass_midi[bk]) * t)
        else:
            v = 0.0
        buf += struct.pack("<h", int(max(-1.0, min(1.0, v)) * 30000))
    w = io.BytesIO()
    with wave.open(w, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(bytes(buf))
    return w.getvalue()


# ── world (de)serialization — deterministic, rng state round-trips ──────

_ACTOR_FIELDS = ("label", "kind", "hp", "max_hp", "ac", "alive", "conditions",
                 "death_fails", "death_saves_ok", "initiative", "abilities",
                 "prof")


def actor_to_state(a: Actor) -> dict:
    d = {k: getattr(a, k) for k in _ACTOR_FIELDS}
    d["conditions"] = list(d["conditions"])
    d["abilities"] = dict(d["abilities"])
    if isinstance(a, Pc):
        d.update(pc_cls=a.cls, pc_level=a.level, pc_race=a.race,
                 pc_name=a.name, pc_skills=list(a.skills))
    else:
        m = a  # narrowed for attr reads
        assert isinstance(m, MonsterNpc)
        d.update(npc_template=m.template, npc_name=m.name,
                 npc_personality=list(m.personality), npc_cr=m.cr)
    return d


def actor_from_state(d: dict) -> Actor:
    a: Actor
    if "pc_cls" in d:
        a = Pc.__new__(Pc)
        object.__setattr__(a, "name", d["pc_name"])
        object.__setattr__(a, "cls", d["pc_cls"])
        object.__setattr__(a, "level", int(d["pc_level"]))
        object.__setattr__(a, "race", d["pc_race"])
        object.__setattr__(a, "skills", list(d["pc_skills"]))
    else:
        a = MonsterNpc.__new__(MonsterNpc)
        object.__setattr__(a, "name", d["npc_name"])
        object.__setattr__(a, "personality", list(d["npc_personality"]))
        object.__setattr__(a, "cr", d["npc_cr"])
        object.__setattr__(a, "template", d["npc_template"])
        # xp is a pure function of cr — recompute, don't trust the file
        object.__setattr__(a, "xp", _xp_for_cr(d["npc_cr"]))
    for k in _ACTOR_FIELDS:
        v = d[k]
        if k == "conditions":
            v = list(v)
        elif k == "abilities":
            v = dict(v)
        object.__setattr__(a, k, v)
    return a


# ── the campaign (module-private world) ──────────────────────────────────


@dataclass
class Campaign:
    cid: str
    name: str
    edition: str
    seed: int
    rng: random.Random
    seq: int = 0  # monotonically increasing op counter (determinism ledger)
    pcs: list = field(default_factory=list)
    npcs: dict = field(default_factory=dict)  # label -> MonsterNpc
    history: list = field(default_factory=list)
    encounter: Encounter | None = None
    closed: bool = False
    outcome: str | None = None

    def op(self) -> int:
        self.seq += 1
        return self.seq

    # ── persistence (the world is the module's to serialize) ────────────
    def to_state(self) -> dict:
        st: dict = {
            "v": 1, "cid": self.cid, "name": self.name, "edition": self.edition,
            "seed": int(self.seed), "seq": int(self.seq),
            "closed": bool(self.closed), "outcome": self.outcome,
            "rng": list(self.rng.getstate()),   # [version, [ints], gauss]
            "pcs": [actor_to_state(p) for p in self.pcs],
            "npcs": [actor_to_state(n) for n in self.npcs.values()],
            "history": [dict(h) for h in self.history],
        }
        e = self.encounter
        if e is not None:
            st["encounter"] = {
                "location": e.location, "time": e.time, "weather": e.weather,
                "mood": e.mood, "round": int(e.round),
                "turn": list(e.turn), "turn_idx": int(e.turn_idx),
                "log": [dict(l) for l in e.log], "status": e.status,
            }
        return st

    @classmethod
    def from_state(cls, d: dict) -> Campaign:
        c = cls.__new__(cls)
        c.cid = d["cid"]
        c.name = d["name"]
        c.edition = d["edition"]
        c.seed = int(d["seed"])
        rng = random.Random()
        vers, ints, gauss = d["rng"]
        rng.setstate((int(vers), tuple(int(x) for x in ints), gauss))
        c.rng = rng
        c.seq = int(d["seq"])
        c.closed = bool(d["closed"])
        c.outcome = d.get("outcome")
        c.pcs = [actor_from_state(x) for x in d.get("pcs", [])]
        c.npcs = {x["label"]: actor_from_state(x) for x in d.get("npcs", [])}
        c.history = [dict(h) for h in d.get("history", [])]
        es = d.get("encounter")
        if es:
            e = Encounter.__new__(Encounter)
            e.rng = c.rng
            e.location = es["location"]
            e.time = es["time"]
            e.weather = es["weather"]
            e.mood = es["mood"]
            e.round = int(es["round"])
            e.turn = list(es["turn"])
            e.turn_idx = int(es["turn_idx"])
            e.log = [dict(l) for l in es["log"]]
            e.status = es.get("status")
            e.pcs = c.pcs              # same actor objects as the campaign
            e.npcs = list(c.npcs.values())
            c.encounter = e
        else:
            c.encounter = None
        return c




    def dm_brief(self) -> dict:
        e = self.encounter
        return {
            "campaign_info": {"name": self.name, "edition": self.edition, "seed": self.seed,
                         "state": "closed" if self.closed else "open", "ops": self.seq,
                         "outcome": self.outcome},
            "party": [p.snap() for p in self.pcs],
            "encounter": e.snap() if e else None,
            "known_npc_count": len(self.npcs),
            "npcs": list(self.npcs),
            "history_tail": self.history[-6:],
            "advice": self._advice(),
        }

    def _advice(self) -> list[str]:
        adv: list[str] = []
        if self.closed:
            adv.append("campaign closed — the table is cleared (see the board record).")
            return adv
        if not self.pcs:
            adv.append("seat a player with add_pc before you run anything.")
        e = self.encounter
        if e and e.status is None:
            me = e._actor(e.current)
            foes = sum(1 for n in e.npcs if n.alive)
            adv.append(f"round {e.round}, on {e.current}; {foes} foe(s) still standing.")
            if isinstance(me, Pc):
                adv.append(f"{me.label}: strike an enemy, take the bonus, or move and end turn.")
            else:
                acts = me.actions() if isinstance(me, MonsterNpc) else []
                adv.append(f"{me.label} may use: " +
                           ("; ".join(x.get("name", "?") for x in acts) or "no attack — roleplay turn"))
        elif e and e.status in ("victory", "defeat"):
            adv.append("it is over — and it went your way. press on, or close the campaign."
                        if e.status == "victory" else
                        "it is over — the party is down. call for time, or close the campaign.")
        elif self.pcs and not self.encounter:
            adv.append("no encounter live — open one (declare_encounter) or write a scene (scene).")
        return adv


def campaign_id_for(name: str, edition: str, seed: int) -> str:
    raw = json.dumps({"name": name, "edition": edition, "seed": seed},
                     sort_keys=True).encode()
    return "dnd-" + hashlib.sha256(raw).hexdigest()[:12]
