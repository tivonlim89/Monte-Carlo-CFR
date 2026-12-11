"""Offline-Tabellen fuer die Bazaar-Variante (heads-up NLHE, 1 Karte + 1 Marktkarte).

Erzeugt in bazaar/tables/:
  t0_vs_random.csv   Equity einer 2-Karten-Hand (169 Klassen) gegen eine zufaellige Hand
  t1_vs_known.csv    Equity einer 2-Karten-Hand (169 Klassen) gegen eine Hand, deren eine
                     Karte (Rang r) offen ist; 1 Marktkarte ist tot
  t2_clash.csv       Equity bei einem Clash: eigene Karte Rang r + Zufallskarte gegen
                     zwei unbekannte Karten; 3 Marktkarten tot
  tables.json        Alles zusammen, fuer die Lookup-Tabellen im Bot

Aufruf:  python3 bazaar/build_tables.py [sims_t1=6000] [--demo]
"""
import json
import os
import random
import sys
from multiprocessing import Pool

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "mini_holdem"))
from cards import RANKS, evaluate, preflop_class, preflop_class_name  # noqa: E402

OUT = os.path.join(os.path.dirname(__file__), "tables")
DECK = list(range(52))


def concrete(cls, rng, used):
    """Zufaellige konkrete Karten zu einer 169er-Klasse, die nicht in `used` liegen."""
    r, c = divmod(cls, 13)
    while True:
        if r == c:
            s1, s2 = rng.sample(range(4), 2)
            a, b = r * 4 + s1, r * 4 + s2
        elif r > c:  # suited
            s = rng.randrange(4)
            a, b = r * 4 + s, c * 4 + s
        else:  # offsuit
            s1, s2 = rng.sample(range(4), 2)
            a, b = c * 4 + s1, r * 4 + s2
        if a not in used and b not in used:
            return [a, b]


def showdown(mine, theirs, board):
    m, t = evaluate(mine + board), evaluate(theirs + board)
    return 1.0 if m > t else 0.5 if m == t else 0.0


def cell_t0(args):
    cls, sims, seed = args
    rng = random.Random(seed)
    s = 0.0
    for _ in range(sims):
        mine = concrete(cls, rng, ())
        rest = [c for c in DECK if c not in mine]
        d = rng.sample(rest, 7)
        s += showdown(mine, d[:2], d[2:])
    return cls, s / sims


def cell_t1(args):
    cls, r, sims, seed = args
    rng = random.Random(seed)
    s = 0.0
    n = 0
    for _ in range(sims):
        mine = concrete(cls, rng, ())
        free = [r * 4 + x for x in range(4) if r * 4 + x not in mine]
        if not free:
            return cls, r, None
        known = rng.choice(free)
        rest = [c for c in DECK if c not in mine and c != known]
        d = rng.sample(rest, 7)  # d[0] = tote Marktkarte, d[1] = X, d[2:] = Board
        s += showdown(mine, [known, d[1]], d[2:])
        n += 1
    return cls, r, s / n


def cell_t2(args):
    r, sims, seed = args
    rng = random.Random(seed)
    s = 0.0
    for _ in range(sims):
        h = r * 4 + rng.randrange(4)
        rest = [c for c in DECK if c != h]
        d = rng.sample(rest, 11)  # 3 Markt tot, 1 meine Zusatzkarte, 2 Gegner, 5 Board
        s += showdown([h, d[3]], d[4:6], d[6:11])
    return r, s / sims


