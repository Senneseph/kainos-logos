"""Pazaak module (ADR-0021 session pattern) — unit tests.

Pins the engine invariants, the rule enforcement (named gaps, never guesses),
the board privacy (the deck never leaves the module), the multi-session
isolation, the explicit close-session promotion, and determinism.
"""

from __future__ import annotations

import pytest

from kainos.codex.models import EpistemicState
from kainos.module.base import CapabilityGap
from kainos.module.bench import WatcherModule
from kainos.module.pazaak import (
    PazaakGame,
    PazaakModule,
    build_deck,
    session_id_for,
)
from kainos.module.space import Space

# ── deck / engine invariants ───────────────────────────────────────────────


def test_deck_exact_multiset() -> None:
    deck = build_deck()
    assert len(deck) == 30
    assert len(set(deck)) == 30  # unique ids
    counts: dict[str, int] = {}
    for c in deck:
        counts[c] = counts.get(c, 0) + 1
    reds = [c for c in deck if c.startswith("r")]
    blues = [c for c in deck if c.startswith("b")]
    assert len(reds) == 8 + 4 + 2 + 1
    assert len(blues) == 3 + 5 + 4 + 2 + 1
    # declared red/blue sums (the board census must be able to show this)
    val = lambda c: int(c.split("-")[0][1:])
    assert sum(val(c) for c in reds) == 1 * 8 + 2 * 4 + 3 * 2 + 4 * 1
    assert sum(val(c) for c in blues) == 1 * 3 + 2 * 5 + 3 * 4 + 4 * 2 + 5 * 1


def test_deal_invariants_and_determinism() -> None:
    s = {"seed": 7, "target": 25, "players": 2, "names": ["a", "b"]}
    g1 = PazaakGame(s, session_id_for(s))
    g2 = PazaakGame(s, session_id_for(s))
    for g in (g1, g2):
        assert len(g.deck) == 30 - 2 * 8  # 8 cards per seat
        for p in g.players:
            assert len(p.hand) == 5 and len(p.table) == 2 and p.hidden is not None
    # identical seed => identical full private state
    assert [list(p.hand) for p in g1.players] == [list(p.hand) for p in g2.players]
    assert [list(p.table) for p in g1.players] == [list(p.table) for p in g2.players]
    assert [p.hidden for p in g1.players] == [p.hidden for p in g2.players]
    assert g1.deck == g2.deck


def test_session_ids_content_addressed() -> None:
    a = session_id_for({"seed": 1, "target": 25, "players": 2, "names": ["x", "y"]})
    b = session_id_for({"seed": 1, "target": 25, "players": 2, "names": ["x", "y"]})
    c = session_id_for({"seed": 2, "target": 25, "players": 2, "names": ["x", "y"]})
    assert a == b and a != c and a.startswith("pz-")


# ── rule enforcement: named gaps, never a guess ───────────────────────────


def _game(seed: int = 7) -> PazaakGame:
    s = {"seed": seed, "target": 25, "players": 2, "names": ["a", "b"]}
    return PazaakGame(s, session_id_for(s))


def test_play_wrong_turn_is_named_gap() -> None:
    g = _game()
    cur = g.players[g.current].name
    other = "b" if cur == "a" else "a"
    card = g.players[g.players.index(g._seat(other))].hand[0]
    with pytest.raises(CapabilityGap, match="not .*turn"):
        g.play(other, card)


def test_play_card_not_held_is_named_gap() -> None:
    g = _game()
    cur = g.players[g.current].name
    with pytest.raises(CapabilityGap, match="not in .*hand or face-up table"):
        g.play(cur, "r5-1")  # r5 does not exist in the deck


def test_bust_bars_play_and_zeroes_score() -> None:
    g = _game()
    p = g.players[0]
    cur = p.name
    # force a high score with a big card, then bust over
    big = max(p.hand + p.table, key=lambda c: int(c.split("-")[0][1:]))
    g.play(cur, big)
    p.score = g.target - 1  # one under
    g.play(cur, big if big in p.hand else p.hand[0])
    assert p.busted is True and p.score == 0
    with pytest.raises(CapabilityGap, match="busted"):
        g.play(cur, p.hand[0])


