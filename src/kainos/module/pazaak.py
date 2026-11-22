"""Pazaak (kainos/module/1) — a stateful GAME module: the platform's first
application of the session pattern (ADR-0021).

The point of this module is NOT the cards. It is the PROOF that a module can
be a deterministic, stateful program:

* The deck, the hands, the table, the scores, the turn and the round are the
  module's PRIVATE working state, keyed by session id (P12 lineage: transient
  context lives in working memory — it never enters a board, so no host, no
  other module, and no LLM can "keep track of a deck" — only the module can,
  exactly).
* The host (a Space, and anything above it) only TRIGGERS declared
  capabilities: ``open_session`` / ``state`` / ``play`` / ``swap`` /
  ``discard`` / ``pass_turn`` / ``close_session``. Rule knowledge lives HERE.
  A rule violation is a named first-class CapabilityGap, never a guess.
* As many open sessions as wanted; each is a content-addressed world with its
  own settings (seed, target, players, names) that never bleeds into any
  other session.
* The board gets EXPLICIT PROMOTION only: on ``close_session`` the final game
  record is filed to the module's own board (established, provenanced). Every
  op response additionally lands (as a candidate) on the REQUESTER's board —
  a content-addressed game-history log that is inspectable without knowing
  any rule.

Rules (canonical SIMPLIFIED Pazaak, declared in full below — the LLM/host
never reasons about them; they are code):

* Deck: 30 cards. Red: 8x1, 4x2, 2x3, 1x4. Blue: 3x1, 5x2, 4x3, 2x4, 1x5.
  Every card is a POINT card. Card ids: ``r{v}-{n}`` / ``b{v}-{n}``.
* Deal (per player, in seat order): 5 face-down hand, 2 face-up table,
  1 face-down hidden. 8 cards each.
* Turn: the player whose seat is `current` performs at most 3 of: PLAY a
  point card (from hand or face-up table) adding its value; SWAP one hand
  card with one face-up table card; DISCARD one hand card and redraw from
  the deck top. A bust (score > target) sets the score to 0 and bars
  further PLAY for the rest of the game. After the 3rd action (or an
  explicit pass) the turn advances in seat order.
* Sight: a seat's legal sight (`seat_view`) is its own hand/hidden/table,
  the opponents' face-up tables and scores, and the deck COUNT — never
  another seat's hand or hidden card, never the deck order. The public
  `state` surface is coarser still (counts only, for the table).
* When the turn wraps back to seat 0 the ROUND ends. If any score reached or
  exceeded the target, the game is OVER: the UNBUSTED player with the largest
  score wins; a tie is won by the EARLIEST seat (deterministic tie-break).
* A session can be closed at any time; an unclosed game is recorded
  ``abandoned``.

Determinism: the deck order is a Fisher-Yates shuffle driven by
``random.Random(int(seed))`` — stable across runs and platforms under the
pinned CPython (ADR-0010 image: Python 3.12). Session ids and response
assertion ids are content-derived (no wall clock, no RNG).
"""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass, field
from typing import Any, ClassVar

from kainos.codex.models import (
    Assertion,
    Context,
    EpistemicState,
    Provenance,
    Source,
    TermRef,
)

from .base import Board, CapabilityGap, Module
from .manifest import Manifest, canonical_json

__all__ = ["PAZAAK_RULES", "PazaakGame", "PazaakModule", "build_deck"]

# ── rule declaration (the module's own knowledge; filed to its board) ──────

PAZAAK_RULES: dict[str, Any] = {
    "deck": {
        "red": {"1": 8, "2": 4, "3": 2, "4": 1},
        "blue": {"1": 3, "2": 5, "3": 4, "4": 2, "5": 1},
    },
    "deal": {"hand": 5, "table": 2, "hidden": 1},
    "actions_per_turn": 3,
    "actions": ["play", "swap", "discard"],
    "target_default": 25,
    "bust": "score > target => score 0, PLAY barred for the rest of the game",
    "win": "at a round boundary, if any score >= target: the un-busted player with the largest score wins; ties to the earliest seat",
    "termination": "also at a round boundary: if every seat's hand and table are empty (play, swap and discard all need a card from a seat, so the rest of the deck is unreachable), the same un-busted-largest-score rule resolves the game",
    "close": "an unclosed game is recorded as abandoned",
}


