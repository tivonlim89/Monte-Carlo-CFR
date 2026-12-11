"""MCC competition bot, round 1 "Bazaar": Counterfactual Regret Minimization strategy.

GENERATED FILE: built by competition/cfr/build_bot.py from bot_template.py, the PR #7
decision tables (bazaar/params.json, bazaar/tables/*) and the MCCFR strategy trained by
competition/cfr/trainer.c. Edit the template, not this file.

How it plays
    pick()   Table A of bazaar/ENTSCHEIDUNGSTABELLEN.md: expected equity of each market card,
             including "deny the opponent his card" and the clash case (t0/t1/t2 tables).
    act()    The MCCFR average strategy of an abstracted game:
               card abstraction  = bucket of my equity vs a random opponent hand that fits
                                   what I see (one opponent card known, or clash),
               bet abstraction   = fold / check-call / raise small / raise big / all-in,
               infoset           = street, clash?, seat, pot class at street start,
                                   actions on this street, bucket.
             Opponent bets of any size are mapped to the nearest abstract size.
             If an infoset was never trained, the PR #7 decision tables (E/F) decide.
    Safety   every call is wrapped; any error gives check, else fold (or a legal pick 0).
             Equity is computed once per street and cached; simulations shrink as the time
             bank empties.

Only the standard library is required. phevaluator is used for speed if it is installed.
"""

from __future__ import annotations

import base64
import math
import random
import time
import zlib
from typing import Any

try:
    from phevaluator import evaluate_cards as _ph_eval  # lower = better
except Exception:  # pragma: no cover
    _ph_eval = None

RANKS = "23456789TJQKA"
SUITS = "cdhs"
STACK = 100
SB, BB = 1, 2
NA = 5
FR_PRE = (0.75, 1.5)
FR_POST = (0.5, 1.0)
MAXR = (3, 2, 2, 2)
POT_EDGES = (4, 8, 14, 24, 40, 70, 120)

# ----------------------------------------------------------------------------------------
# Hardcoded tables (PR #7): t0 = 2-card hand vs random hand, t1 = vs a hand with one known
# card (by rank), t2 = clash value of my private card.  Index: (hi*13+lo)*2+suited.
# ----------------------------------------------------------------------------------------
T0 = __T0__
T1 = __T1__
T2 = __T2__

# Decision-table parameters (bazaar/params.json, PR #7) - fallback policy and pick model.
PARAMS = __PARAMS__

# Equity bucket thresholds per [street][branch] (branch 0 = one opponent card known,
# 1 = clash / no market), from the trainer's "thr" run.
THR = __THR__

# MCCFR average strategy: zlib + base85 of records <Q5B> (infoset key, 5 probabilities x255).
STRAT_INFO = __STRAT_INFO__
STRAT_BLOB = (
__STRAT_BLOB__
)


def _load_strategy() -> dict[int, bytes]:
    import struct
    raw = zlib.decompress(base64.b85decode("".join(STRAT_BLOB)))
    out = {}
    for k, *p in struct.iter_unpack("<Q5B", raw):
        out[k] = bytes(p)
    return out


# ----------------------------------------------------------------------------------------
# Cards and evaluation
# ----------------------------------------------------------------------------------------
def parse_card(c: str) -> int:
    c = c.strip()
    r, s = c[:-1].upper(), c[-1].lower()
    if r == "10":
        r = "T"
    return RANKS.index(r) * 4 + SUITS.index(s)


def _straight_top(mask: int) -> int:
    m = (mask << 1) | ((mask >> 12) & 1)
    for h in range(13, 3, -1):
        if (m >> (h - 4)) & 0x1F == 0x1F:
            return h - 1
    return -1


_STRAIGHT = [_straight_top(m) for m in range(1 << 13)]
_MASK_RANKS = [[r for r in range(12, -1, -1) if m >> r & 1] for m in range(1 << 13)]


def _enc(cat: int, ranks: list[int]) -> int:
    v = cat
    for i in range(5):
        v = (v << 4) | (ranks[i] if i < len(ranks) else 0)
    return v


