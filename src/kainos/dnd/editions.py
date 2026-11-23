"""The all-editions rule map (OD&D → 5e).

Each edition entry is a structured digest of the system's core mechanics —
resolution, abilities, combat, progression, and the signature mechanic that
defines how the edition FEELS at the table. The 5e entry carries the live
gameplay data (the pinned open5e OGC pack); the others carry their mechanics
so the DM can run (or convert into) any edition honestly — what changed,
what the player must do differently, and the one or two tables that make it
that edition.

Provenance discipline: every entry names its source. SRD 5.1 facts come from
the pinned open5e pack (OGC). The other editions' digests are system
summaries compiled from the public rules of those editions (names, class and
race statistics of those systems are copyright-restricted; we carry the
MECHANICS, not the product text).
"""
from __future__ import annotations

EDITIONS: dict[str, dict] = {
    "od-and-d": {
        "title": "Original D&D (1974)",
        "resolution": "d6-based saving throw (6 or better on a d6, modified by class/level); hit rolls are HD-based (a d6 attacker needs an 8 vs AC 7, an 8+HD attacker needs 8 - AC, d10 a 14 minus AC, d12 a 16 minus AC, d20 a 20 minus AC) — the ancestor of THAC0",
        "abilities": "six: ST / IV / WI / DX / CON / CH (two-letter codes)",
        "combat": "one combat round, no initiative order beyond surprise; morale checks; no conditions beyond sleep/paralyze/confusion",
        "progression": "levels 1-3 by experience (monster xp tables), then 4-14 'elite' tables; class by alignment (Cleric/Fighter/Magic-User/Thief = the four original)",
        "signature": "the FIGHTER/MAGIC-USER/DWARF/ELF matrix — every choice is a cross of class and race; the saving throw IS the defense",
        "source": "mechanics compiled from the original 1974 books (publicly available; mechanics summary, not product text)",
    },
    "basic": {
        "title": "Basic / Expert (B/X, 1981-1983)",
        "resolution": "d20 attack rolls introduced: 20 - AC + modifiers; saves by class table (3-15)",
        "abilities": "six (STR/DEX/CON/INT/WIS/CHA) with 3-18 tables; DEX also drives AC bonuses",
        "combat": "initiative as a single d6 per side; 0-level experts; no per-round turn structure",
        "progression": "levels 1-3 player, 4-9 'expert', 10+ master tables; the six original classes split",
        "signature": "the 20 - AC formula (inverse d20-to-hit) and the 0-level expert — the skeleton every later edition kept",
        "source": "mechanics compiled from the B/X books (mechanics summary, not product text)",
    },
    "adnd-1e": {
        "title": "AD&D 1st Edition (1977)",
        "resolution": "THAC0 (To Hit Armor Class Zero): the sheet's number is the d20 you must match-or-beat to hit AC 0; e.g. THAC0 19 vs AC 7 needs 12+",
        "abilities": "six, 3-18 (19-37 'elite' arrays via tables); ability scores 3-18 with 19-37 super-scores",
        "combat": "d20 initiative (ties go higher AC first, then PC vs NM order); 1-minute rounds then 10-second turns; surprise d6",
        "progression": "1-36 by class (fighter 1-36!, thief by alignment, specialist mages by alignment at level 8); tomes of class-specific progression",
        "signature": "THAC0 tables by class-and-level (fighters climb 20→5; mages stay 20→11) — the class IS your accuracy; nonlethal damage by class",
        "source": "mechanics compiled from the AD&D 1e DMG/PHB (mechanics summary, not product text)",
    },
    "adnd-2e": {
        "title": "AD&D 2nd Edition (1989)",
        "resolution": "THAC0 retained but by class-and-ALIGNMENT tables (good/neutral/evil columns) + DEX and magic-weapon adjustments; saves as a single 20-based number (lower is better)",
        "abilities": "six, 3-18 (+99 tomes for the elite)",
        "combat": "1-round d20 initiative (opponent order by d20); dual-classing (fighter/mage with XP halved); nonlethal 50% rule; critical 2x-3x on nat 20 (table by class)",
        "progression": "levels go to 36 again (Fighter 36, Mage 33+); specializations; the tomes' 19-37 arrays",
        "signature": "alignment as a mechanical axis (THAC0 and saves change with your moral stance) and dual-classing — the 'choose a life' edition",
        "source": "mechanics compiled from the AD&D 2e PHB (mechanics summary, not product text)",
    },
    "dnd-3e": {
        "title": "D&D 3rd Edition (2000)",
        "resolution": "the d20 system: d20 + modifier + bonuses; attack = d20 + att vs AC; saves d20 + mod vs DC; skills d20 + mod + ranks vs DC (the unifying formula) 20-point buy or 4d6-drop-1",
        "abilities": "six, 3-18 (elite arrays to 39+); base attack bonus and base save bonuses by class AND level — full casters climb slower",
        "combat": "rounds of 6 seconds, 1 standard + 1 move + 1 swift + 1 free action; initiative d20 + DEX; 50% threshold 'staggered'; full spell slots per level; feats 1 per level",
        "progression": "20 levels, multi-classing with APL math; skill points (2+int per level, 4 for rogue); the d20 SRD is OGC",
        "signature": "ACTION ECONOMY (standard/move/swift) and FEATS — combat as a point-buy of choices; the math of ABL (ability buy) and BAB defines every class",
        "source": "mechanics compiled from the SRD (Open Game Content, CC-derivative public summaries)",
    },
    "dnd-3.5": {
        "title": "D&D 3.5 (2003)",
        "resolution": "same d20 core; BAB now +1 per level for fighters (1-20: 1,2,3,4,...); saves improved; the d20 SRD 3.5 is Open Game Content",
        "abilities": "six, 3-18; epic arrays to 50+ via epic levels (beyond 20)",
        "combat": "same action economy; feats with prerequisites and epic feats; combat maneuvers (combat expertise, etc.) as feats; total defense",
        "progression": "20 + epic 21-40 (one level per 10,000+ xp doubling); prestige classes (10-level ladders) as the campaign spine",
        "signature": "PRESTIGE CLASSES and EPIC LEVELS — the 'optimal build' edition; every feat a load-bearing brick",
        "source": "mechanics compiled from the SRD 3.5 (Open Game Content, public summaries)",
    },
    "dnd-4e": {
        "title": "D&D 4th Edition (2008)",
        "resolution": "d20 + mod vs 10 (defensive stats: AC/fort/ref/wil all built from 5 + half-level + mods); attacks use the 10-baseline — a +7 attacker hits a 15-wil exactly half the time (the 'encounter math' design point)",
        "abilities": "six, 8-30 typical (buy arrays); each ability has a derived stat: INT→will, CON→fort, DEX→ref & AC",
        "combat": "encounter-based: 4 action types per round — a major action, a minor, a move, and a free; power tiers: at-will/daily/encounter; initiative d20 + DEX; no surprise check as usual; the party as a rock-paper-scissors engine (striker/controller/skirmisher/defender)",
        "progression": "levels 1-30, parity-ish XP; daily powers recover on short rest (the short rest becomes load-bearing); feats less load-bearing, 'power budget' is the design",
        "signature": "DAILY POWERS / SHORT REST and the 10-AC/10-DC encounter baseline — every attack is tuned to ~50%; the edition that made every round a mini-puzzle",
        "source": "mechanics compiled from the 4e PHB/DG (mechanics summary, not product text)",
    },
    "essential": {
        "title": "D&D Essentials (2010)",
        "resolution": "the 4e engine re-sold with a different skin: no 'classes' — a CLASS = character class (Fighter/Rogue/Wizard) + POWER SOURCE (Divine/Primal/Psionic) + CLASS KIT (the actual build); skills simplified to the class list; skills use the d20+half-level+mod",
        "abilities": "six, same 10-baseline math as 4e",
        "combat": "identical action economy and power budget to 4e (major/minor/move/free, at-will/daily/encounter)",
        "progression": "same 1-30; the 'choose your kit, we'll tell you what you can do' onboarding — every kit a complete character",
        "signature": "THE KIT — a character is a kit (e.g. 'Fighter + Divine + Armored Sentinel'), sold as pre-balanced packages; the onboarding edition",
        "source": "mechanics compiled from the Essentials Core Rulebook (mechanics summary, not product text)",
    },
    "dnd-5e": {
        "title": "D&D 5th Edition (2014) / SRD 5.1 (2019)",
        "resolution": "the d20 formula survives and is the WHOLE engine: d20 + ability mod + proficiency (+ more) — attacks, saves, skills, initiative, death saves, EVERYTHING; advantage/disadvantage instead of most fine-grained bonuses (roll 2d20, take best/worst)",
        "abilities": "six, 3-20 standard (point buy 27 or 4d6-drop-1, min 8 in 5e); proficiency bonus by level (1→2→2→2→3...→5) — the level-1 +2 makes low-level math forgiving",
        "combat": "1-minute rounds; action + bonus action + movement + 1 free object; initiative d20 + DEX once per adventure; reactions (Opportunity Attack, Ready); conditions (flee, prone, grappled, restrained, ... 5.1's full list in the pack); death at 0 → death saves (3 fails die, 3 successes stable); no 4e-style daily power budget — spell SLOTS, recovered on a LONG REST",
        "progression": "levels 1-20 (Tasha's 21-30 optional); multi-classing with minimum-ability gates; proficiencies as the level currency; ability score improvements at 4/8/12/16 (or feats); XP by monster CR (DMG-style tables, 5e: CR 0 = 50xp ... CR 1 = 200, doubling per full CR)",
        "signature": "ADVANTAGE/DISADVANTAGE and the LONG REST / SLOTS economy — the game is legible at 10 ft across a table; every other edition's complexity is either flattened or moved behind a condition",
        "source": "SRD 5.1 Open Game Content — this module's LIVE data is the pinned open5e pack (data/dnd/open5e/, manifest + LICENSES.md)",
    },
}