def build_deck() -> list[str]:
    """The exact 30-card deck (ids), in declaration order (pre-shuffle)."""
    deck: list[str] = []
    for color, counts in PAZAAK_RULES["deck"].items():
        c = color[0]  # red -> r, blue -> b (card id grammar: r{v}-{n} / b{v}-{n})
        for value, n in counts.items():
            for i in range(1, n + 1):
                deck.append(f"{c}{value}-{i}")
    return deck


def card_value(card: str) -> int:
    color, rest = card[0], card[1:]
    value = rest.split("-", 1)[0]
    if color not in ("r", "b") or not value.isdigit():
        raise CapabilityGap(f"card id {card!r} is not a pazaak card")
    return int(value)


def session_id_for(settings: dict[str, Any]) -> str:
    """Content-addressed session id from the canonical settings (stable)."""
    digest = hashlib.sha256(canonical_json(settings).encode("utf-8")).hexdigest()
    return f"pz-{digest[:12]}"


# ── the deterministic game engine (module-private working state) ──────────


@dataclass
class PazaakState:
    """One seat's working state (never serialized to a board; the module is
    the only reader)."""

    name: str
    hand: list[str] = field(default_factory=list)  # face-down
    table: list[str] = field(default_factory=list)  # face-up
    hidden: str | None = None  # face-down
    score: int = 0
    busted: bool = False
    actions: int = 0

    def public(self) -> dict[str, Any]:
        """The declared public surface: totals + face-up cards + COUNTS.
        Hand contents and the hidden card stay private by design."""
        return {
            "name": self.name,
            "score": self.score,
            "busted": self.busted,
            "hand_count": len(self.hand),
            "table": list(self.table),
            "hidden_count": 1 if self.hidden is not None else 0,
            "actions_taken": self.actions,
        }