def test_bad_settings_are_named_gaps() -> None:
    m = PazaakModule()
    board = _bare_board(m)
    for payload in (
        {"players": 2},  # missing seed (determinism: no hidden defaults)
        {"seed": 1, "players": 9},
        {"seed": 1, "players": 2, "names": ["x", "x"]},
        {"seed": 1, "target": 2},
    ):
        with pytest.raises(CapabilityGap):
            m.provide("open_session", payload, board)


def _bare_board(m: PazaakModule):
    from kainos.codex.memory import InMemoryCodexStore
    from kainos.module.base import Board

    store = InMemoryCodexStore()
    m.initialize(Board(store, m.manifest))
    return Board(store, m.manifest)


# ── the module through a Space (host triggers, module reasons) ────────────


def _setup_space() -> tuple[Space, str, str]:
    s = Space()
    s.install(PazaakModule())
    s.install(WatcherModule())
    s.grant("watcher", "pazaak")
    r = s.ask(
        "watcher",
        "pazaak",
        "open_session",
        {"seed": 7, "players": 2, "names": ["anakin", "obiwan"]},
    )
    assert r.ok
    sid = s.stores()["watcher"].get(r.assertion_ids[0]).context.data["session"]
    return s, sid


def test_public_state_never_exposes_deck_order() -> None:
    s, sid = _setup_space()
    r = s.ask("watcher", "pazaak", "state", {"session": sid})
    snap = s.stores()["watcher"].get(r.assertion_ids[0]).context.data
    assert snap["deck_count"] == 14
    # white-box ground truth: the module's private session state
    game = s._seats["pazaak"].module._sessions[sid]
    private_cards = set(game.deck)
    for p in game.players:
        private_cards |= set(p.hand) | {p.hidden}
    blob = str(snap)
    for c in private_cards:  # deck order, hands, hidden: never in the public surface
        assert c not in blob
    # the ONLY card ids present are the face-up tables (public by rule)
    tables = {c for p in game.players for c in p.table}
    present = {c for c in build_deck() if c in blob}
    assert present == tables


def test_seat_view_gives_own_sight_only() -> None:
    s, sid = _setup_space()
    r = s.ask("watcher", "pazaak", "seat_view", {"session": sid, "player": "anakin"})
    v = s.stores()["watcher"].get(r.assertion_ids[0]).context.data
    assert len(v["your_hand"]) == 5 and len(v["your_table"]) == 2
    assert v["your_hidden"] in build_deck()
    # the opponent's private cards are NOT in anakin's sight
    assert (
        "hand" not in v["opponents"]["obiwan"]
        and "hidden" not in v["opponents"]["obiwan"]
    )


def test_multi_session_independence() -> None:
    s = Space()
    s.install(PazaakModule())
    s.install(WatcherModule())
    s.grant("watcher", "pazaak")
    ra = s.ask(
        "watcher",
        "pazaak",
        "open_session",
        {"seed": 101, "players": 2, "names": ["a1", "a2"]},
    )
    rb = s.ask(
        "watcher",
        "pazaak",
        "open_session",
        {"seed": 102, "players": 3, "names": ["b1", "b2", "b3"], "target": 20},
    )
    sa = s.stores()["watcher"].get(ra.assertion_ids[0]).context.data["session"]
    sb = s.stores()["watcher"].get(rb.assertion_ids[0]).context.data["session"]
    assert sa != sb

    def snap(sid: str) -> dict:
        rr = s.ask("watcher", "pazaak", "state", {"session": sid})
        return s.stores()["watcher"].get(rr.assertion_ids[0]).context.data

    ba_before = snap(sb)
    v = (
        s.stores()["watcher"]
        .get(
            s.ask(
                "watcher", "pazaak", "seat_view", {"session": sa, "player": "a1"}
            ).assertion_ids[0]
        )
        .context.data
    )
    card = max(v["your_hand"], key=lambda c: int(c.split("-")[0][1:]))
    rr = s.ask(
        "watcher", "pazaak", "play", {"session": sa, "player": "a1", "card": card}
    )
    assert rr.ok
    assert snap(sb) == ba_before  # session B untouched by acting in A
    assert len(snap(sb)["players"]) == 3 and snap(sb)["target"] == 20


