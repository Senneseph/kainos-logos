"""The LLM boundary (P2 — the LLM is a boundary translator, never the state).

This is the organ that makes the table FUN: given the module's PUBLIC
surface cards (scene card, NPC sheet, music card, DM brief), it renders
prose — scene descriptions, NPC dialogue, music direction. It:

* never writes module state (the module is the only writer),
* is never consulted for a number (no rolls, no HP, no initiative — those
  come from the deterministic engine),
* reads only public cards (no hidden information can enter a prompt),
* degrades to a deterministic template when no model is reachable, so the
  API always works (local-first: no cloud call is ever made — the model is
  a local Ollama instance or not there at all).

Config (env): OLLAMA_HOST (default http://127.0.0.1:11434),
DND_LLM_MODEL (default "llama3.2:3b" — a stock 7-8B or 3B fits the
8GB-VRAM laptop target from the model strategy).
"""
from __future__ import annotations

import json
import os
import random as _random
import urllib.error
import urllib.request

DEFAULT_HOST = "http://127.0.0.1:11434"
DEFAULT_MODEL = "llama3.2:3b"


def host() -> str:
    return os.environ.get("OLLAMA_HOST", DEFAULT_HOST).rstrip("/")


def model_of() -> str:
    return os.environ.get("DND_LLM_MODEL", DEFAULT_MODEL)


def probe(timeout: float = 1.5) -> dict:
    """Is a local model reachable? {up, host, model, models?} — read-only."""
    if os.environ.get("DND_LLM_OFF") == "1":
        return {"up": False, "host": host(), "model": model_of(),
                "reason": "DND_LLM_OFF=1"}
    try:
        req = urllib.request.Request(host() + "/api/tags")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.load(r)
        names = [m.get("name", "") for m in data.get("models", [])]
        want = model_of()
        up = any(n == want or n.startswith(want.split(":")[0] + ":") for n in names)
        return {"up": up, "host": host(), "model": want, "models": names,
                "reason": "model present" if up else
                          (f"{want} not in local models {names}" if names
                           else "no local models")}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        return {"up": False, "host": host(), "model": model_of(),
                "reason": f"ollama unreachable: {type(e).__name__}"}