class PazaakGame:
    """One open session: the deck and every seat, under exact rules."""

    def __init__(self, settings: dict[str, Any], session_id: str) -> None:
        self.settings = dict(settings)
        self.id = session_id
        self.session_term = f"session-{session_id}"
        rng = random.Random(int(settings["seed"]))
        deck = build_deck()
        rng.shuffle(deck)  # Fisher-Yates; deterministic for the seed
        self.deck = list(deck)
        self.discard_pile: list[str] = []
        self.target = int(settings["target"])
        self.players: list[PazaakState] = [
            PazaakState(name=str(n)) for n in settings["names"]
        ]
        self.current = 0
        self.round = 1
        self.status = "playing"  # playing | game_over | abandoned
        self.winner: str | None = None
        self.seq = 0  # monotonically increasing op sequence (response ids)
        deal = PAZAAK_RULES["deal"]
        # Deal in seat order by popping from the top (last); deterministic for the seed.
        for p in self.players:  # 5 face-down hand, 2 face-up table, 1 face-down hidden
            for _ in range(deal["hand"]):
                p.hand.append(self.deck.pop())
            for _ in range(deal["table"]):
                p.table.append(self.deck.pop())
            p.hidden = self.deck.pop()

    # -- bookkeeping --------------------------------------------------------

    def _seat(self, who: str) -> PazaakState:
        for i, p in enumerate(self.players):
            if p.name == who:
                return p
        raise CapabilityGap(
            f"{who!r} is not a seat in session {self.id} (seats: {[p.name for p in self.players]})"
        )

    def _turn_gate(self, who: str) -> PazaakState:
        if self.status != "playing":
            raise CapabilityGap(
                f"session {self.id} is {self.status}; the game is not playing"
            )
        p = self._seat(who)
        if p.name != self.players[self.current].name:
            raise CapabilityGap(
                f"not {who!r}'s turn (current: {self.players[self.current].name!r})"
            )
        return p

    def _after_action(self, p: PazaakState) -> None:
        p.actions += 1
        if p.actions >= PAZAAK_RULES["actions_per_turn"]:
            self._advance()

    def _advance(self) -> None:
        self.players[self.current].actions = 0
        self.current = (self.current + 1) % len(self.players)
        if self.current == 0:
            self.round += 1
            self._maybe_end()

    def _maybe_end(self) -> None:
        """Round-boundary termination (the two ways a Pazaak game ends).

        1. TARGET: any score reached/exceeded the target -> the UN-BUSTED
           player with the largest score wins; ties to the earliest seat.
        2. DECK EXHAUSTION: the deck is empty (and thus no discard can
           redraw) and the game has not ended on the target -> resolve now:
           the UN-BUSTED player with the largest score wins; ties to the
           earliest seat. (House rule for guaranteed termination on the
           finite 30-card deck; declared in PAZAAK_RULES so hosts can see it.)
        """
        target_hit = any(pl.score >= self.target for pl in self.players)
        # Dead = nothing can ever be done again: every seat's hand AND face-up
        # table are empty (play needs a card, swap needs both, discard needs a
        # hand card — the deck holding cards is irrelevant to the dead state).
        dead = all((not pl.hand) and (not pl.table) for pl in self.players)
        if not (target_hit or dead):
            return
        self.status = "game_over"
        alive = [pl for pl in self.players if not pl.busted]
        if alive:
            best = max(pl.score for pl in alive)
            winners = [pl for pl in alive if pl.score == best]
            self.winner = min(winners, key=lambda pl: self.players.index(pl)).name
        else:
            self.winner = None  # everyone busted: no winner

    # -- the declared actions -----------------------------------------------

    def play(self, who: str, card: str) -> dict[str, Any]:
        p = self._turn_gate(who)
        if p.busted:
            raise CapabilityGap(f"{who!r} is busted and may not PLAY")
        if card in p.hand:
            p.hand.remove(card)
        elif card in p.table:
            p.table.remove(card)
        else:
            raise CapabilityGap(
                f"card {card!r} is not in {who!r}'s hand or face-up table"
            )
        value = card_value(card)
        p.score += value
        busted_now = False
        if p.score > self.target:
            p.score = 0
            p.busted = True
            busted_now = True
        self._after_action(p)
        return {"card": card, "value": value, "score": p.score, "busted": busted_now}

    def swap(self, who: str, hand_card: str, table_card: str) -> dict[str, Any]:
        p = self._turn_gate(who)
        if hand_card not in p.hand:
            raise CapabilityGap(f"card {hand_card!r} is not in {who!r}'s hand")
        if table_card not in p.table:
            raise CapabilityGap(
                f"card {table_card!r} is not in {who!r}'s face-up table"
            )
        p.hand.remove(hand_card)
        p.hand.append(table_card)
        p.table.remove(table_card)
        p.table.append(hand_card)
        self._after_action(p)
        return {
            "hand_card": hand_card,
            "table_card": table_card,
            "table": list(p.table),
        }

    def discard(self, who: str, card: str) -> dict[str, Any]:
        p = self._turn_gate(who)
        if card not in p.hand:
            raise CapabilityGap(f"card {card!r} is not in {who!r}'s hand")
        p.hand.remove(card)
        self.discard_pile.append(card)
        redrawn: str | None = None
        if self.deck:
            redrawn = self.deck.pop()
            p.hand.append(redrawn)
        self._after_action(p)
        return {"discarded": card, "redrawn": redrawn, "deck_count": len(self.deck)}

    def pass_turn(self, who: str) -> dict[str, Any]:
        self._turn_gate(who)
        self._advance()
        return {"current": self.players[self.current].name, "round": self.round}

    # -- surfaces -------------------------------------------------------------

    def snapshot(self) -> dict[str, Any]:
        """The declared public surface (the ONLY window into the deck world)."""
        return {
            "session": self.id,
            "seed": self.settings["seed"],
            "target": self.target,
            "status": self.status,
            "winner": self.winner,
            "round": self.round,
            "current": self.players[self.current].name,
            "deck_count": len(self.deck),
            "discard_count": len(self.discard_pile),
            "players": {p.name: p.public() for p in self.players},
        }


# ── the module: capabilities over sessions ---------------------------------


