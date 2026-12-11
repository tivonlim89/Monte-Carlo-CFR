"""Postflop card abstraction v2: equity plus board texture.

v1 bucketed a hand only by its equity against a random hand, so "the board
plays two pair, I have an ace kicker" looked like a strong hand. v2 adds what a
human reads from the board:

  threat     0..2  how many strong hands the board allows: paired board
                   (full house / quads), 3+ of a suit (flush), 3 ranks within
                   a 5-rank window (straight); capped at 2
  scare      0/1   the newest card raised the threat level (turn/river only),
                   the classic card to bluff on if nobody showed strength
  improved   0/1   the hole cards make a better hand category than the board
                   alone (0 = "only the board plays")

bucket = ((eq_bucket * 3 + threat) * 2 + scare) * 2 + improved
with N_EQ equity buckets, so 12 * N_EQ buckets per street.

The "human prior" is an optional rule on top of the learned strategy: when a
human goes all-in on a threatening board and the bot's own cards add nothing,
assume the human usually has the strong hand and call less often.
"""
import bisect

from cards import evaluate

N_EQ = 10
HUMAN_PRIOR = 0.35  # factor applied to the call probability in that spot


def straight_possible(ranks):
    rs = set(ranks)
    if 12 in rs:
        rs.add(-1)  # ace plays low
    return any(len(rs & set(range(lo, lo + 5))) >= 3 for lo in range(-1, 9))


def threat(board):
    ranks = [c >> 2 for c in board]
    suits = [c & 3 for c in board]
    t = 0
    if len(set(ranks)) < len(ranks):
        t += 1
    if max(suits.count(s) for s in range(4)) >= 3:
        t += 1
    if straight_possible(ranks):
        t += 1
    return min(t, 2)


def features(hole, board):
    thr = threat(board)
    scare = 1 if len(board) > 3 and thr > threat(board[:-1]) else 0
    improved = 1 if (evaluate(hole + board) >> 20) > (evaluate(board) >> 20) else 0
    return thr, scare, improved


def post_bucket(eq, hole, board, thresholds):
    e = bisect.bisect_right(thresholds, eq)
    thr, scare, imp = features(hole, board)
    return ((e * 3 + thr) * 2 + scare) * 2 + imp


def decode(bucket):
    """-> (eq_bucket, threat, scare, improved)"""
    imp = bucket & 1
    scare = (bucket >> 1) & 1
    rest = bucket >> 2
    return rest // 3, rest % 3, scare, imp


def human_adjust(s, bucket, acts, probs, stack, factor=HUMAN_PRIOR):
    """Lower the call probability when facing an all-in on a threatening board
    with a hand that only the board makes. Returns new probs."""
    street, p = s[0], s[4]
    if street == 0 or "c" not in acts or "f" not in acts:
        return probs
    opp = s[3] if p == 0 else s[2]
    if opp != stack:
        return probs
    _, thr, _, imp = decode(bucket)
    if thr == 0 or imp == 1:
        return probs
    probs = list(probs)
    ci, fi = acts.index("c"), acts.index("f")
    moved = probs[ci] * (1 - factor)
    probs[ci] -= moved
    probs[fi] += moved
    return probs