def test_close_promotes_and_kills_session() -> None:
    s, sid = _setup_space()
    r = s.ask("watcher", "pazaak", "close_session", {"session": sid})
    assert r.ok
    # the game record was PROMOTED to pazaak's own board, established
    recs = [a for a in s.stores()["pazaak"].query(relation="game_record")]
    assert len(recs) == 1
    assert recs[0].status is EpistemicState.established
    assert recs[0].provenance.source.uri.startswith("module://pazaak/0.1.0/record/")
    # the session's working world is gone
    r2 = s.ask("watcher", "pazaak", "state", {"session": sid})
    assert (not r2.ok) and r2.gap is not None and "not open" in r2.gap.reason


def test_close_twice_is_named_gap() -> None:
    s, sid = _setup_space()
    assert s.ask("watcher", "pazaak", "close_session", {"session": sid}).ok
    r2 = s.ask("watcher", "pazaak", "close_session", {"session": sid})
    assert (not r2.ok) and r2.gap is not None


def _play_scripted(s: Space, sid: str, bound: int = 400) -> None:
    cv = lambda c: int(c.split("-")[0][1:])

    def get(cap: str, payload: dict) -> dict:
        rr = s.ask("watcher", "pazaak", cap, payload)
        if not rr.ok:
            raise AssertionError(
                cap + ": " + str(rr.gap.reason if rr.gap else rr.reason)
            )
        return s.stores()["watcher"].get(rr.assertion_ids[0]).context.data

    moves = 0
    while get("state", {"session": sid})["status"] == "playing" and moves < bound:
        cur = get("state", {"session": sid})["current"]
        v = get("seat_view", {"session": sid, "player": cur})
        if not v["your_busted"]:
            ok = [
                c
                for c in v["your_hand"] + v["your_table"]
                if v["your_score"] + cv(c) <= v["target"]
            ]
            if ok:
                get("play", {"session": sid, "player": cur, "card": max(ok, key=cv)})
                moves += 1
                continue
        if v["your_hand"]:
            get(
                "discard",
                {"session": sid, "player": cur, "card": min(v["your_hand"], key=cv)},
            )
            moves += 1
            continue
        get("pass_turn", {"session": sid, "player": cur})
        moves += 1
    assert get("state", {"session": sid})["status"] != "playing", "game must terminate"


def test_scripted_game_terminates_and_is_deterministic() -> None:
    def outcome() -> tuple[str, dict]:
        s, sid = _setup_space()
        _play_scripted(s, sid)
        st = (
            s.stores()["watcher"]
            .get(s.ask("watcher", "pazaak", "state", {"session": sid}).assertion_ids[0])
            .context.data
        )
        return st["status"], {k: v["score"] for k, v in st["players"].items()}

    o1 = outcome()
    o2 = outcome()
    assert o1 == o2  # same module settings + same script => identical outcome
    assert o1[0] == "game_over"


def test_requester_board_is_the_game_history_log() -> None:
    s, sid = _setup_space()
    _play_scripted(s, sid)
    hist = s.stores()["watcher"].query(subject=f"session-{sid}")
    kinds = {a.relation.id for a in hist}
    assert {"session_opened", "state_snapshot", "card_played"}.issubset(kinds)
    # every cross-module fact is a candidate with cross provenance (never established by exchange)
    assert all(a.status is EpistemicState.candidate for a in hist)
    assert all(
        a.provenance.source.uri.startswith("module://pazaak/0.1.0/") for a in hist
    )