class PazaakModule(Module):
    """The Pazaak game as a module: stateful, deterministic, multi-session."""

    manifest: ClassVar[Manifest] = Manifest.from_dict(
        {
            "schema": "kainos/module/1",
            "module_id": "pazaak",
            "version": "0.1.0",
            "title": "Pazaak (game module)",
            "description": (
                "Stateful, deterministic Pazaak (simplified canonical rules). "
                "Sessions are content-addressed worlds with private working state "
                "(deck/hands/table/scores); the board only receives the explicit "
                "close-session promotion. The host triggers; the module reasons."
            ),
            "board": {"prefix": "pazaak"},
            "capabilities": [
                {
                    "name": "open_session",
                    "relation": "session_opened",
                    "description": "Payload {seed, target?, players?, names?}; opens (or idempotently reopens) a content-addressed session and deals it.",
                },
                {
                    "name": "state",
                    "relation": "state_snapshot",
                    "description": "Payload {session}; the declared public surface (counts + face-up cards + scores; never the deck order or hidden cards).",
                },
                {
                    "name": "seat_view",
                    "relation": "seat_view",
                    "description": "Payload {session, player}; that seat's own legal sight: its own hand + hidden + table, opponents' face-up tables and scores, deck count. A seat never sees another seat's hand or hidden card, and never the deck order.",
                },
                {
                    "name": "play",
                    "relation": "card_played",
                    "description": "Payload {session, player, card}; play a point card (own turn, not busted).",
                },
                {
                    "name": "swap",
                    "relation": "card_swapped",
                    "description": "Payload {session, player, hand_card, table_card}; swap a hand card with a face-up table card.",
                },
                {
                    "name": "discard",
                    "relation": "card_discarded",
                    "description": "Payload {session, player, card}; discard a hand card, redraw from the deck top.",
                },
                {
                    "name": "pass_turn",
                    "relation": "turn_passed",
                    "description": "Payload {session, player}; end the turn early.",
                },
                {
                    "name": "close_session",
                    "relation": "session_closed",
                    "description": "Payload {session}; ends the session and promotes the game record to the module board (established).",
                },
            ],
            "ingests": [],
            "provenance": {"author": "kainos", "license": "MIT"},
        }
    )

    def __init__(self) -> None:
        # Module-private working state: the sessions. Nothing here is ever
        # written to a board (P12) — only close_session promotes.
        self._sessions: dict[str, PazaakGame] = {}

    def initialize(self, board: Board) -> None:
        uri = board.uri() + "/rules"
        board.add(
            Assertion(
                id="pazaak-rule-deck",
                subject=TermRef(id="pazaak"),
                relation=TermRef(id="rule"),
                object=TermRef(id="deck-spec-30"),
                status=EpistemicState.established,
                context=Context(
                    data={
                        "red": PAZAAK_RULES["deck"]["red"],
                        "blue": PAZAAK_RULES["deck"]["blue"],
                    }
                ),
                provenance=Provenance(source=Source(uri=uri), observer="pazaak-rules"),
            )
        )
        board.add(
            Assertion(
                id="pazaak-rule-play",
                subject=TermRef(id="pazaak"),
                relation=TermRef(id="rule"),
                object=TermRef(id="play-swap-discard"),
                status=EpistemicState.established,
                context=Context(
                    data={
                        "actions_per_turn": PAZAAK_RULES["actions_per_turn"],
                        "deal": PAZAAK_RULES["deal"],
                        "target_default": PAZAAK_RULES["target_default"],
                        "bust": PAZAAK_RULES["bust"],
                        "win": PAZAAK_RULES["win"],
                    }
                ),
                provenance=Provenance(source=Source(uri=uri), observer="pazaak-rules"),
            )
        )
        board.add(  # the closed deck multiset (auditable from the board)
            Assertion(
                id="pazaak-deck-census",
                subject=TermRef(id="pazaak"),
                relation=TermRef(id="deck_census"),
                object=TermRef(id="cards-30"),
                status=EpistemicState.established,
                context=Context(
                    data={
                        "count": 30,
                        "red_sum": 1 * 8 + 2 * 4 + 3 * 2 + 4 * 1,
                        "blue_sum": 1 * 3 + 2 * 5 + 3 * 4 + 4 * 2 + 5 * 1,
                    }
                ),
                provenance=Provenance(
                    source=Source(uri=uri), observer="pazaak-rules", derived=True
                ),
            )
        )

    # -- capability implementation ------------------------------------------

    def _settings_from(
        self, payload: dict[str, Any], capability: str
    ) -> dict[str, Any]:
        seed = payload.get("seed")
        if seed is None:
            raise CapabilityGap(
                "open_session payload requires 'seed' (determinism: no hidden defaults)"
            )
        players = int(payload.get("players", "2"))
        if not 1 <= players <= 4:
            raise CapabilityGap(f"players must be 1..4 (got {players})")
        names = payload.get("names") or [f"p{i + 1}" for i in range(players)]
        if len(names) != players or len(set(names)) != players:
            raise CapabilityGap("names must match the player count, uniquely")
        target = int(payload.get("target", "25"))
        if target < 5:
            raise CapabilityGap(f"target must be >= 5 (got {target})")
        return {
            "seed": int(seed),
            "target": target,
            "players": players,
            "names": [str(n) for n in names],
        }

    def _session(self, payload: dict[str, Any], session: str | None) -> PazaakGame:
        if not session:
            raise CapabilityGap("payload missing 'session'")
        try:
            return self._sessions[str(session)]
        except KeyError:
            raise CapabilityGap(
                f"session {session!r} is not open (open sessions: {sorted(self._sessions)})"
            ) from None

    def _respond(
        self, game: PazaakGame, capability: str, board: Board, context: dict[str, Any]
    ) -> Assertion:
        game.seq += 1
        cap = self.manifest.capability(capability)
        if cap is None:  # pragma: no cover - the manifest is fixed; belt and braces
            raise CapabilityGap(f"capability {capability!r} not declared")
        relation = cap.relation  # the declared relation (P11 scope)
        return Assertion(
            id=f"pz-{game.id}-{game.seq:04d}",
            subject=TermRef(id=game.session_term),
            relation=TermRef(id=relation),
            object=TermRef(id=f"{relation}-{game.id}-{game.seq:04d}"),
            status=EpistemicState.candidate,
            context=Context(data=dict(context, session=game.id)),
            provenance=Provenance(
                source=Source(uri=board.uri() + f"/ops/{game.id}"), observer="pazaak-op"
            ),
        )

    def provide(
        self, capability: str, payload: dict[str, Any], board: Board
    ) -> list[Assertion]:
        if capability == "open_session":
            settings = self._settings_from(payload, capability)
            sid = session_id_for(settings)
            game = self._sessions.get(sid)
            if game is None:
                game = PazaakGame(settings, sid)
                self._sessions[sid] = game
            return [
                self._respond(
                    game,
                    "open_session",
                    board,
                    {
                        "reopened": game.seq != 0,
                        **{
                            k: game.snapshot()[k]
                            for k in ("target", "round", "deck_count")
                        },
                    },
                )
            ]
        game = self._session(payload, payload.get("session"))
        if capability == "close_session":
            return self._close(game, board)
        if capability == "state":
            return [self._respond(game, "state", board, dict(game.snapshot()))]
        if capability == "seat_view":
            who = str(payload.get("player", ""))
            if not who:
                raise CapabilityGap("payload missing 'player'")
            me = game._seat(who)  # named gap if unknown seat
            view: dict[str, Any] = {
                "session": game.id,
                "you": me.name,
                "your_hand": list(me.hand),
                "your_hidden": me.hidden,
                "your_table": list(me.table),
                "your_score": me.score,
                "your_busted": me.busted,
                "opponents": {
                    o.name: {
                        "table": list(o.table),
                        "score": o.score,
                        "busted": o.busted,
                    }
                    for o in game.players
                    if o.name != me.name
                },
                "deck_count": len(game.deck),
                "current": game.players[game.current].name,
                "round": game.round,
                "target": game.target,
                "status": game.status,
                "winner": game.winner,
            }
            return [self._respond(game, "seat_view", board, dict(view))]
        who = str(payload.get("player", ""))
        if not who:
            raise CapabilityGap("payload missing 'player'")
        if capability == "play":
            detail = game.play(who, str(payload.get("card", "")))
            return [self._respond(game, "play", board, dict(detail, player=who))]
        if capability == "swap":
            detail = game.swap(
                who,
                str(payload.get("hand_card", "")),
                str(payload.get("table_card", "")),
            )
            return [self._respond(game, "swap", board, dict(detail, player=who))]
        if capability == "discard":
            detail = game.discard(who, str(payload.get("card", "")))
            return [self._respond(game, "discard", board, dict(detail, player=who))]
        if capability == "pass_turn":
            detail = game.pass_turn(who)
            return [self._respond(game, "pass_turn", board, dict(detail, player=who))]
        raise CapabilityGap(f"capability {capability!r} is not implemented by 'pazaak'")

    def _close(self, game: PazaakGame, board: Board) -> list[Assertion]:
        """End the session; PROMOTE the game record to this module's own board
        (P12: the only thing that persists does so explicitly, established);
        the working state (deck/hands/scores) dies with the session."""
        if game.status == "playing":
            game.status = "abandoned"
        detail = {
            k: game.snapshot()[k] for k in ("status", "winner", "target", "round")
        }
        del self._sessions[game.id]
        board.add(
            Assertion(
                id=f"pazaak-record-{game.id}",
                subject=TermRef(id=game.session_term),
                relation=TermRef(id="game_record"),
                object=TermRef(id=f"record-{game.status}"),
                status=EpistemicState.established,
                context=Context(
                    data=dict(
                        detail,
                        seed=game.settings["seed"],
                        scores={p.name: p.score for p in game.players},
                    )
                ),
                provenance=Provenance(
                    source=Source(uri=board.uri() + f"/record/{game.id}"),
                    observer="pazaak-record",
                    derived=True,
                ),
            )
        )
        return [self._respond(game, "close_session", board, dict(detail))]
