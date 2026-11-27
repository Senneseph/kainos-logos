"""kainos.strategy — the argument-strategy board (M3.6).

Strategy cards (the owner's jury-sensitive argument moves) on their
own board, separate from the doctrine board; outcomes as promotion
evidence (a win makes promotion available, only the owner promotes, a
backfire is learned against); the bridge LLM proposes via the
untrusted lane and never leads.
"""
from .module import StrategyModule
from .store import StrategyError, StrategyStore, strategy_id

__all__ = [
    "StrategyError",
    "StrategyModule",
    "StrategyStore",
    "strategy_id",
]