EDITION_ORDER = ["od-and-d", "basic", "adnd-1e", "adnd-2e", "dnd-3e", "dnd-3.5", "dnd-4e", "essential", "dnd-5e"]

# The editions whose stat blocks LIVE in the gameplay pack. The open5e pack
# is 5e-format data only; 3e/3.5's own OGC stat blocks are a separate,
# unpinned pack (tracked). Other editions are mechanic digests the DM runs by
# hand (or converts): declared here so the module never pretends to have
# stat blocks it does not have.
PLAYABLE_FROM_PACK = ("dnd-5e",)


def editions_map() -> dict[str, dict]:
    """The full edition map (copy-safe)."""
    return {k: dict(v) for k, v in EDITIONS.items()}


def edition_card(key: str) -> dict:
    """One edition's card; raises KeyError with the valid list."""
    if key not in EDITIONS:
        valid = ", ".join(EDITION_ORDER)
        raise KeyError(f"unknown edition {key!r}; valid: {valid}")
    return dict(EDITIONS[key])


def playable_data_available(edition: str) -> bool:
    """Whether the pack's stat blocks apply to this edition (5e-format)."""
    return edition in PLAYABLE_FROM_PACK


# The editions with a PINNED rulebook corpus (span-citable prose). 5e is
# the SRD 5.2.1 (CC-BY); 3.5 is the Revised SRD (OGL). The others are
# mechanic digests only — no product prose is pinned for them, and the
# module says so instead of pretending.
RULEBOOK_PINS = {"dnd-5e": "srd521", "dnd-3.5": "srd35"}


def rulebook_available(edition: str) -> bool:
    """Whether a pinned, span-citable rulebook corpus exists for this edition."""
    return edition in RULEBOOK_PINS
