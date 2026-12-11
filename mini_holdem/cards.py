"""Cards, a pure-Python 7-card hand evaluator, equity estimation and hand classes.

Cards are ints 0..51: rank = c >> 2 (0 = deuce .. 12 = ace), suit = c & 3.
"""
import random

RANKS = "23456789TJQKA"
SUITS = "cdhs"
SUIT_SYMBOLS = {"c": "♣", "d": "♦", "h": "♥", "s": "♠"}
DECK = list(range(52))


def card_str(c, pretty=True):
    r, s = RANKS[c >> 2], SUITS[c & 3]
    return r + (SUIT_SYMBOLS[s] if pretty else s)


def cards_str(cs, pretty=True):
    return " ".join(card_str(c, pretty) for c in cs)


# Top card of a straight contained in a 13-bit rank mask, or -1.
def _straight_top(mask):
    m = (mask << 1) | ((mask >> 12) & 1)  # bit 0 = ace played low
    for h in range(13, 3, -1):
        if (m >> (h - 4)) & 0x1F == 0x1F:
            return h - 1
    return -1


STRAIGHT_TOP = [_straight_top(m) for m in range(1 << 13)]
# The ranks in a mask, highest first.
MASK_RANKS = [[r for r in range(12, -1, -1) if m >> r & 1] for m in range(1 << 13)]


def _enc(cat, ranks):
    v = cat
    for i in range(5):
        v = (v << 4) | (ranks[i] if i < len(ranks) else 0)
    return v


def evaluate(cards):
    """Return an int; a higher value is a better poker hand."""
    counts = [0] * 13
    suit_masks = [0, 0, 0, 0]
    suit_counts = [0, 0, 0, 0]
    for c in cards:
        r = c >> 2
        s = c & 3
        counts[r] += 1
        suit_masks[s] |= 1 << r
        suit_counts[s] += 1
    for s in range(4):
        if suit_counts[s] >= 5:  # with 7 cards a flush excludes quads / full house
            top = STRAIGHT_TOP[suit_masks[s]]
            if top >= 0:
                return _enc(8, [top])
            return _enc(5, MASK_RANKS[suit_masks[s]][:5])
    quads, trips, pairs = [], [], []
    for r in range(12, -1, -1):
        n = counts[r]
        if n == 4:
            quads.append(r)
        elif n == 3:
            trips.append(r)
        elif n == 2:
            pairs.append(r)
    all_mask = suit_masks[0] | suit_masks[1] | suit_masks[2] | suit_masks[3]
    if quads:
        q = quads[0]
        kick = [r for r in MASK_RANKS[all_mask] if r != q][:1]
        return _enc(7, [q] + kick)
    if trips and (len(trips) > 1 or pairs):
        t = trips[0]
        p = max(trips[1] if len(trips) > 1 else -1, pairs[0] if pairs else -1)
        return _enc(6, [t, p])
    top = STRAIGHT_TOP[all_mask]
    if top >= 0:
        return _enc(4, [top])
    if trips:
        t = trips[0]
        return _enc(3, [t] + [r for r in MASK_RANKS[all_mask] if r != t][:2])
    if len(pairs) >= 2:
        a, b = pairs[0], pairs[1]
        return _enc(2, [a, b] + [r for r in MASK_RANKS[all_mask] if r != a and r != b][:1])
    if pairs:
        a = pairs[0]
        return _enc(1, [a] + [r for r in MASK_RANKS[all_mask] if r != a][:3])
    return _enc(0, MASK_RANKS[all_mask][:5])


HAND_NAMES = ["High card", "Pair", "Two pair", "Three of a kind", "Straight",
              "Flush", "Full house", "Four of a kind", "Straight flush"]


def hand_name(cards):
    return HAND_NAMES[evaluate(cards) >> 20]


def equity(hole, board, samples, rng=random):
    """Monte Carlo equity of `hole` vs one random hand, rolling out the rest of the board."""
    dead = set(hole) | set(board)
    rest = [c for c in DECK if c not in dead]
    need = 2 + 5 - len(board)
    score = 0.0
    for _ in range(samples):
        draw = rng.sample(rest, need)
        full_board = board + draw[2:]
        mine = evaluate(hole + full_board)
        theirs = evaluate(draw[:2] + full_board)
        if mine > theirs:
            score += 1.0
        elif mine == theirs:
            score += 0.5
    return score / samples


def preflop_class(hole):
    """Lossless suit-isomorphic class 0..168 (13x13 grid: suited above the diagonal)."""
    a, b = hole[0] >> 2, hole[1] >> 2
    hi, lo = max(a, b), min(a, b)
    if hi == lo:
        return hi * 13 + hi
    suited = (hole[0] & 3) == (hole[1] & 3)
    return hi * 13 + lo if suited else lo * 13 + hi


def preflop_class_name(cls):
    r, c = divmod(cls, 13)
    if r == c:
        return RANKS[r] * 2
    if r > c:
        return RANKS[r] + RANKS[c] + "s"
    return RANKS[c] + RANKS[r] + "o"
