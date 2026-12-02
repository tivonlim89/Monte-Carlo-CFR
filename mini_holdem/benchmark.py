"""Sanity check: the trained bot vs simple opponents, in big blinds per 100 hands.

Opponents: 'calling station' (always check/call) and 'random' (uniform legal action).
Seats alternate each hand. Uses deals from pool.pkl so buckets are precomputed.

Usage: python benchmark.py [hands]
"""
import os
import pickle
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from game import BB, apply_action, initial_state, is_terminal, legal_actions, utility  # noqa: E402
from train import POOL_PATH, STRATEGY_PATH, infoset_key  # noqa: E402


def bot_action(s, deal, strategy):
    acts = legal_actions(s)
    entry = strategy.get(infoset_key(s, deal))
    if entry is None or entry[0] != acts:
        return random.choice(acts)
    return random.choices(acts, entry[1])[0]


def play(deal, bot_seat, strategy, opponent):
    s = initial_state()
    while not is_terminal(s):
        if s[4] == bot_seat:
            a = bot_action(s, deal, strategy)
        else:
            acts = legal_actions(s)
            a = "c" if opponent == "station" else random.choice(acts)
        s = apply_action(s, a)
    return utility(s, bot_seat, deal[2])


def main():
    hands = int(sys.argv[1]) if len(sys.argv) > 1 else 100_000
    with open(POOL_PATH, "rb") as f:
        deals = pickle.load(f)["deals"]
    with open(STRATEGY_PATH, "rb") as f:
        data = pickle.load(f)
    strategy = data["strategy"]
    print(f"Strategy: {data['iterations']:,} iterations, {len(strategy):,} infosets")
    for opp in ("station", "random"):
        total = sum(play(random.choice(deals), h % 2, strategy, opp) for h in range(hands))
        print(f"vs {opp:8s}: {100 * total / hands / BB:+.1f} BB/100 over {hands:,} hands")


if __name__ == "__main__":
    main()
