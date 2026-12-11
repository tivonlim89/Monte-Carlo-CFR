"""External-sampling MCCFR for mini heads-up Hold'em, mirroring the C# Trainer.

Same pieces as Poker-MCCFRM/Trainer.cs and Program.cs:
  * regret matching                      (Infoset.CalculateStrategy)
  * external-sampling traversal           (Trainer.TraverseMCCFR)
  * regret-based pruning after a threshold, 95% of iterations, never on the river
                                          (Trainer.TraverseMCCFRPruned)
  * regret floor
  * Linear CFR discounting d = k/(k+1) until a threshold   (Program.Train)
  * infoset key = betting history + bucket of the current street (imperfect recall)
Difference: the average strategy is accumulated at the opponent's nodes on every
street (standard external-sampling averaging) instead of the C# preflop-only
sampled action counter, so the bot has an average strategy for every street.

Usage: python train.py [minutes]
"""
import os
import pickle
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from game import apply_action, initial_state, legal_actions, utility  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
POOL_PATH = os.path.join(HERE, "pool.pkl")
STRATEGY_PATH = os.path.join(HERE, "strategy.pkl")

# Scaled from Global.cs (C = -100000, floor = -110000 with 200-chip stacks).
PRUNE_C = -20000.0
REGRET_FLOOR = -22000.0
PRUNE_AFTER = 300_000        # iterations before pruning starts (PruneThreshold)
LCFR_UNTIL = 400_000         # stop discounting after this (LCFRThreshold)
DISCOUNT_EVERY = 20_000      # DiscountInterval


def infoset_key(s, deal):
    street, hist, _, _, p, _, _ = s
    bucket = deal[0][p] if street == 0 else deal[1][p][street - 1]
    return f"{street}.{bucket}|{hist}"


def regret_matching(reg):
    pos = [r if r > 0 else 0.0 for r in reg]
    total = sum(pos)
    if total > 0:
        return [x / total for x in pos]
    n = len(reg)
    return [1.0 / n] * n


class Trainer:
    def __init__(self):
        self.nodes = {}  # key -> [regrets, strategy_sum, actions]

    def node(self, s, deal):
        key = infoset_key(s, deal)
        n = self.nodes.get(key)
        if n is None:
            acts = legal_actions(s)
            n = [[0.0] * len(acts), [0.0] * len(acts), acts]
            self.nodes[key] = n
        return n

    def traverse(self, s, traverser, deal, prune):
        if s[0] == "F" or s[0] == "S":
            return utility(s, traverser, deal[2])
        reg, ssum, acts = self.node(s, deal)
        sigma = regret_matching(reg)
        if s[4] == traverser:
            vals = [None] * len(acts)
            ev = 0.0
            do_prune = prune and s[0] != 3  # full MCCFR on the last betting round
            for i, a in enumerate(acts):
                if do_prune and reg[i] <= PRUNE_C:
                    continue
                v = self.traverse(apply_action(s, a), traverser, deal, prune)
                vals[i] = v
                ev += sigma[i] * v
            for i, v in enumerate(vals):
                if v is not None:
                    r = reg[i] + v - ev
                    reg[i] = r if r > REGRET_FLOOR else REGRET_FLOOR
            return ev
        for i, x in enumerate(sigma):
            ssum[i] += x
        r = random.random()
        i = 0
        acc = sigma[0]
        while r > acc and i < len(sigma) - 1:
            i += 1
            acc += sigma[i]
        return self.traverse(apply_action(s, acts[i]), traverser, deal, prune)

    def discount(self, d):
        for reg, ssum, _ in self.nodes.values():
            for i in range(len(reg)):
                reg[i] *= d
                ssum[i] *= d

    def save(self, iterations, path=STRATEGY_PATH):
        avg = {}
        for key, (_, ssum, acts) in self.nodes.items():
            total = sum(ssum)
            if total > 0:
                avg[key] = (acts, [x / total for x in ssum])
        tmp = path + ".tmp"
        with open(tmp, "wb") as f:
            pickle.dump({"iterations": iterations, "strategy": avg}, f)
        os.replace(tmp, path)


def main():
    minutes = float(sys.argv[1]) if len(sys.argv) > 1 else 15
    with open(POOL_PATH, "rb") as f:
        deals = pickle.load(f)["deals"]
    trainer = Trainer()
    root = initial_state()
    start = time.time()
    deadline = start + minutes * 60
    t = 0
    while time.time() < deadline:
        t += 1
        deal = random.choice(deals)
        prune = t > PRUNE_AFTER and random.random() >= 0.05
        for traverser in (0, 1):
            trainer.traverse(root, traverser, deal, prune)
        if t < LCFR_UNTIL and t % DISCOUNT_EVERY == 0:
            k = t / DISCOUNT_EVERY
            trainer.discount(k / (k + 1))
        if t % 50_000 == 0:
            el = time.time() - start
            print(f"iter {t:,}  infosets {len(trainer.nodes):,}  {t / el:,.0f} it/s  {el / 60:.1f} min",
                  flush=True)
            trainer.save(t)
    trainer.save(t)
    print(f"Done: {t:,} iterations, {len(trainer.nodes):,} infosets, saved to {STRATEGY_PATH}")


if __name__ == "__main__":
    main()
