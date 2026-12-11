"""Benchmark a single-file bot against sparring partners in the local engine, all cores.

    python3 competition/cfr/bench.py [bot.py] [hands] [procs]
"""
import importlib.util
import os
import sys
from multiprocessing import Pool

HERE = os.path.dirname(os.path.abspath(__file__))
LT = os.path.join(HERE, "..", "local_test")
sys.path.insert(0, LT)
sys.path.insert(0, os.path.join(HERE, ".."))


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def opponents():
    import run_match as rm
    mc = load(os.path.join(HERE, "..", "bot.py"), "mc_bot")
    return {"Example bot": rm.ExampleBot, "MC bot (PR5)": mc.Bot, "Calling station": rm.Station,
            "Random": rm.RandomBot, "Maniac": rm.Maniac}


def job(args):
    path, opp, hands, seed = args
    from engine import run_match
    ours = load(path, "ours")
    opp_cls = opponents()[opp]
    return opp, seed, run_match(ours.Bot, opp_cls, hands=hands, seed=seed, names=("ours", opp), variant="bazaar")


def main():
    path = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "cfr_bot.py"))
    hands = int(sys.argv[2]) if len(sys.argv) > 2 else 2000
    procs = int(sys.argv[3]) if len(sys.argv) > 3 else os.cpu_count()
    opps = sys.argv[4].split(",") if len(sys.argv) > 4 else list(opponents())
    seeds = [11, 22, 33, 44]
    with Pool(procs) as pool:
        res = pool.map(job, [(path, o, hands // len(seeds), s) for o in opps for s in seeds])
    print(f"{os.path.basename(path)}: {hands} hands per opponent (duplicate, halves of 20 deals)")
    print(f"{'opponent':16s} {'bb/100':>8s} {'±95%':>6s} {'faults':>6s} {'avg ms':>7s} {'max ms':>7s} {'min bank':>9s}")
    tot = []
    for o in opps:
        rs = [r for (oo, s, r) in res if oo == o]
        bb = sum(r["bb100"] for r in rs) / len(rs)
        ci = (sum(r["ci"] ** 2 for r in rs) ** 0.5) / len(rs)
        f = sum(r["a"]["faults"] for r in rs)
        dec = sum(r["a"]["decisions"] for r in rs)
        avg = sum(r["a"]["ms_avg"] * r["a"]["decisions"] for r in rs) / max(1, dec)
        mx = max(r["a"]["ms_max"] for r in rs)
        mb = min(r["a"]["min_bank_ms"] for r in rs)
        tot.append(max(-150, min(150, bb)))
        print(f"{o:16s} {bb:+8.1f} {ci:6.1f} {f:6d} {avg:7.2f} {mx:7.1f} {mb:9.0f}")
        for r in rs:
            for e in r["a"]["examples"][:1]:
                print("   fault:", e[0], e[2])
    print(f"mean (capped ±150): {sum(tot) / len(tot):+.1f}")


if __name__ == "__main__":
    main()