def build(sims_t1=6000):
    os.makedirs(OUT, exist_ok=True)
    with Pool() as pool:
        t0 = dict(pool.map(cell_t0, [(c, 3000, 1000 + c) for c in range(169)]))
        t1 = {}
        for cls, r, v in pool.map(cell_t1, [(c, r, sims_t1, c * 13 + r)
                                            for c in range(169) for r in range(13)]):
            t1[(cls, r)] = v
        t2 = dict(pool.map(cell_t2, [(r, 30000, 7000 + r) for r in range(13)]))

    with open(os.path.join(OUT, "t0_vs_random.csv"), "w") as f:
        f.write("hand,equity\n")
        for c in sorted(t0, key=lambda c: -t0[c]):
            f.write(f"{preflop_class_name(c)},{t0[c]:.4f}\n")
    with open(os.path.join(OUT, "t1_vs_known.csv"), "w") as f:
        f.write("hand," + ",".join(f"opp_{RANKS[r]}" for r in range(12, -1, -1)) + "\n")
        for c in sorted(t0, key=lambda c: -t0[c]):
            f.write(preflop_class_name(c) + "," + ",".join(
                f"{t1[(c, r)]:.4f}" for r in range(12, -1, -1)) + "\n")
    with open(os.path.join(OUT, "t2_clash.csv"), "w") as f:
        f.write("my_card_rank,equity\n")
        for r in range(12, -1, -1):
            f.write(f"{RANKS[r]},{t2[r]:.4f}\n")
    with open(os.path.join(OUT, "tables.json"), "w") as f:
        json.dump({
            "t0": {preflop_class_name(c): round(v, 4) for c, v in t0.items()},
            "t1": {preflop_class_name(c): {RANKS[r]: round(t1[(c, r)], 4) for r in range(13)}
                   for c in range(169)},
            "t2": {RANKS[r]: round(t2[r], 4) for r in range(13)},
        }, f, indent=0)
    print("Tabellen geschrieben nach", OUT)


# ---------------------------------------------------------------- Pick-Modell (Demo)
def parse(s):
    return RANKS.index(s[0]) * 4 + "cdhs".index(s[1])


def pick_ev(mine, market, tables, beta=12.0):
    """EV-Proxy (Equity) jeder Wahl gegen ein Softmax-Gegnermodell mit Staerke beta."""
    t0, t1, t2 = tables["t0"], tables["t1"], tables["t2"]
    name = lambda cs: preflop_class_name(preflop_class(cs))  # noqa: E731
    # Gegner kennt seine Karte nicht fuer uns: seine Praeferenz = mittlerer Wert der Marktkarte
    rest = [c for c in DECK if c != mine and c not in market]
    pref = []
    for m in market:
        pref.append(sum(t0[name([x, m])] for x in rest) / len(rest))
    import math
    w = [math.exp(beta * p) for p in pref]
    p_opp = [x / sum(w) for x in w]
    evs = []
    for i, m in enumerate(market):
        ev = 0.0
        for b, mb in enumerate(market):
            u = t2[RANKS[mine >> 2]] if i == b else t1[name([mine, m])][RANKS[mb >> 2]]
            ev += p_opp[b] * u
        evs.append(ev)
    return evs, p_opp


def demo():
    with open(os.path.join(OUT, "tables.json")) as f:
        tables = json.load(f)
    examples = [("7h", ["As", "Kd", "7c"]), ("Qs", ["Ah", "Qd", "3c"]),
                ("2c", ["Ad", "Kh", "Qs"]), ("9s", ["Ac", "Ts", "4d"]),
                ("Ah", ["Ad", "5c", "Kc"]), ("5d", ["5c", "Ah", "Kh"])]
    for beta in (0.0, 12.0, 40.0):
        print(f"\nGegnermodell beta={beta} (0 = zufaellig, 40 = fast immer gierig)")
        for h, mk in examples:
            evs, p = pick_ev(parse(h), [parse(x) for x in mk], tables, beta)
            best = max(range(3), key=lambda i: evs[i])
            print(f"  {h} | Markt {mk} | P(Gegner) {[round(x, 2) for x in p]} | "
                  f"EV {[round(x, 3) for x in evs]} -> {best} ({mk[best]})")


if __name__ == "__main__":
    if "--demo" in sys.argv:
        demo()
    else:
        build(int(sys.argv[1]) if len(sys.argv) > 1 else 6000)
