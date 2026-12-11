"""Export the trained strategy for the browser UI (ui/index.html).

Writes ui/strategy.json:
  {"iterations": N, "thresholds": [[flop], [turn], [river]],
   "s": {"<street>.<bucket>|<history>": [p0, p1, ...]}}
Probabilities are in percent (ints) in the same order as game.legal_actions.

Usage: python export_ui.py
"""
import json
import os
import pickle
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    with open(os.path.join(HERE, "strategy.pkl"), "rb") as f:
        data = pickle.load(f)
    with open(os.path.join(HERE, "pool.pkl"), "rb") as f:
        thresholds = pickle.load(f)["thresholds"]
    s = {}
    for key, (acts, probs) in data["strategy"].items():
        pct = [round(100 * p) for p in probs]
        if max(pct) == 0:
            continue
        s[key] = pct
    from abstraction import HUMAN_PRIOR, N_EQ
    out = {"iterations": data["iterations"], "n_eq": N_EQ, "human_prior": HUMAN_PRIOR,
           "thresholds": [[round(t, 4) for t in th] for th in thresholds], "s": s}
    path = os.path.join(HERE, "ui", "strategy.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(out, f, separators=(",", ":"))
    print(f"Wrote {len(s):,} infosets to {path} ({os.path.getsize(path) / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
