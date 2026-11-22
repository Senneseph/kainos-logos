"""kainos.dnd — the D&D module: a fully-fledged table on the module platform.

Layout:
  data.py      — the pinned open5e pack (OGC: SRD 5.1 + OGL supplements),
                 indexed in memory; every fact carries its source document.
  editions.py  — the all-editions rule map (OD&D → 5e): resolution,
                 abilities, combat, progression, signature mechanics.
  engine.py    — the DETERMINISTIC campaign world (campaigns, PCs, NPCs,
                 encounters, dice, checks, scenes, music synthesis). All
                 state lives here, privately; nothing in a board.
  module.py    — the ADR-0020/0021 module surface over the engine: declared
                 capabilities, content-addressed campaigns, named rule gaps,
                 explicit close-campaign promotion.
  llm.py       — the LLM BOUNDARY (P2): a pluggable local-model client that
                 reads public surface cards and writes prose (scene
                 description, NPC dialogue, music direction). No state, no
                 rules — and a deterministic fallback when no model is up.
  serve.py     — the HTTP API (API-first, no UI): JSON in / JSON out.

Run the table:  python -m kainos.dnd.serve --port 8788
"""

__all__ = ["data", "editions", "engine", "llm", "module", "serve"]
