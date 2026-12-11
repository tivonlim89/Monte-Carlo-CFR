"""All-in bot: goes all-in every time it is its turn.

Shoving every hand ends every hand preflop: either the opponent folds to the
shove, or the chips go in and the board runs out. So the opponents only need
their preflop rules, and no pool.pkl or strategy.pkl is required.

The bot plays against the rule-based types from match.py (NIT, TAG, LAG,
Station) and, if a trained strategy.pkl exists, against the MCCFR bot.

Usage: python allin_bot.py [hands] [seed]
"""
import os
import pickle
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cards import DECK, evaluate, preflop_class  # noqa: E402
from game import BB, apply_action, initial_state, is_terminal, legal_actions, utility  # noqa: E402
from bot import bot  # noqa: E402
from match import TACTICS, preflop_percentiles, summary  # noqa: E402


def allin_bot(s, deal=None, pct=None):
    """Always all-in. If all-in is not offered (already all-in), call."""
    a = bot(s)
    assert a in legal_actions(s)
    return a


def random_deal(rng):
    """(preflop classes, None, showdown) — the same layout match.py's opponents read."""
    cards = rng.sample(DECK, 9)
    holes = [cards[0:2], cards[2:4]]
    board = cards[4:9]
    v0, v1 = evaluate(holes[0] + board), evaluate(holes[1] + board)
    sd = 1 if v0 > v1 else (-1 if v0 < v1 else 0)
    return [preflop_class(h) for h in holes], None, sd


def play_hand(deal, bot_seat, opponent, pct):
    s = initial_state()
    while not is_terminal(s):
        a = allin_bot(s) if s[4] == bot_seat else opponent(s, deal, pct)
        s = apply_action(s, a)
    return utility(s, bot_seat, deal[2])


def mccfr_opponent():
    """The trained MCCFR bot as an opponent, or None without strategy.pkl."""
    from train import STRATEGY_PATH, infoset_key
    if not os.path.exists(STRATEGY_PATH):
        return None
    with open(STRATEGY_PATH, "rb") as f:
        strategy = pickle.load(f)["strategy"]

    def play(s, deal, pct):
        acts = legal_actions(s)
        entry = strategy.get(infoset_key(s, deal))  # preflop key only needs the class
        if entry is None or entry[0] != acts:
            return random.choice(acts)
        return random.choices(acts, entry[1])[0]
    return play


def main():
    hands = int(sys.argv[1]) if len(sys.argv) > 1 else 20_000
    seed = int(sys.argv[2]) if len(sys.argv) > 2 else 2026
    pct = preflop_percentiles()
    opponents = dict(TACTICS)
    mccfr = mccfr_opponent()
    if mccfr:
        opponents["MCCFR bot"] = mccfr
    print(f"All-in bot, {hands:,} hands per opponent (positive = all-in bot wins)")
    for name, opp in opponents.items():
        rng = random.Random(seed)
        random.seed(seed)
        res = [play_hand(random_deal(rng), h % 2, opp, pct) for h in range(hands)]
        bb, ci = summary(res)
        print(f"  vs {name:10s} {bb:+8.1f} BB/100  (±{ci:.1f})")


if __name__ == "__main__":
    main()
