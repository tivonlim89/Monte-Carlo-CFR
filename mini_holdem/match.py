"""Match the trained MCCFR bot against classic rule-based player types.

NIT  - very tight, passive-ish: plays only ~12% of hands, raises premiums,
       bets only very strong made hands, never bluffs.
TAG  - tight-aggressive: plays ~25% of hands, always enters with a raise,
       re-raises the top ~10%, bets strong hands for value, bets medium hands,
       and continuation-bets ~40% as a bluff when it was the preflop raiser.

Opponents read the same precomputed buckets as the bot (preflop class and
postflop equity bucket 0..11), so nobody sees the other's cards.
Seats alternate every hand.

Usage: python match.py [hands] [seed]
"""
import os
import pickle
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cards import DECK, equity, preflop_class_name  # noqa: E402
from game import BB, STACK, apply_action, initial_state, is_terminal, legal_actions, utility  # noqa: E402
from train import POOL_PATH, STRATEGY_PATH, infoset_key  # noqa: E402


def preflop_percentiles(samples=3000, seed=7):
    """Percentile (0 = best) of each of the 169 classes, weighted by combos."""
    rng = random.Random(seed)
    strength = {}
    for cls in range(169):
        r, c = divmod(cls, 13)
        if r == c:
            hole = [r * 4, r * 4 + 1]
        elif r > c:  # suited
            hole = [r * 4, c * 4]
        else:        # offsuit
            hole = [c * 4, r * 4 + 1]
        strength[cls] = equity(hole, [], samples, rng)
    order = sorted(strength, key=strength.get, reverse=True)
    pct, seen = {}, 0
    for cls in order:
        name = preflop_class_name(cls)
        combos = 6 if len(name) == 2 else (4 if name.endswith("s") else 12)
        pct[cls] = (seen + combos / 2) / 1326
        seen += combos
    return pct


def pick(acts, *prefs):
    for a in prefs:
        if a in acts:
            return a
    return "c" if "c" in acts else acts[0]


def to_call(s):
    p = s[4]
    return (s[3] - s[2]) if p == 0 else (s[2] - s[3])


def facing_allin(s):
    p = s[4]
    return (s[3] if p == 0 else s[2]) == STACK


def preflop_raiser(s):
    pre = s[1].split("/")[0]
    raiser = None
    for i, a in enumerate(pre):
        if a != "c":
            raiser = i % 2
    return raiser


def nit(s, deal, pct):
    acts = legal_actions(s)
    p = s[4]
    if s[0] == 0:
        q = pct[deal[0][p]]
        if facing_allin(s):
            return "c" if q < 0.05 else pick(acts, "f")
        if q < 0.05:
            return pick(acts, "p", "h", "c")
        if q < 0.12:
            return "c" if preflop_raiser(s) is not None else pick(acts, "p", "h", "c")
        return pick(acts, "f") if to_call(s) > 0 else "c"
    b = deal[1][p][s[0] - 1]
    if facing_allin(s):
        return "c" if b >= 10 else "f"
    if b >= 10:
        return pick(acts, "p", "h", "c")
    if b >= 8:
        return "c"
    return pick(acts, "f") if to_call(s) > 0 else "c"


def tag(s, deal, pct, rng=random):
    acts = legal_actions(s)
    p = s[4]
    tc = to_call(s)
    if s[0] == 0:
        q = pct[deal[0][p]]
        if facing_allin(s):
            return "c" if q < 0.08 else pick(acts, "f")
        if preflop_raiser(s) is None:                      # first in / limped pot
            return pick(acts, "p", "h", "c") if q < 0.25 else (pick(acts, "f") if tc > 0 else "c")
        if q < 0.10:
            return pick(acts, "p", "a", "c")
        if q < 0.25:
            return "c"
        return pick(acts, "f")
    b = deal[1][p][s[0] - 1]
    if facing_allin(s):
        return "c" if b >= 8 else "f"
    if b >= 9:
        return pick(acts, "p", "a", "c")
    if b >= 6:
        return pick(acts, "h", "c") if tc == 0 else "c"
    if tc == 0 and preflop_raiser(s) == p and rng.random() < 0.4:
        return pick(acts, "h", "c")
    return pick(acts, "f") if tc > 0 else "c"


def bot(s, deal, strategy):
    acts = legal_actions(s)
    entry = strategy.get(infoset_key(s, deal))
    if entry is None or entry[0] != acts:
        return random.choice(acts)
    return random.choices(acts, entry[1])[0]


def play_hand(deal, bot_seat, strategy, opponent, pct):
    s = initial_state()
    while not is_terminal(s):
        if s[4] == bot_seat:
            a = bot(s, deal, strategy)
        else:
            a = opponent(s, deal, pct)
        s = apply_action(s, a)
    showdown = s[0] == "S"
    return utility(s, bot_seat, deal[2]), showdown, s


def run(hands, opponent, deals, strategy, pct):
    total, won, lost, showdowns, biggest = 0, 0, 0, 0, (0, None)
    results = []
    for h in range(hands):
        deal = random.choice(deals)
        r, sd, s = play_hand(deal, h % 2, strategy, opponent, pct)
        results.append(r)
        total += r
        won += r > 0
        lost += r < 0
        showdowns += sd
        if abs(r) > abs(biggest[0]):
            biggest = (r, h + 1)
    mean = total / hands
    var = sum((x - mean) ** 2 for x in results) / max(1, hands - 1)
    se = (var / hands) ** 0.5
    return {"chips": total, "bb100": 100 * mean / BB, "se_bb100": 100 * se / BB,
            "won": won, "lost": lost, "split": hands - won - lost,
            "showdowns": showdowns, "biggest": biggest}


def main():
    hands = int(sys.argv[1]) if len(sys.argv) > 1 else 100
    seed = int(sys.argv[2]) if len(sys.argv) > 2 else 2026
    with open(POOL_PATH, "rb") as f:
        deals = pickle.load(f)["deals"]
    with open(STRATEGY_PATH, "rb") as f:
        strategy = pickle.load(f)["strategy"]
    pct = preflop_percentiles()
    for name, opp in (("NIT", nit), ("TAG", tag)):
        random.seed(seed)
        r = run(hands, opp, deals, strategy, pct)
        print(f"{name}: {hands} hands | bot {r['chips']:+d} chips = {r['bb100']:+.1f} BB/100 "
              f"(±{1.96 * r['se_bb100']:.1f} 95% CI) | bot won {r['won']}, lost {r['lost']}, "
              f"split {r['split']} | showdowns {r['showdowns']} | biggest pot result "
              f"{r['biggest'][0]:+d} (hand #{r['biggest'][1]})")


if __name__ == "__main__":
    main()
