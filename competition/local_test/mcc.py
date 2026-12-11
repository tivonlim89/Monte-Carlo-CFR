"""LOCAL STAND-IN for the competition's `mcc` helper package. For testing only, not submitted.

Implements the three helpers the starter bot documents, with the same meaning:
    preflop_strength(hole)       win chance of a starting hand vs a random hand
    equity(hole, board, sims=N)  the same after the flop, by simulating N deals
    pot_odds(to_call, pot)       share of the final pot a call costs
The real package may differ in speed and exact numbers.
"""
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "mini_holdem"))
from cards import RANKS, SUITS, evaluate, preflop_class  # noqa: E402

DECK = list(range(52))
SLOW = max(1, int(os.environ.get("MCC_SLOW", "1")))  # test knob: equity does SLOW x the work
_PRE = {}
_rng = random.Random(12345)


def to_int(c):
    r, s = c[:-1].upper(), c[-1].lower()
    return RANKS.index("T" if r == "10" else r) * 4 + SUITS.index(s)


def _mc(hole, board, sims, rng, extra_dead=()):
    dead = set(hole) | set(board) | set(extra_dead)
    rest = [c for c in DECK if c not in dead]
    need = 7 - len(board)
    score = 0.0
    for _ in range(sims):
        d = rng.sample(rest, need)
        full = board + d[2:]
        a, b = evaluate(hole + full), evaluate(d[:2] + full)
        score += 1.0 if a > b else (0.5 if a == b else 0.0)
    return score / sims


def _build_preflop_table():
    """The real helper is a table lookup; build the table once at import (not charged)."""
    for k in range(169):
        r, c = divmod(k, 13)
        h = [r * 4, r * 4 + 1] if r == c else ([r * 4, c * 4] if r > c else [c * 4, r * 4 + 1])
        _PRE[k] = _mc(h, [], 1500, random.Random(k))


def preflop_strength(hole):
    if not _PRE:
        _build_preflop_table()
    return _PRE[preflop_class([to_int(c) for c in hole])]


def equity(hole, board, sims=100, dead=None):
    """dead: cards known to be out of play (e.g. unpicked bazaar market cards)."""
    return _mc([to_int(c) for c in hole], [to_int(c) for c in board], sims * SLOW, _rng,
               [to_int(c) for c in (dead or [])])


def pot_odds(to_call, pot):
    return to_call / (pot + to_call) if to_call > 0 else 0.0


_build_preflop_table()
