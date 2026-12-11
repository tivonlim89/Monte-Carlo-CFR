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
from abstraction import human_adjust  # noqa: E402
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


def eqb(deal, p, street):
    """Opponents' postflop strength: the equity-only bucket 0..11 (v1 scheme)."""
    return deal[3][p][street - 1] if len(deal) > 3 else deal[1][p][street - 1]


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
    b = eqb(deal, p, s[0])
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
    b = eqb(deal, p, s[0])
    if facing_allin(s):
        return "c" if b >= 8 else "f"
    if b >= 9:
        return pick(acts, "p", "a", "c")
    if b >= 6:
        return pick(acts, "h", "c") if tc == 0 else "c"
    if tc == 0 and preflop_raiser(s) == p and rng.random() < 0.4:
        return pick(acts, "h", "c")
    return pick(acts, "f") if tc > 0 else "c"


HUMAN = {"on": False}  # apply the human all-in prior (abstraction.human_adjust)


def bot(s, deal, strategy):
    acts = legal_actions(s)
    entry = strategy.get(infoset_key(s, deal))
    if entry is None or entry[0] != acts:
        return random.choice(acts)
    probs = entry[1]
    if HUMAN["on"] and s[0] > 0:
        probs = human_adjust(s, deal[1][s[4]][s[0] - 1], acts, probs, STACK)
    return random.choices(acts, probs)[0]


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


def lag(s, deal, pct, rng=random):
    """Loose-aggressive: plays ~50% of hands, raises a lot, bluffs often."""
    acts = legal_actions(s)
    p = s[4]
    tc = to_call(s)
    if s[0] == 0:
        q = pct[deal[0][p]]
        if facing_allin(s):
            return "c" if q < 0.20 else pick(acts, "f")
        if preflop_raiser(s) is None:
            return pick(acts, "p", "h", "c") if q < 0.50 else (pick(acts, "f") if tc > 0 else "c")
        if q < 0.20:
            return pick(acts, "p", "a", "c")
        if q < 0.50:
            return "c"
        return pick(acts, "f")
    b = eqb(deal, p, s[0])
    if facing_allin(s):
        return "c" if b >= 6 else "f"
    if b >= 9:
        return pick(acts, "p", "a", "c")
    if tc == 0:
        return pick(acts, "p", "h", "c") if (b >= 6 or rng.random() < 0.6) else "c"
    if b >= 4:
        return "c"
    return pick(acts, "f")


def station(s, deal, pct):
    """Calling station: never folds, never raises."""
    return "c"


TACTICS = {"NIT": nit, "TAG": tag, "LAG": lag, "Station": station}


class Switcher:
    """Changes to a different, randomly chosen tactic every 2 hands."""

    def __init__(self, names, every=2, seed=99):
        self.names = names
        self.every = every
        self.rng = random.Random(seed)
        self.current = self.rng.choice(names)
        self.log = []

    def new_hand(self, h):
        if h > 0 and h % self.every == 0:
            self.current = self.rng.choice([n for n in self.names if n != self.current])
        self.log.append(self.current)

    def __call__(self, s, deal, pct):
        return TACTICS[self.current](s, deal, pct)


def run_tracked(hands, opponent, deals, strategy, pct):
    """Like run(), also returning the per-hand results for breakdowns."""
    results = []
    for h in range(hands):
        if hasattr(opponent, "new_hand"):
            opponent.new_hand(h)
        r, _, _ = play_hand(random.choice(deals), h % 2, strategy, opponent, pct)
        results.append(r)
    return results


def summary(results):
    n = len(results)
    mean = sum(results) / n
    var = sum((x - mean) ** 2 for x in results) / max(1, n - 1)
    return 100 * mean / BB, 1.96 * 100 * (var / n) ** 0.5 / BB


def fresh_deals(n, pool, seed=777):
    """Brand-new deals never used in training, bucketed with the training thresholds."""
    import multiprocessing as mp
    from build_pool import _make_deals, bucket_of, compact_deal
    jobs = [(min(500, n - i), seed + i, 64) for i in range(0, n, 500)]
    with mp.Pool(os.cpu_count() or 1) as mpool:
        raw = [d for part in mpool.map(_make_deals, jobs) for d in part]
    if "thresholds_v1" in pool:
        return [compact_deal(d, pool["thresholds"], pool["thresholds_v1"]) for d in raw]
    th = pool["thresholds"]
    return [(d[2], [[bucket_of(d[3][p][k], th[k]) for k in range(3)] for p in (0, 1)], d[4]) for d in raw]


def line(name, results):
    bb, ci = summary(results)
    return f"{name:28s} {len(results):>7,} hands  {bb:+6.1f} BB/100  (±{ci:.1f})"


def head_to_head(hands, deals, s_new, s_old, human=False):
    """Bot v2 (seat alternates) vs bot v1 on v2-format deals. Result from v2's view."""
    res = []
    for h in range(hands):
        d = random.choice(deals)
        new_view, old_view = (d[0], d[1], d[2]), (d[0], d[3], d[2])
        seat = h % 2
        s = initial_state()
        while not is_terminal(s):
            if s[4] == seat:
                HUMAN["on"] = human
                a = bot(s, new_view, s_new)
            else:
                HUMAN["on"] = False
                a = bot(s, old_view, s_old)
            s = apply_action(s, a)
        res.append(utility(s, seat, d[2]))
    HUMAN["on"] = False
    return res


