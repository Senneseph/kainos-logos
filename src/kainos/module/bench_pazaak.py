"""Bench — experiment e7.pazaak: a stateful GAME module on the platform
(ADR-0021 session pattern; P8: measure, don't argue).

The narrative proves, on the public API only, what the user asked for:

* Pazaak is a deterministic, STATEFUL program inside the module (the deck,
  hands, tables and scores live in the module's private working state — the
  deck never appears anywhere but there).
* The host (a Space) only TRIGGERS declared capabilities — it never reasons
  about the game; rule violations come back as named first-class gaps.
* As many open sessions as wanted, each with its own settings, none bleeding
  into any other; a game ends by the rules; the record is explicitly
  promoted to the module board on close; and the whole thing is deterministic
  (same settings + same script -> identical outcome).

Run:  PYTHONPATH=src python3 -m kainos.module.bench_pazaak
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING, cast

from kainos.codex.models import EpistemicState
from kainos.harness.paths import default_results_dir

if TYPE_CHECKING:
    from kainos.harness.runner import Result

from .bench import WatcherModule
from .pazaak import PazaakModule
from .space import Space

_A: dict = {"seed": 101, "players": 2, "names": ["anakin", "obiwan"], "target": 25}
_B: dict = {"seed": 102, "players": 3, "names": ["luke", "leia", "han"], "target": 20}

_RESULTS: list[tuple[int, bool, str]] = []


def _check(n: int, ok: bool, label: str) -> None:
    _RESULTS.append((n, bool(ok), label))


def _cv(card: str) -> int:
    return int(card.split("-")[0][1:])


class _Drive:
    """The host's only move: trigger capabilities with payloads. It has NO
    Pazaak knowledge beyond a tiny deterministic policy over the declared
    surfaces — which is exactly the point."""

    def __init__(self, space: Space, module_id: str = "pazaak") -> None:
        self.s = space
        self.s.grant("watcher", module_id)
        self.m = module_id

    def open(self, settings: dict) -> str:
        r = self.s.ask("watcher", self.m, "open_session", dict(settings))
        if not r.ok:
            raise RuntimeError(f"open failed: {r.reason}")
        return (
            self.s.stores()["watcher"].get(r.assertion_ids[0]).context.data["session"]
        )

    def get(self, cap: str, payload: dict) -> dict:
        r = self.s.ask("watcher", self.m, cap, payload)
        if not r.ok:
            return {"_gap": r.gap.reason if r.gap else r.reason}
        return self.s.stores()["watcher"].get(r.assertion_ids[0]).context.data

    def play_scripted(self, sid: str, bound: int = 400) -> int:
        moves = 0
        while (
            self.get("state", {"session": sid}).get("status") == "playing"
            and moves < bound
        ):
            cur = self.get("state", {"session": sid})["current"]
            v = self.get("seat_view", {"session": sid, "player": cur})
            if "_gap" in v:
                raise RuntimeError(f"seat_view gap: {v['_gap']}")
            if not v["your_busted"]:
                ok = [
                    c
                    for c in v["your_hand"] + v["your_table"]
                    if v["your_score"] + _cv(c) <= v["target"]
                ]
                if ok:
                    self.get(
                        "play",
                        {"session": sid, "player": cur, "card": max(ok, key=_cv)},
                    )
                    moves += 1
                    continue
            if v["your_hand"]:
                self.get(
                    "discard",
                    {
                        "session": sid,
                        "player": cur,
                        "card": min(v["your_hand"], key=_cv),
                    },
                )
                moves += 1
                continue
            self.get("pass_turn", {"session": sid, "player": cur})
            moves += 1
        if self.get("state", {"session": sid})["status"] == "playing":
            raise RuntimeError("game did not terminate (bound reached)")
        return moves


def _whitebox_cards_outside_tables(space: Space, sid: str) -> set[str]:
    module = cast("PazaakModule", space._seats["pazaak"].module)  # test-only whitebox
    game = module._sessions[sid]
    cards = set(game.deck)
    for p in game.players:
        cards |= set(p.hand)
        if p.hidden is not None:
            cards.add(p.hidden)
    return cards


def narrative() -> Space:
    """The 12-check narrative over one Space (plus a twin Space for
    determinism, inside check 9)."""
    s = Space()

    # [1] install: the module files its own rules to its own board (declared knowledge)
    s.install(PazaakModule())
    s.install(WatcherModule())
    own = s.stores()["pazaak"].query()
    _check(
        1,
        len(
            [
                a
                for a in own
                if a.status is EpistemicState.established
                and a.relation.id in ("rule", "deck_census")
            ]
        )
        == 3,
        "install: pazaak files its declared rules + deck census to its own board",
    )

    d = _Drive(s)

    # [2] two sessions, each its own settings
    sa = d.open(dict(_A))
    sb = d.open(dict(_B))
    _check(
        2,
        sa != sb
        and d.get("state", {"session": sa})["target"] == 25
        and d.get("state", {"session": sb})["target"] == 20
        and len(d.get("state", {"session": sb})["players"]) == 3,
        "two open sessions, content-addressed, independent settings (2p/t25 vs 3p/t20)",
    )

    # [3] interleaving: acting in A never touches B
    before_b = d.get("state", {"session": sb})
    v = d.get(
        "seat_view",
        {"session": sa, "player": d.get("state", {"session": sa})["current"]},
    )
    d.get("play", {"session": sa, "player": v["you"], "card": v["your_table"][0]})
    _check(
        3,
        d.get("state", {"session": sb}) == before_b,
        "interleaved: a move in session A leaves session B byte-identical",
    )

    # [4] the public surface never exposes the dead deck / hands / hidden
    snap = d.get("state", {"session": sa})
    private = _whitebox_cards_outside_tables(s, sa)
    blob = str(snap)
    _check(
        4,
        all(c not in blob for c in private),
        "privacy: deck order, hands and hidden cards never appear in the public state",
    )

    # [5] a seat's sight is its own legal sight
    v = d.get("seat_view", {"session": sb, "player": "luke"})
    opp = v["opponents"].get("han", {})
    _check(
        5,
        len(v["your_hand"]) == 5
        and v["your_hidden"] is not None
        and "hand" not in opp
        and "hidden" not in opp,
        "seat_view: own hand+hidden visible, opponents' private cards are not",
    )

    # [6] a rule violation is a named gap, state unchanged
    st = d.get("state", {"session": sb})
    offender = "han" if st["current"] != "han" else "luke"  # not the current seat
    voff = d.get("seat_view", {"session": sb, "player": offender})
    r = d.get(
        "play", {"session": sb, "player": offender, "card": voff["your_table"][0]}
    )
    after = d.get("state", {"session": sb})
    _check(
        6,
        "_gap" in r and "turn" in r["_gap"] and after["current"] == st["current"],
        "rule violation: wrong-turn play refused by name, nothing changed",
    )

    # [7] drive session A (2p, target 25) to a finished game by the rules
    d.play_scripted(sa)
    fa = d.get("state", {"session": sa})
    _check(
        7,
        fa["status"] == "game_over" and fa["winner"] is not None,
        "session A (2p/t25) finishes by the rules: winner=" + str(fa["winner"]),
    )

    # [8] drive session B (3p, target 20) to completion, interleaved with A's history
    d.play_scripted(sb)
    fb = d.get("state", {"session": sb})
    _check(
        8,
        fb["status"] == "game_over"
        and fb["winner"] is not None
        and fa["winner"] == d.get("state", {"session": sa})["winner"],
        f"session B (3p/t20) finishes independently: winner={fb['winner']}",
    )

    # [9] determinism: fresh module + fresh space + identical settings and script
    s2 = Space()
    s2.install(PazaakModule())
    s2.install(WatcherModule())
    d2 = _Drive(s2)
    sa2 = d2.open(dict(_A))
    d2.play_scripted(sa2)
    fa2 = d2.get("state", {"session": sa2})
    _check(
        9,
        sa2 == sa
        and fa2["winner"] == fa["winner"]
        and {k: v["score"] for k, v in fa2["players"].items()}
        == {k: v["score"] for k, v in fa["players"].items()},
        "determinism: fresh module, same settings + script -> identical session and outcome",
    )

    # [10] close A: explicit promotion to the module board, session world dies
    r = d.get("close_session", {"session": sa})
    recs = [a for a in s.stores()["pazaak"].query(relation="game_record")]
    gone = d.get("state", {"session": sa})
    again = d.get("close_session", {"session": sa})
    prov_uri = ""
    if recs:
        prov = recs[0].provenance
        if prov is not None and prov.source is not None:
            prov_uri = prov.source.uri
    _check(
        10,
        "_gap" not in r
        and len(recs) == 1
        and recs[0].status is EpistemicState.established
        and recs[0].context.data["winner"] == fa["winner"]
        and prov_uri.startswith("module://pazaak/0.1.0/record/")
        and "_gap" in gone
        and "_gap" in again,
        "close: game record promoted (established, provenanced); session gone; re-close refused",
    )

    # [11] the consumer's board is the game history: candidates, cross-stamped, inspectable
    hist = s.stores()["watcher"].query(subject=f"session-{sa}")
    _check(
        11,
        len(hist) >= 10
        and all(a.status is EpistemicState.candidate for a in hist)
        and all(
            a.provenance is not None
            and a.provenance.source is not None
            and a.provenance.source.uri.startswith("module://pazaak/0.1.0/")
            for a in hist
        )
        and all(a.context.data.get("origin_module") == "pazaak" for a in hist),
        "consumer board = inspectable game history: every fact a cross-stamped candidate",
    )

    # [12] the space ledger saw every routed op (P9)
    ops = [e["op"] for e in s.ledger()]
    _check(
        12,
        ops.count("interact") >= 40 and "install" in ops and "grant" in ops,
        f"ledger: {ops.count('interact')} routed interactions, all inspectable",
    )

    return s


def run_checks() -> tuple[Space, int]:
    _RESULTS.clear()
    space = narrative()
    passed = sum(1 for _, ok, _ in _RESULTS if ok)
    return space, passed


class E7_PazaakExperiment:
    """Registered experiment: the module platform's first stateful game
    (Pazaak) — the host triggers, the module is the deterministic state,
    sessions are independent, outcomes are reproducible (ADR-0021)."""

    name = "e7.pazaak"
    hypothesis = (
        "a module can be a deterministic stateful program (Pazaak: the deck and every "
        "seat live in the module's private working state, never in a board and never in "
        "the host), while a Space only triggers declared capabilities (open/state/"
        "seat_view/play/swap/discard/pass/close), rule violations return as named "
        "first-class gaps, as many sessions as wanted run independently under their own "
        "settings, games end by the module's rules, the record is explicitly promoted "
        "on close, and the same settings + script reproduce the identical outcome"
    )
    metric = "passed narrative checks (of 12)"
    threshold = "== 12"

    def __init__(self, results_dir: Path | None = None) -> None:
        self._results_dir = (
            results_dir if results_dir is not None else default_results_dir()
        )

    def run(self) -> Result:
        from kainos.harness.runner import Result

        space, passed = run_checks()
        evidence = self._results_dir / "e7.pazaak.evidence.json"
        evidence.parent.mkdir(parents=True, exist_ok=True)
        evidence.write_text(
            json.dumps(
                {
                    "checks": [
                        {"n": n, "passed": ok, "label": label}
                        for n, ok, label in _RESULTS
                    ],
                    "passed": passed,
                    "pazaak_board": [
                        {
                            "id": a.id,
                            "relation": a.relation.id,
                            "status": a.status.value,
                        }
                        for a in space.stores()["pazaak"].query()
                    ],
                    "note": "ADR-0021 session pattern: stateful game module; host triggers only",
                },
                indent=2,
                sort_keys=True,
            )
            + "\n"
        )
        return Result(
            name=self.name,
            passed=passed == 12,
            value=float(passed),
            evidence=[evidence],
        )


def main() -> int:
    run_checks()
    passed = sum(1 for _, ok, _ in _RESULTS if ok)
    for n, ok, label in _RESULTS:
        if not ok:
            print(f"  [{n:2d}/12] FAIL - {label}")
        else:
            print(f"  [{n:2d}/12] PASS - {label}")
    if passed != 12:
        print(f"\ne7.pazaak FAILED: {passed}/12")
        return 1
    print(
        "\ne7.pazaak CLEAN: 12/12 (stateful game module; host triggers, module is state, ADR-0021)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