def _own_eval(cards: list[int]) -> int:
    counts = [0] * 13
    sm = [0, 0, 0, 0]
    sn = [0, 0, 0, 0]
    for c in cards:
        counts[c >> 2] += 1
        sm[c & 3] |= 1 << (c >> 2)
        sn[c & 3] += 1
    for s in range(4):
        if sn[s] >= 5:
            top = _STRAIGHT[sm[s]]
            return _enc(8, [top]) if top >= 0 else _enc(5, _MASK_RANKS[sm[s]][:5])
    quads, trips, pairs = [], [], []
    for r in range(12, -1, -1):
        n = counts[r]
        if n == 4:
            quads.append(r)
        elif n == 3:
            trips.append(r)
        elif n == 2:
            pairs.append(r)
    allm = sm[0] | sm[1] | sm[2] | sm[3]
    if quads:
        return _enc(7, [quads[0]] + [r for r in _MASK_RANKS[allm] if r != quads[0]][:1])
    if trips and (len(trips) > 1 or pairs):
        return _enc(6, [trips[0], max(trips[1] if len(trips) > 1 else -1, pairs[0] if pairs else -1)])
    top = _STRAIGHT[allm]
    if top >= 0:
        return _enc(4, [top])
    if trips:
        return _enc(3, [trips[0]] + [r for r in _MASK_RANKS[allm] if r != trips[0]][:2])
    if len(pairs) >= 2:
        return _enc(2, pairs[:2] + [r for r in _MASK_RANKS[allm] if r not in pairs[:2]][:1])
    if pairs:
        return _enc(1, [pairs[0]] + [r for r in _MASK_RANKS[allm] if r != pairs[0]][:3])
    return _enc(0, _MASK_RANKS[allm][:5])


if _ph_eval is not None:
    def evaluate7(cards: list[int]) -> int:
        return -_ph_eval(*cards)
else:
    evaluate7 = _own_eval


def hcls(c1: int, c2: int) -> int:
    r1, r2 = c1 >> 2, c2 >> 2
    s = 1 if (c1 & 3) == (c2 & 3) and r1 != r2 else 0
    hi, lo = (r1, r2) if r1 >= r2 else (r2, r1)
    return (hi * 13 + lo) * 2 + s


def equity(my: list[int], board: list[int], known: int | None, dead: list[int], sims: int,
           rng: random.Random) -> float:
    """Same definition as trainer.c: vs a random opponent hand that contains `known`."""
    used = set(my) | set(board) | set(dead)
    if known is not None:
        used.add(known)
    rest = [c for c in range(52) if c not in used]
    if known is not None and len(board) == 5:
        va = evaluate7(my + board)
        sc = 0.0
        for x in rest:
            vb = evaluate7([known, x] + board)
            sc += 1.0 if va > vb else (0.5 if va == vb else 0.0)
        return sc / len(rest)
    nopp = 1 if known is not None else 2
    need = nopp + 5 - len(board)
    sc = 0.0
    sims = max(1, sims)
    sample = rng.sample
    for _ in range(sims):
        d = sample(rest, need)
        full = board + d[nopp:]
        opp = [known, d[0]] if known is not None else d[:2]
        va, vb = evaluate7(my + full), evaluate7(opp + full)
        sc += 1.0 if va > vb else (0.5 if va == vb else 0.0)
    return sc / sims


def bucket_of(e: float, street: int, branch: int) -> int:
    t = THR[street][branch]
    b = 0
    while b < len(t) and e >= t[b]:
        b += 1
    return b


