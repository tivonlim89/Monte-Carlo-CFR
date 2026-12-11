"""Precompute a pool of random deals with their card-abstraction buckets.

This is the mini version of the C# OCHS/EMD tables: instead of clustering
every possible hand, each sampled deal stores, for both players,
  * the lossless preflop class (169 classes, like the C# code), and
  * Monte Carlo equity on the flop, turn and river,
which are turned into equity buckets by quantile thresholds per street.
Training then samples deals from this pool, so no hand is evaluated during training.

Usage: python build_pool.py [n_deals] [samples]
"""
import bisect
import multiprocessing as mp
import os
import pickle
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from abstraction import N_EQ, post_bucket  # noqa: E402
from cards import DECK, equity, evaluate, preflop_class  # noqa: E402

N_BUCKETS = 12
HERE = os.path.dirname(os.path.abspath(__file__))
POOL_PATH = os.path.join(HERE, "pool.pkl")


def _make_deals(args):
    n, seed, samples = args
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        cards = rng.sample(DECK, 9)
        holes = [cards[0:2], cards[2:4]]
        board = cards[4:9]
        eq = [[equity(h, board[:k], samples, rng) for k in (3, 4, 5)] for h in holes]
        v0 = evaluate(holes[0] + board)
        v1 = evaluate(holes[1] + board)
        sd = 1 if v0 > v1 else (-1 if v0 < v1 else 0)
        out.append((holes, board, [preflop_class(h) for h in holes], eq, sd))
    return out


def thresholds_from(values, n_buckets=N_BUCKETS):
    values = sorted(values)
    return [values[len(values) * i // n_buckets] for i in range(1, n_buckets)]


def bucket_of(eq, thresholds):
    return bisect.bisect_right(thresholds, eq)


def compact_deal(d, th_v2, th_v1):
    """(preflop classes, v2 buckets[player][street-1], showdown, v1 equity buckets)."""
    holes, board, pre, eq, sd = d
    v2 = [[post_bucket(eq[p][k], holes[p], board[:k + 3], th_v2[k]) for k in range(3)] for p in (0, 1)]
    v1 = [[bucket_of(eq[p][k], th_v1[k]) for k in range(3)] for p in (0, 1)]
    return (pre, v2, sd, v1)


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 60000
    samples = int(sys.argv[2]) if len(sys.argv) > 2 else 48
    procs = os.cpu_count() or 1
    chunk = 500
    jobs = [(min(chunk, n - i), 1000 + i, samples) for i in range(0, n, chunk)]
    t = time.time()
    deals = []
    with mp.Pool(procs) as pool:
        for part in pool.imap_unordered(_make_deals, jobs):
            deals.extend(part)
            print(f"\r{len(deals)}/{n} deals  {time.time() - t:.0f}s", end="", flush=True)
    print()
    eqs = [[d[3][p][k] for d in deals for p in (0, 1)] for k in range(3)]
    thresholds = [thresholds_from(e, N_EQ) for e in eqs]       # v2: equity part of the bucket
    thresholds_v1 = [thresholds_from(e, N_BUCKETS) for e in eqs]  # v1: equity-only buckets
    # Compact form used by the trainer: (preflop classes, buckets[player][street-1], showdown, v1 buckets)
    compact = [compact_deal(d, thresholds, thresholds_v1) for d in deals]
    with open(POOL_PATH, "wb") as f:
        pickle.dump({"version": 2, "thresholds": thresholds, "thresholds_v1": thresholds_v1,
                     "deals": compact, "samples": samples}, f)
    print(f"Saved {len(compact)} deals to {POOL_PATH}")


if __name__ == "__main__":
    main()
