"""Build the single-file competition bot from the template, the PR #7 tables and a trained
MCCFR strategy.

    python3 competition/cfr/build_bot.py <thresholds.txt> <strategy.txt> [out.py] [min_weight]
"""
import base64
import json
import os
import struct
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
R = "23456789TJQKA"
LIMIT = 1_000_000


def tables():
    d = json.load(open(os.path.join(ROOT, "bazaar", "tables", "tables.json")))
    t0, t1 = [], []
    for hi in range(13):
        for lo in range(13):
            for s in range(2):
                if lo > hi:
                    t0.append(0.0)
                    t1 += [0.0] * 13
                    continue
                k = R[hi] * 2 if hi == lo else R[hi] + R[lo] + ("s" if s else "o")
                t0.append(d["t0"][k])
                t1 += [d["t1"][k][R[o]] for o in range(13)]
    t2 = [d["t2"][R[r]] for r in range(13)]
    return t0, t1, t2


def fmt_list(xs, per=26):
    lines = []
    for i in range(0, len(xs), per):
        lines.append("    " + ", ".join(f"{x:.4f}" for x in xs[i:i + per]) + ",")
    return "[\n" + "\n".join(lines) + "\n]"


def main():
    thr_path, strat_path = sys.argv[1], sys.argv[2]
    out = sys.argv[3] if len(sys.argv) > 3 else os.path.join(HERE, "..", "cfr_bot.py")
    min_w = float(sys.argv[4]) if len(sys.argv) > 4 else 0.0
    t0, t1, t2 = tables()
    params = json.load(open(os.path.join(ROOT, "bazaar", "params.json")))
    thr = [[None, None] for _ in range(4)]
    for line in open(thr_path):
        f = line.split()
        thr[int(f[0])][int(f[1])] = [round(float(x), 5) for x in f[3:]]
    recs, n = [], 0
    for line in open(strat_path):
        f = line.split()
        key, w = int(f[0]), float(f[1])
        if w < min_w:
            continue
        p = [float(x) for x in f[2:7]]
        q = [min(255, int(round(x * 255))) for x in p]
        recs.append(struct.pack("<Q5B", key, *q))
        n += 1
    blob = base64.b85encode(zlib.compress(b"".join(recs), 9)).decode()
    chunks = "\n".join(f'    "{blob[i:i + 96]}"' for i in range(0, len(blob), 96))
    src = open(os.path.join(HERE, "bot_template.py")).read()
    src = (src.replace("__T0__", fmt_list(t0)).replace("__T1__", fmt_list(t1))
           .replace("__T2__", fmt_list(t2))
           .replace("__PARAMS__", json.dumps(params, indent=1, ensure_ascii=True)
                    .replace("true", "True").replace("false", "False").replace("null", "None"))
           .replace("__THR__", repr(thr))
           .replace("__STRAT_INFO__", repr({"infosets": n, "source": os.path.basename(strat_path)}))
           .replace("__STRAT_BLOB__", chunks))
    open(out, "w").write(src)
    size = os.path.getsize(out)
    print(f"{out}: {size} bytes ({size / LIMIT:.1%} of 1 MB), {n} infosets")
    if size > LIMIT:
        sys.exit("TOO LARGE")


if __name__ == "__main__":
    main()