# ----------------------------------------------------------------------------------------
# Betting abstraction (identical to trainer.c)
# ----------------------------------------------------------------------------------------
class Abs:
    __slots__ = ("contrib", "sbet", "street", "p", "nr", "last_raise", "seq", "potcls")

    def __init__(self) -> None:
        self.contrib = [SB, BB]
        self.sbet = [SB, BB]
        self.street = 0
        self.p = 0
        self.nr = 0
        self.last_raise = BB
        self.seq: list[int] = []
        self.potcls = 0

    def new_street(self, street: int) -> None:
        self.street = street
        self.sbet = [0, 0]
        self.nr = 0
        self.last_raise = BB
        self.seq = []
        self.p = 1
        self.potcls = potclass(self.contrib[0] + self.contrib[1])

    def valid(self) -> tuple[list[int], list[int]]:
        p, o = self.p, 1 - self.p
        stk, ostk = STACK - self.contrib[p], STACK - self.contrib[o]
        tc = min(self.sbet[o] - self.sbet[p], stk)
        mask = [1 if tc > 0 else 0, 1, 0, 0, 0]
        amt = [0, 0, 0, 0, 0]
        if stk > tc and ostk > 0:
            maxr = self.sbet[p] + stk
            minr = min(self.sbet[o] + max(self.last_raise, BB), maxr)
            mask[4], amt[4] = 1, maxr
            if self.nr < MAXR[self.street]:
                pot = self.contrib[0] + self.contrib[1]
                fr = FR_PRE if self.street == 0 else FR_POST
                for k in range(2):
                    to = self.sbet[p] + tc + int(fr[k] * (pot + tc) + 0.5)
                    to = max(to, minr)
                    if to < maxr and (k == 0 or not mask[2] or to != amt[2]):
                        mask[2 + k], amt[2 + k] = 1, to
                if mask[2] and mask[3] and amt[3] == amt[2]:
                    mask[3] = 0
        return mask, amt

    def apply(self, slot: int, to: int | None = None) -> None:
        """slot 0 fold, 1 call/check, 2..4 raise to `to` (real chips)."""
        p, o = self.p, 1 - self.p
        stk = STACK - self.contrib[p]
        tc = min(self.sbet[o] - self.sbet[p], stk)
        if slot == 1:
            self.contrib[p] += tc
            self.sbet[p] += tc
        elif slot >= 2 and to is not None:
            to = min(to, self.sbet[p] + stk)
            inc = to - self.sbet[o]
            if inc >= self.last_raise:
                self.last_raise = inc
            self.contrib[p] += to - self.sbet[p]
            self.sbet[p] = to
            self.nr += 1
        self.seq.append(slot)
        self.p = o

    def key(self, branch: int, bucket: int) -> int:
        seq = 0
        for i, a in enumerate(self.seq):
            seq |= a << (3 * i)
        return (self.street | (branch << 2) | (self.p << 3) | (self.potcls << 4)
                | (len(self.seq) << 7) | (bucket << 12) | (seq << 18))


def potclass(pot: int) -> int:
    k = 0
    while k < 7 and pot > POT_EDGES[k]:
        k += 1
    return k


def map_raise(mask: list[int], amt: list[int], to: int) -> int:
    """Nearest abstract raise slot for a real raise to `to` chips."""
    if mask[4] and to >= amt[4]:
        return 4
    best, bd = 4, float("inf")
    for s in (2, 3, 4):
        if mask[s] and amt[s] > 0:
            d = abs(math.log(max(to, 1) / amt[s]))
            if d < bd:
                best, bd = s, d
    return best


STREETS = {"preflop": 0, "flop": 1, "turn": 2, "river": 3}


