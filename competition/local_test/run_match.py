"""Play competition/bot.py against sparring partners in the local stand-in engine.

    python3 competition/local_test/run_match.py [hands] [stack] [variant]   (defaults 2000, 100, bazaar)
    variant: "bazaar" (round 1 rule) or "plain"; VARIANT=plain env var works too
    MCC_SLOW=5 python3 ...   makes the mcc stand-in's equity 5x slower

Opponents: the starter bot, a calling station, a random player and a maniac.
Results are big blinds per 100 hands for our bot, with a 95% confidence interval.
"""
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)                       # local mcc stand-in
sys.path.insert(0, os.path.join(HERE, ".."))   # competition/bot.py
import bot as ours  # noqa: E402
import mcc  # noqa: E402
import starter_bot  # noqa: E402
from engine import run_match  # noqa: E402


class Station:
    def act(self, s):
        return {"action": "call"} if "call" in s["legal"] else {"action": "check"}


class ExampleBot:
    """Bazaar example from the round rules: pick the market card that makes the best
    two-card hand; act on equity with the other market cards dead."""

    def pick(self, s):
        mine = s["hole"][0]
        return max(range(3), key=lambda i: mcc.preflop_strength([mine, s["market"][i]]))

    def act(self, s):
        dead = [c for c in s.get("market", []) if c not in s["hole"]]
        eq = mcc.equity(s["hole"], s["board"], sims=100, dead=dead)
        if "raise" in s["legal"] and eq > 0.7:
            return {"action": "raise", "amount": s["min_raise"]}
        if s["to_call"] == 0:
            return {"action": "check"}
        if eq > mcc.pot_odds(s["to_call"], s["pot"]):
            return {"action": "call"}
        return {"action": "fold"}


class RandomBot:
    def pick(self, s):
        return random.randrange(3)

    def act(self, s):
        a = random.choice(s["legal"])
        if a == "raise":
            return {"action": "raise", "amount": random.randint(s["min_raise"], s["max_raise"])}
        return {"action": a}


class Maniac:
    def act(self, s):
        if "raise" in s["legal"] and random.random() < 0.6:
            amt = s["opp_street_bet"] + s["pot"] + s["to_call"]
            return {"action": "raise", "amount": max(s["min_raise"], min(amt, s["max_raise"]))}
        return {"action": "call"} if "call" in s["legal"] else {"action": "check"}


def main():
    hands = int(sys.argv[1]) if len(sys.argv) > 1 else 2000
    stack = int(sys.argv[2]) if len(sys.argv) > 2 else 100
    variant = sys.argv[3] if len(sys.argv) > 3 else os.environ.get("VARIANT", "bazaar")
    slow = os.environ.get("MCC_SLOW", "1")
    print(f"variant {variant}: {hands} hands per match (duplicate deals, halves of 20 deals with fresh bots), "
          f"stacks {stack} = {stack // 2} BB, mcc slowdown x{slow}")
    print(f"{'opponent':16s} {'BB/100':>8s} {'95% CI':>7s} {'faults':>7s} {'fault%':>7s} "
          f"{'avg ms':>7s} {'max ms':>7s} {'min bank ms':>12s} {'opp faults':>10s}")
    examples = []
    first = ("Example bot", ExampleBot) if variant == "bazaar" else ("Starter bot", starter_bot.Bot)
    for name, opp in (first, ("Calling station", Station),
                      ("Random", RandomBot), ("Maniac", Maniac), ("Ours (sanity)", ours.Bot)):
        r = run_match(ours.Bot, opp, hands=hands, stack=stack, seed=7, names=("ours", name), variant=variant)
        a = r["a"]
        print(f"{name:16s} {r['bb100']:+8.1f} {r['ci']:>7.1f} {a['faults']:>7d} {a['fault_pct']:>6.2f}% "
              f"{a['ms_avg']:>7.2f} {a['ms_max']:>7.1f} {a['min_bank_ms']:>12.0f} {r['b']['faults']:>10d}")
        if a["faults"] or a["bank_outs"]:
            print(f"    late {a['late']}, illegal {a['illegal']}, crashes {a['crashes']}, "
                  f"bad picks {a['bad_picks']}, bank empty {a['bank_outs']}x")
            examples += [(name, e) for e in a["examples"]]
    for name, (kind, state, move) in examples[:3]:
        print(f"Fault example vs {name}: {kind}; move={move}; state={state}")


if __name__ == "__main__":
    main()