def _chat(messages: list[dict], timeout: float = 60.0) -> str | None:
    try:
        req = urllib.request.Request(
            host() + "/api/chat",
            data=json.dumps({"model": model_of(), "messages": messages,
                             "stream": False,
                             "options": {"temperature": 0.8,
                                         "num_predict": 220}}).encode(),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.load(r)
        return (data.get("message") or {}).get("content") or None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None


# ── grounded prompts (facts come ONLY from the public card given) ───────


def scene_prose(card: dict, use_llm: bool = True) -> dict:
    """Render scene prose for a scene card.

    Returns {prose, source}. source is "llm:<model>" or
    "deterministic-template". The card itself is the ground truth; the LLM
    is asked to stay inside its facts.
    """
    if use_llm and probe()["up"]:
        system = ("You are the narrator at a tabletop. Describe the scene from "
                  "the structured card given, using ONLY its facts (place, "
                  "time, weather, mood, features). 2-4 vivid sentences. No "
                  "names, numbers, or rules. No dialogue.")
        out = _chat([{"role": "system", "content": system},
                     {"role": "user", "content": json.dumps(card, indent=1)}])
        if out:
            return {"prose": out.strip(), "source": f"llm:{model_of()}"}
    return {"prose": _deterministic_scene(card),
            "source": "deterministic-template"}


def npc_dialogue(sheet: dict, situation: str, use_llm: bool = True) -> dict:
    """One line (or a couple) of dialogue for an NPC given the sheet + the
    situation, staying inside the personality traits and facts on the
    sheet."""
    name = sheet.get("name") or sheet.get("monster") or "the creature"
    traits = sheet.get("personality") or []
    if use_llm and probe()["up"]:
        system = (f"You are {name}, a {sheet.get('monster', 'character')} in a "
                  "tabletop. Speak in first person, 1-3 short lines, staying "
                  "inside these traits: " + "; ".join(traits) +
                  ". React to the situation. No OOC commentary, no numbers.")
        out = _chat([{"role": "system", "content": system},
                     {"role": "user", "content": situation}])
        if out:
            return {"line": out.strip(), "source": f"llm:{model_of()}"}
    return {"line": _deterministic_line(name, traits, situation),
            "source": "deterministic-template"}


def music_direction(card: dict, use_llm: bool = True) -> dict:
    """Prose direction for the generated music card (what a player should
    feel while it plays)."""
    if use_llm and probe()["up"]:
        system = ("You are a sound designer at a tabletop. Given this music "
                  "card (mood, mode, root, tempo, chord motion), write 1-2 "
                  "sentences of DIRECTION for the players — what the music "
                  "makes them feel, not a description of the music. No "
                  "numbers.")
        out = _chat([{"role": "system", "content": system},
                     {"role": "user", "content": json.dumps(card, indent=1)}])
        if out:
            return {"direction": out.strip(), "source": f"llm:{model_of()}"}
    return {"direction": _deterministic_direction(card),
            "source": "deterministic-template"}


def dm_voice(brief: dict, use_llm: bool = True) -> dict:
    """A DM-voice paragraph from the public brief (what's happening, per the
    card; what to try next — from the brief's own advice lines)."""
    if use_llm and probe()["up"]:
        system = ("You are the DM speaking to the players at the table, in "
                  "second person plural. Use ONLY the facts in this brief "
                  "(who is where, what is alive, what phase the encounter is "
                  "in, the advice). 2-4 sentences, no numbers, no rules, no "
                  "names not on the card.")
        out = _chat([{"role": "system", "content": system},
                     {"role": "user",
                      "content": json.dumps({k: brief.get(k)
                                             for k in ("campaign_info", "encounter",
                                                       "party", "advice")
                                             if brief.get(k)}, indent=1)}])
        if out:
            return {"voice": out.strip(), "source": f"llm:{model_of()}"}
    return {"voice": _deterministic_brief(brief),
            "source": "deterministic-template"}


# ── deterministic fallbacks (seeded by the card's own fields) ───────────


def _seed_from(card: dict) -> int:
    h = 0
    for k in sorted(card):
        h = (h * 31 + sum(ord(c) for c in str(card[k]))) & 0x7FFFFFFF
    return h


def _deterministic_scene(card: dict) -> str:
    feats = ", ".join(card.get("features", [])[:3])
    return (f"{(card.get('location') or 'The place').title()}, "
            f"{card.get('time_of_day', 'midday')}. "
            f"{(card.get('weather', 'clear skies')).capitalize()} over it, "
            f"and {feats}. The air is {card.get('mood_desc', card.get('mood', 'still'))}.")


def _deterministic_line(name: str, traits: list[str], situation: str) -> str:
    rng = _random.Random(_seed_from({"t": traits, "s": situation}))
    t = traits[0] if traits else "guarded"
    opens = [f"\"{situation[:1].upper()}{situation[1:].lower()}?",
             "\"" + t.split(",")[0].capitalize() + ",",
             "\"You want to know—"]
    closes = ["  I'd rather you not think about it.\"" , "  We handle that.\"",
              "  Stay close.\"", "  That's your word or mine?\""]
    return rng.choice(opens) + " " + rng.choice(closes)


def _deterministic_direction(card: dict) -> str:
    mood = card.get("mood", "tension")
    feel = {
        "calm": "the room should exhale", "wonder": "someone should look up",
        "tension": "fingers should reach for their weapons",
        "danger": "the table should get quiet",
        "melancholy": "one player should think of the road home",
        "eerie": "everyone should check who is standing behind them",
        "triumph": "someone should raise a cup",
    }.get(mood, "the room should lean in")
    return f"Play it low. {feel.capitalize()} — the music does the telling."


def _deterministic_brief(brief: dict) -> str:
    enc = brief.get("encounter")
    if enc and enc.get("status") is None:
        cur = enc.get("current") or "the next speaker"
        foes = sum(1 for p in enc.get("participants", [])
                   if p.get("kind") == "monster" and p.get("alive"))
        return (f"You're on your feet, and it's {cur}'s move. "
                f"{foes} thing(s) out there still want something from you.")
    if enc and enc.get("status") == "victory":
        return "It's over, and it's over for you. Take a breath."
    if enc and enc.get("status") == "defeat":
        return "You go down. The last thing you see is the ceiling or the dark — " \
               "take your time deciding which."
    a = brief.get("advice") or []
    return (a[0] if a else "The table is quiet. Set a scene, seat someone, "
            "or open an encounter.")