# ----------------------------------------------------------------------------------------
# The bot
# ----------------------------------------------------------------------------------------
class Bot:
    def __init__(self) -> None:
        self.rng = random.Random()
        try:
            self.strat = _load_strategy()
        except Exception:
            self.strat = {}
        self.cache_key = None
        self.cache_eq: dict[int, float] = {}
        self.hands = 0
        self.stats = {"opp_bets": 0, "opp_actions": 0}

    # ------------------------------------------------------------------ pick
    def pick(self, state: dict[str, Any]) -> int:
        try:
            return self._pick(state)
        except Exception:
            return 0

    def _pick(self, state: dict[str, Any]) -> int:
        P = PARAMS.get("pick", {})
        beta = float(P.get("opp_beta", 40.0))
        eps = float(P.get("random_eps", 0.05))
        offs = float(P.get("clash_value_offset", 0.0))
        h = parse_card(state["hole"][0])
        mk = [parse_card(c) for c in state["market"]]
        if len(mk) != 3:
            return 0
        seen = {h, *mk}
        unknown = [x for x in range(52) if x not in seen]
        # P(b): opponent picks greedily-softly by t0 of (his card, market card)
        pb = [0.0, 0.0, 0.0]
        for x in unknown:
            v = [beta * T0[hcls(x, m)] for m in mk]
            mx = max(v)
            e = [math.exp(t - mx) for t in v]
            s = sum(e)
            for b in range(3):
                pb[b] += e[b] / s
        n = len(unknown)
        pb = [x / n for x in pb]
        ev = []
        for i in range(3):
            hc = hcls(h, mk[i])
            tot = 0.0
            for b in range(3):
                if b == i:
                    u = T2[h >> 2] + offs
                else:
                    u = T1[hc * 13 + (mk[b] >> 2)]
                tot += pb[b] * u
            ev.append(tot)
        order = sorted(range(3), key=lambda i: -ev[i])
        if self.rng.random() < eps and ev[order[0]] - ev[order[1]] < 0.03:
            return order[1]
        return order[0]

    # ------------------------------------------------------------------ act
    def act(self, state: dict[str, Any]) -> dict[str, Any]:
        try:
            return self._safe(state, self._act(state))
        except Exception:
            return self._fallback(state)

    def on_hand_end(self, result: dict[str, Any]) -> None:
        self.hands += 1

    def _sims(self, state: dict[str, Any]) -> int:
        clock = float(state.get("clock_ms", 1000.0))
        if clock > 400:
            return 200
        if clock > 250:
            return 120
        if clock > 120:
            return 50
        if clock > 60:
            return 15
        return 0

    def _act(self, state: dict[str, Any]) -> dict[str, Any]:
        street = STREETS.get(state.get("street", "preflop"), 0)
        hole = [parse_card(c) for c in state["hole"]]
        board = [parse_card(c) for c in state.get("board", [])]
        market = [parse_card(c) for c in (state.get("market") or [])]
        clash = state.get("clash", True)
        known, dead, branch = None, [], 1
        if market and not clash and state.get("opp_pick") is not None:
            op, mp = state.get("opp_pick"), state.get("my_pick")
            known = market[op]
            dead = [market[i] for i in range(len(market)) if i != op and i != mp]
            branch = 0
        elif market:
            dead = [c for c in market if c not in hole]
        my_seat = 0 if state.get("button") else 1

        # equity, once per street
        hk = (state.get("hand"), tuple(state["hole"]))
        if hk != self.cache_key:
            self.cache_key, self.cache_eq = hk, {}
        if street not in self.cache_eq:
            if street == 0 or len(hole) != 2:
                if len(hole) == 2:
                    hc = hcls(hole[0], hole[1])
                    e = T1[hc * 13 + (known >> 2)] if known is not None else T0[hc]
                else:
                    e = 0.5
            else:
                sims = self._sims(state)
                if sims <= 0:
                    e = self.cache_eq.get(street - 1, 0.5)
                else:
                    e = equity(hole, board, known, dead, sims, self.rng)
            self.cache_eq[street] = e
        e = self.cache_eq[street]

        # replay the hand into the abstract game
        g = Abs()
        cur = 0
        for h in state.get("history", []):
            st = STREETS.get(h[0], 0)
            while cur < st:
                cur += 1
                g.new_street(cur)
            who = my_seat if h[1] == "me" else 1 - my_seat
            if g.p != who:
                g.p = who
            act = h[2]
            if act == "fold":
                g.apply(0)
            elif act in ("call", "check"):
                g.apply(1)
            elif act == "raise":
                mask, amt = g.valid()
                g.apply(map_raise(mask, amt, int(h[3])), int(h[3]))
        while cur < street:
            cur += 1
            g.new_street(cur)
        g.p = my_seat
        # use the real numbers from the engine for the current node
        g.contrib = [0, 0]
        my_c = STACK - int(state["my_stack"])
        op_c = STACK - int(state["opp_stack"])
        g.contrib[my_seat], g.contrib[1 - my_seat] = my_c, op_c
        g.sbet[my_seat] = int(state.get("my_street_bet", 0))
        g.sbet[1 - my_seat] = int(state.get("opp_street_bet", 0))

        mask, amt = g.valid()
        legal = state["legal"]
        if "raise" not in legal:
            mask[2] = mask[3] = mask[4] = 0
        bucket = bucket_of(e, street, branch)
        probs = None
        for d in (0, 1, -1, 2, -2):
            b = bucket + d
            if 0 <= b < len(THR[street][branch]) + 1:
                rec = self.strat.get(g.key(branch, b))
                if rec is not None:
                    probs = [rec[i] / 255.0 if mask[i] else 0.0 for i in range(NA)]
                    if sum(probs) > 0:
                        break
                    probs = None
        if probs is None:
            return self._table_policy(state, e, street, branch)
        # purification: drop tiny probabilities
        tot = sum(probs)
        probs = [p / tot for p in probs]
        probs = [p if p >= 0.06 else 0.0 for p in probs]
        tot = sum(probs)
        if tot <= 0:
            return self._table_policy(state, e, street, branch)
        x = self.rng.random() * tot
        slot = NA - 1
        for i in range(NA):
            x -= probs[i]
            if x < 0 and probs[i] > 0:
                slot = i
                break
        return self._slot_move(state, slot, amt)

    def _slot_move(self, state: dict[str, Any], slot: int, amt: list[int]) -> dict[str, Any]:
        legal = state["legal"]
        if slot == 0:
            return {"action": "fold"} if "fold" in legal else {"action": "check"}
        if slot == 1:
            return {"action": "call"} if "call" in legal else {"action": "check"}
        if "raise" not in legal:
            return {"action": "call"} if "call" in legal else {"action": "check"}
        lo, hi = state["min_raise"], state["max_raise"]
        to = hi if slot == 4 else amt[slot]
        # jam instead of leaving a tiny stack behind
        if to >= 0.7 * hi:
            to = hi
        return {"action": "raise", "amount": int(min(max(to, lo), hi))}

    # ---------------------------------------------------------- table fallback (PR #7)
    def _table_policy(self, state: dict[str, Any], e: float, street: int, branch: int) -> dict[str, Any]:
        P = PARAMS
        to_call = state.get("to_call", 0)
        pot = state.get("pot", 3)
        legal = state["legal"]
        if street == 0:
            edges = P["buckets_preflop"]
            e_eff = e
        else:
            edges = P["buckets_postflop"]
            e_eff = e * (P["equity"]["ip_realization"] if state.get("button") else P["equity"]["oop_realization"])
        b = 0
        while b < 5 and e_eff >= edges[b]:
            b += 1
        key = "B%d" % b
        hist = [h for h in state.get("history", []) if h[0] == state.get("street")]
        opp_raises = sum(1 for h in hist if h[1] == "opp" and h[2] == "raise")
        if street == 0:
            if to_call <= 0:
                row = P["preflop_bb_vs_limp"][key]
            elif opp_raises == 0:
                row = P["preflop_button_first_in"][key]
            elif opp_raises == 1 and not any(h[1] == "me" and h[2] == "raise" for h in hist):
                row = P["preflop_vs_raise"][key]
            else:
                row = P["preflop_vs_reraise"][key]
        else:
            if to_call <= 0:
                row = P["postflop_unbet"][key]
            elif any(h[1] == "me" and h[2] == "raise" for h in hist):
                row = P["postflop_vs_raise"][key]
            elif to_call <= 0.5 * max(1, pot - to_call):
                row = P["postflop_vs_small_bet"][key]
            else:
                row = P["postflop_vs_big_bet"][key]
        x = self.rng.random()
        choice = "fold"
        for k, v in row.items():
            x -= v
            if x < 0:
                choice = k
                break
        price = to_call / (pot + to_call) if to_call > 0 else 0.0
        S = P["sizing"]
        if choice == "call_if_price":
            choice = "call" if e_eff > price + P.get("call_price_margin", 0.03) else "fold"
        if choice in ("fold", "check"):
            return {"action": "check"} if "check" in legal else {"action": "fold"}
        if choice == "call":
            return {"action": "call"} if "call" in legal else {"action": "check"}
        if "raise" not in legal:
            return {"action": "call"} if "call" in legal else {"action": "check"}
        lo, hi = state["min_raise"], state["max_raise"]
        if choice == "jam":
            to = hi
        elif street == 0:
            if to_call == 1:
                to = S["open_bb"] * BB
            elif to_call <= 0:
                to = S["iso_vs_limp_bb"] * BB
            else:
                to = state["opp_street_bet"] * S["threebet_mult"]
        elif choice.startswith("bet_"):
            frac = S["post_" + choice[4:]]
            to = state.get("my_street_bet", 0) + frac * pot
        else:
            to = state["opp_street_bet"] * S["raise_mult"]
        if to - state.get("my_street_bet", 0) > S["jam_if_raise_over_stack_frac"] * state["my_stack"]:
            to = hi
        return {"action": "raise", "amount": int(min(max(to, lo), hi))}

    # ---------------------------------------------------------- safety
    @staticmethod
    def _safe(state: dict[str, Any], move: dict[str, Any]) -> dict[str, Any]:
        legal = state["legal"]
        a = move.get("action")
        if a == "raise" and "raise" in legal:
            amt = int(move.get("amount", state["min_raise"]))
            return {"action": "raise", "amount": int(min(max(amt, state["min_raise"]), state["max_raise"]))}
        if a in legal and a != "raise":
            return {"action": a}
        if a == "fold" and "check" in legal:
            return {"action": "check"}
        if a == "check" and "call" in legal:
            return {"action": "fold"}
        return Bot._fallback(state)

    @staticmethod
    def _fallback(state: dict[str, Any]) -> dict[str, Any]:
        legal = state.get("legal", [])
        if "check" in legal:
            return {"action": "check"}
        return {"action": "fold"}