def spot_stats(strategy):
    """What the v2 strategy learned in the spots the user asked about."""
    from abstraction import decode
    call = {}
    bluff = {}
    for key, (acts, pr) in strategy.items():
        st = int(key[0])
        if st == 0:
            continue
        e, thr, scare, imp = decode(int(key.split("|")[0].split(".")[1]))
        if st == 3 and acts == ["f", "c"]:  # facing an all-in on the river
            call.setdefault((thr > 0, imp), []).append(pr[1])
        if st >= 2 and "f" not in acts and e <= 2 and imp == 0:  # weak hand, nobody bet yet
            bet = sum(x for a, x in zip(acts, pr) if a in "hpa")
            bluff.setdefault(scare, []).append(bet)
    avg = lambda xs: sum(xs) / len(xs) if xs else float("nan")
    print("River, facing all-in -> average call probability:")
    for (thr, imp), xs in sorted(call.items()):
        print(f"  board {'threatening' if thr else 'dry        '} | own cards {'improve the board' if imp else 'add nothing      '}: {avg(xs):.0%}")
    print("Turn/river, weak hand, checked to -> average bet (bluff) probability:")
    for sc, xs in sorted(bluff.items()):
        print(f"  {'scare card just came' if sc else 'no scare card       '}: {avg(xs):.0%}")


def main():
    hands = int(sys.argv[1]) if len(sys.argv) > 1 else 100
    seed = int(sys.argv[2]) if len(sys.argv) > 2 else 2026
    mode = sys.argv[3] if len(sys.argv) > 3 else "nit-tag"
    with open(POOL_PATH, "rb") as f:
        pool = pickle.load(f)
    deals = pool["deals"]
    with open(STRATEGY_PATH, "rb") as f:
        strategy = pickle.load(f)["strategy"]
    pct = preflop_percentiles()
    if mode == "nit-tag":
        for name, opp in (("NIT", nit), ("TAG", tag)):
            random.seed(seed)
            r = run(hands, opp, deals, strategy, pct)
            print(f"{name}: {hands} hands | bot {r['chips']:+d} chips = {r['bb100']:+.1f} BB/100 "
                  f"(±{1.96 * r['se_bb100']:.1f} 95% CI) | bot won {r['won']}, lost {r['lost']}, "
                  f"split {r['split']} | showdowns {r['showdowns']} | biggest pot result "
                  f"{r['biggest'][0]:+d} (hand #{r['biggest'][1]})")
        return
    if mode == "leakcheck":
        random.seed(seed)
        mirror = run_tracked(hands, lambda s, d, p: bot(s, d, strategy), deals, strategy, pct)
        print(line("Bot vs itself (pool deals)", mirror))
        new = fresh_deals(20_000, pool)
        print(f"Generated {len(new):,} fresh deals not used in training")
        for name in ("NIT", "TAG"):
            random.seed(seed)
            print(line(f"{name} on training deals", run_tracked(hands, TACTICS[name], deals, strategy, pct)))
            random.seed(seed)
            print(line(f"{name} on FRESH deals", run_tracked(hands, TACTICS[name], new, strategy, pct)))
        return
    if mode == "compare":
        with open(os.path.join(os.path.dirname(STRATEGY_PATH), "strategy_v1.pkl"), "rb") as f:
            s_old = pickle.load(f)["strategy"]
        new = fresh_deals(20_000, pool, seed=seed * 1000)
        old_view = [(d[0], d[3], d[2]) for d in new]
        spot_stats(strategy)
        rows = [("v1 (equity only)", s_old, old_view, False), ("v2 (board-aware)", strategy, new, False),
                ("v2 + human prior", strategy, new, True)]
        opps = [("NIT", nit), ("TAG", tag), ("LAG", lag), ("Station", station)]
        print(f"{'':18s}" + "".join(f"{n:>10s}" for n, _ in opps) + f"{'Switcher':>10s}")
        for name, strat, dl, human in rows:
            HUMAN["on"] = human
            cells = []
            for _, opp in opps:
                random.seed(seed)
                cells.append(summary(run_tracked(hands, opp, dl, strat, pct))[0])
            random.seed(seed)
            cells.append(summary(run_tracked(hands, Switcher(list(TACTICS)), dl, strat, pct))[0])
            print(f"{name:18s}" + "".join(f"{c:>+10.1f}" for c in cells))
        HUMAN["on"] = False
        random.seed(seed)
        print(line("Head-to-head v2 vs v1", head_to_head(hands, new, strategy, s_old)))
        random.seed(seed)
        print(line("Head-to-head v2+prior vs v1", head_to_head(hands, new, strategy, s_old, True)))
        return
    if mode == "switcher":
        new = fresh_deals(20_000, pool, seed=seed * 1000)
        random.seed(seed)
        sw = Switcher(list(TACTICS))
        res = run_tracked(hands, sw, new, strategy, pct)
        print(line("Switcher (all hands)", res))
        for name in TACTICS:
            part = [r for r, t in zip(res, sw.log) if t == name]
            print(line(f"  while playing {name}", part))


if __name__ == "__main__":
    main()
