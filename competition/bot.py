"""MCC competition bot: base version built on our Monte Carlo CFR experiments.

Interface (unchanged from the starter bot): the engine calls `Bot().act(state)` and gets
back one of {"action": "fold"|"check"|"call"} or {"action": "raise", "amount": X}
("raise to X chips in total on this street"). Only actions from state["legal"] are returned.

Dependencies: Python standard library + the `mcc` helper package. Nothing else.
The strategy is explained in STRATEGY.md next to this file.

Layout of this file
    CONFIG             every number worth tuning, in one place
    cards/evaluator    parse "As" style cards, 7-card hand evaluator (for board features)
    board features     threat / scare card / "do my cards improve the board"  (from MCCFR v2)
    HandMemory         what happened earlier in this hand (who bet on which street)
    OpponentModel      how often the opponent folds to our bets and how often it bets
    Bot.act            preflop and postflop decisions, sizing, legal-action safety net
"""

from __future__ import annotations

import random
import time
from typing import Any

import mcc

# --------------------------------------------------------------------------------------
# CONFIG: tune these, nothing else needs to change for a first round of experiments
# --------------------------------------------------------------------------------------
CONFIG = {
    "big_blind": 2,              # warm-up: blinds 1 and 2, 100 chips each

    # Time (platform: 100 ms per decision; bank per half = 500 ms + 15 ms per deal)
    "bank_start": 0.500,         # seconds
    "bank_per_deal": 0.015,
    "bank_reserve": 0.150,       # never plan to spend this part of the bank
    "max_decision": 0.025,       # our own cap per decision, far below the 100 ms limit
    "deals_per_half": 20,        # laps: 20 deals per half (settlement: 50) - used to pace the bank
    "decisions_per_deal": 3,     # our decisions per deal, roughly
    "min_sims": 40,              # below this many affordable sims, use the no-simulation estimate
    "max_sims": 400,

    # Preflop (strength = mcc.preflop_strength, equity vs a random hand, ~0.30..0.85)
    "pre_open_raise": 0.57,      # first in: raise with at least this
    "pre_open_mix": 0.50,        # ...and raise some of the hands between mix and raise
    "pre_open_mix_freq": 0.35,
    "pre_open_play": 0.40,       # first in from the small blind: limp/call with at least this
    "pre_iso_raise": 0.60,       # big blind after a limp: raise with at least this
    "pre_iso_bluff_freq": 0.12,  # ...and raise this share of hands in [0.45, 0.55)
    "pre_3bet": 0.67,            # facing a raise: re-raise with at least this
    "pre_3bet_bluff_freq": 0.08, # ...and bluff re-raise this share of hands in [0.55, 0.60)
    "pre_call_margin": 0.03,     # facing a raise: call if strength > price + margin
    "pre_open_size_bb": 3.0,     # open raise to 3 big blinds
    "pre_iso_size_bb": 4.0,      # raise to 4 big blinds over a limp
    "pre_3bet_mult": 3.0,        # re-raise to 3x the opponent's total

    # Postflop strength classes (on the board-adjusted equity)
    "post_strong": 0.80,
    "post_good": 0.65,
    "post_medium": 0.45,

    # Board awareness (MCCFR v2 lesson: "only the board plays" is much weaker than it looks)
    "board_only_penalty": 0.10,  # per threat level, when my cards add nothing to the board
    "facing_bet_range_discount": 0.12,  # x (bet / pot): a bet means a stronger range than random
    "human_allin_penalty": 0.10, # extra, facing a big bet/all-in on a threatening board, board-only

    # Bluffing (MCCFR self-play bets ~35% of weak hands when checked to)
    "bluff_base": 0.15,          # turn/river weak-hand bluff frequency when checked to
    "cbet_bluff": 0.40,          # flop bluff frequency as the preflop raiser
    "scare_bluff_bonus": 0.25,   # scare card + previous street checked through
    "semi_bluff_raise": 0.08,    # flop raise frequency with a medium/drawy hand facing a bet

    # Calling
    "call_margin": 0.03,

    # Opponent model (adapts after this many observations)
    "opp_min_samples": 15,
}

RANKS = "23456789TJQKA"
SUITS = "cdhs"


# --------------------------------------------------------------------------------------
# Cards and a small 7-card evaluator (only used for board features; equity comes from mcc)
# --------------------------------------------------------------------------------------
def str_card(c: int) -> str:
    return RANKS[c >> 2] + SUITS[c & 3]


def parse_card(c: str) -> int:
    c = c.strip()
    r, s = c[:-1].upper(), c[-1].lower()
    if r == "10":
        r = "T"
    return RANKS.index(r) * 4 + SUITS.index(s)


def _straight_top(mask: int) -> int:
    m = (mask << 1) | ((mask >> 12) & 1)  # ace also plays low
    for h in range(13, 3, -1):
        if (m >> (h - 4)) & 0x1F == 0x1F:
            return h - 1
    return -1


_STRAIGHT = [_straight_top(m) for m in range(1 << 13)]


def hand_category(cards: list[int]) -> int:
    """0 high card, 1 pair, 2 two pair, 3 trips, 4 straight, 5 flush, 6 full house,
    7 quads, 8 straight flush. Works for 3..7 cards."""
    counts = [0] * 13
    suit_mask = [0, 0, 0, 0]
    suit_n = [0, 0, 0, 0]
    for c in cards:
        counts[c >> 2] += 1
        suit_mask[c & 3] |= 1 << (c >> 2)
        suit_n[c & 3] += 1
    for s in range(4):
        if suit_n[s] >= 5:
            return 8 if _STRAIGHT[suit_mask[s]] >= 0 else 5
    n4 = counts.count(4)
    n3 = counts.count(3)
    n2 = counts.count(2)
    if n4:
        return 7
    if n3 and (n3 > 1 or n2):
        return 6
    if _STRAIGHT[suit_mask[0] | suit_mask[1] | suit_mask[2] | suit_mask[3]] >= 0:
        return 4
    if n3:
        return 3
    if n2 >= 2:
        return 2
    return 1 if n2 else 0


_MASK_RANKS = [[r for r in range(12, -1, -1) if m >> r & 1] for m in range(1 << 13)]


def _enc(cat: int, ranks: list[int]) -> int:
    v = cat
    for i in range(5):
        v = (v << 4) | (ranks[i] if i < len(ranks) else 0)
    return v


def evaluate7(cards: list[int]) -> int:
    """Full ranking of the best 5 of up to 7 cards; higher is better."""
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


def sim_equity(hole: list[int], board: list[int], opp_known: int | None, dead: list[int],
               sims: int, rng: random.Random) -> float:
    """Win chance by simulation. If one opponent card is known (Bazaar), it is fixed and
    only the opponent's other card and the rest of the board are random."""
    used = set(hole) | set(board) | set(dead)
    if opp_known is not None:
        used.add(opp_known)
    rest = [c for c in range(52) if c not in used]
    need_opp = 1 if opp_known is not None else 2
    need = need_opp + 5 - len(board)
    score = 0.0
    for _ in range(sims):
        d = rng.sample(rest, need)
        full = board + d[need_opp:]
        opp = ([opp_known] + d[:1]) if opp_known is not None else d[:2]
        a, b = evaluate7(hole + full), evaluate7(opp + full)
        score += 1.0 if a > b else (0.5 if a == b else 0.0)
    return score / sims


def market_info(state: dict[str, Any]) -> tuple[int | None, list[int]]:
    """Bazaar round: (the opponent's known card or None, market cards out of play).
    Uses state.get so it works in every round."""
    market = state.get("market") or []
    if not market:
        return None, []
    hole = state.get("hole", [])
    dead = [parse_card(c) for c in market if c not in hole]
    opp_pick = state.get("opp_pick")
    if state.get("clash") or opp_pick is None or not (0 <= opp_pick < len(market)):
        return None, dead
    known = parse_card(market[opp_pick])
    return known, [c for c in dead if c != known]


# --------------------------------------------------------------------------------------
# Board features (same definitions as mini_holdem/abstraction.py, MCCFR v2)
# --------------------------------------------------------------------------------------
def _straight_possible(ranks: list[int]) -> bool:
    rs = set(ranks)
    if 12 in rs:
        rs.add(-1)
    return any(len(rs & set(range(lo, lo + 5))) >= 3 for lo in range(-1, 9))


def threat(board: list[int]) -> int:
    """0..2: how many kinds of strong hands the board allows (pair -> full house,
    3 suited -> flush, 3 ranks in a 5-window -> straight)."""
    if len(board) < 3:
        return 0
    ranks = [c >> 2 for c in board]
    suits = [c & 3 for c in board]
    t = 0
    if len(set(ranks)) < len(ranks):
        t += 1
    if max(suits.count(s) for s in range(4)) >= 3:
        t += 1
    if _straight_possible(ranks):
        t += 1
    return min(t, 2)


def board_features(hole: list[int], board: list[int]) -> tuple[int, bool, bool]:
    """(threat, scare card just came, my hole cards improve on the board)."""
    thr = threat(board)
    scare = len(board) > 3 and thr > threat(board[:-1])
    improved = hand_category(hole + board) > hand_category(board)
    return thr, scare, improved


def quick_strength(hole: list[int], board: list[int]) -> float:
    """No-simulation estimate of the win chance, used when the time bank is low.
    Made-hand category, counting only what the hole cards add to the board."""
    mine, base = hand_category(hole + board), hand_category(board)
    table = [0.30, 0.55, 0.72, 0.82, 0.88, 0.90, 0.95, 0.98, 0.99]
    if mine == base:  # hole cards add nothing: judge by high cards only
        return 0.25 + 0.02 * max(c >> 2 for c in hole)
    eq = table[mine]
    if mine == 1:  # pair: better if it is the top pair
        pair_rank = max(r for r in range(13) if sum(1 for c in hole + board if c >> 2 == r) == 2)
        top_board = max(c >> 2 for c in board)
        eq += 0.10 if pair_rank >= top_board else -0.05
    return eq


# --------------------------------------------------------------------------------------
# Memory of the current hand and a light opponent model
# --------------------------------------------------------------------------------------
class HandMemory:
    def __init__(self, key: Any):
        self.key = key
        self.board_len = 0
        self.opp_bet = {}      # street -> opponent put chips in beyond a blind on that street
        self.we_raised = {}    # street -> we raised/bet on that street
        self.preflop_aggressor = False
        self.last_bet_street = None  # street where our latest bet/raise happened


class OpponentModel:
    def __init__(self):
        self.bets_faced = 0      # times the opponent had to answer our postflop bet (flop/turn)
        self.folds = 0           # ...and folded (hand ended right after our bet)
        self.chances = 0         # our postflop decisions where the opponent acted before us
        self.aggressions = 0     # ...and had bet or raised

    def fold_rate(self) -> float | None:
        if self.bets_faced < CONFIG["opp_min_samples"]:
            return None
        return self.folds / self.bets_faced

    def aggression(self) -> float | None:
        if self.chances < CONFIG["opp_min_samples"]:
            return None
        return self.aggressions / self.chances


STREETS = {0: 0, 3: 1, 4: 2, 5: 3}


# --------------------------------------------------------------------------------------
# The bot
# --------------------------------------------------------------------------------------
class Bot:
    def __init__(self) -> None:
        self.rng = random.Random()
        self.mem: HandMemory | None = None
        self.opp = OpponentModel()
        self.deals = 0          # hands seen in this half (each one adds to the time bank)
        self.spent = 0.0        # seconds charged to the bank so far
        self.sim_cost = self._calibrate()  # seconds per mcc.equity simulation on this machine
        self.own_cost = self._calibrate_own()  # seconds per sim_equity simulation
        self.rank_value = self._rank_values()  # how much a card is worth as a second hole card

    def _calibrate_own(self) -> float:
        t = time.perf_counter()
        sim_equity([48, 44], [0, 21, 34], 27, [5, 9], 300, self.rng)
        return max(1e-6, (time.perf_counter() - t) / 300)

    @staticmethod
    def _rank_values() -> list[float]:
        """Average preflop strength of a card of each rank paired with any other card."""
        out = []
        for r in range(13):
            card = RANKS[r] + "s"
            vals = [mcc.preflop_strength([card, RANKS[q] + t]) for q in range(13) for t in "cdh"
                    if not (q == r and t == "s")]
            out.append(sum(vals) / len(vals))
        return out

    @staticmethod
    def _calibrate() -> float:
        """Start-up is not charged to the bank: measure how fast mcc.equity runs here."""
        try:
            mcc.preflop_strength(["As", "Kd"])
            mcc.equity(["As", "Kd"], ["2c", "7h", "9s"], sims=20)  # warm-up
            t = time.perf_counter()
            mcc.equity(["Qh", "Jh"], ["2c", "7h", "9s", "Td"], sims=200)
            return max(1e-6, (time.perf_counter() - t) / 200)
        except Exception:
            return 1e-4

    def bank_left(self, state: dict[str, Any] | None = None) -> float:
        if state is not None and isinstance(state.get("clock_ms"), (int, float)):
            return state["clock_ms"] / 1000.0  # the platform's own number
        c = CONFIG
        return c["bank_start"] + c["bank_per_deal"] * self.deals - self.spent

    def _budget(self, state: dict[str, Any]) -> float:
        """Seconds we may spend on this decision: the bank spread over the rest of the half."""
        c = CONFIG
        total = c["deals_per_half"] if self.deals <= c["deals_per_half"] else 50  # settlement: 50
        deals_left = max(1, total - self.deals + 1)
        future = self.bank_left(state) - c["bank_reserve"] + c["bank_per_deal"] * (deals_left - 1)
        return min(c["max_decision"], future / (deals_left * c["decisions_per_deal"]))

    # ---- Bazaar: choose the second hole card --------------------------------------
    def pick(self, state: dict[str, Any]) -> int:
        t = time.perf_counter()
        try:
            choice = self._pick(state)
            if not isinstance(choice, int) or isinstance(choice, bool) or not 0 <= choice <= 2:
                choice = 0
        except Exception:
            choice = 0
        self.spent += time.perf_counter() - t
        return choice

    def _pick(self, state: dict[str, Any]) -> int:
        self._start_hand(state)
        mine = parse_card(state["hole"][0])
        market = [parse_card(x) for x in state["market"]]
        # How likely the opponent takes each card: it mostly wants the highest card.
        weights = [2.718 ** (self.rank_value[m >> 2] / 0.03) for m in market]
        tot = sum(weights)
        p_opp = [w / tot for w in weights]
        sims = int(self._budget(state) / (self.own_cost * 1.3) / 4)
        clash_value = self.rank_value[mine >> 2]  # we get a random card instead
        best, best_ev = 0, -1.0
        for i in range(3):
            if sims >= 20:
                ev, wsum = 0.0, 0.0
                for j in range(3):
                    if j == i:
                        continue
                    dead = [market[k] for k in range(3) if k not in (i, j)]
                    eq = sim_equity([mine, market[i]], [], market[j], dead, sims // 2, self.rng)
                    ev += p_opp[j] * eq
                    wsum += p_opp[j]
                no_clash = ev / wsum
            else:  # no time: preflop table vs a random hand
                no_clash = mcc.preflop_strength([state["hole"][0], state["market"][i]])
            ev = (1 - p_opp[i]) * no_clash + p_opp[i] * clash_value
            if ev > best_ev:
                best, best_ev = i, ev
        return best

    def on_hand_end(self, result: dict[str, Any]) -> None:
        """Learn the opponent's fold rate from how hands end after our flop/turn bets."""
        try:
            mem = self.mem
            if mem is not None and mem.last_bet_street in (1, 2):
                self.opp.bets_faced += 1
                if not result.get("showdown") and (result.get("delta") or 0) > 0:
                    self.opp.folds += 1
                mem.last_bet_street = None
        except Exception:
            pass

    # ---- engine entry point ---------------------------------------------------------
    def act(self, state: dict[str, Any]) -> dict[str, Any]:
        t = time.perf_counter()
        try:
            move = self._safe(state, self._decide(state))
        except Exception:
            move = self._fallback(state)
        self.spent += time.perf_counter() - t
        return move

    # ---- bookkeeping ----------------------------------------------------------------
    @staticmethod
    def _hand_key(state: dict[str, Any]) -> Any:
        h = state.get("hand")
        return ("hand", h) if h is not None else ("hole", tuple(state["hole"]))

    def _start_hand(self, state: dict[str, Any]) -> HandMemory:
        """Open a new HandMemory when a new hand begins (from pick() or the first act())."""
        key = self._hand_key(state)
        mem = self.mem
        if mem is None or mem.key != key or ("hand" not in str(key[0]) and len(state["board"]) < mem.board_len):
            if mem is not None and mem.last_bet_street in (1, 2):  # no on_hand_end: assume a fold
                self.opp.bets_faced += 1
                self.opp.folds += 1
            mem = self.mem = HandMemory(key)
            self.deals += 1
        return mem

    def _track(self, state: dict[str, Any]) -> HandMemory:
        board_len = len(state["board"])
        mem = self.mem
        new_hand = mem is None or mem.key != self._hand_key(state) or (
            state.get("hand") is None and board_len < mem.board_len)
        if not new_hand and mem.last_bet_street in (1, 2):
            # Our last action was a flop/turn bet. If a new hand starts now, the opponent folded.
            if STREETS.get(board_len, 3) > mem.last_bet_street or state["to_call"] > 0:
                self.opp.bets_faced += 1  # called (next street) or raised (still facing a bet)
                mem.last_bet_street = None
        if new_hand:
            mem = self._start_hand(state)
        mem.board_len = board_len
        street = STREETS.get(board_len, 3)
        blind = CONFIG["big_blind"] if street == 0 else 0
        if state["opp_street_bet"] > blind:
            mem.opp_bet[street] = True
        if street > 0:
            self.opp.chances += 1
            if state["to_call"] > 0:
                self.opp.aggressions += 1
        return mem

    # ---- decisions ------------------------------------------------------------------
    def _decide(self, state: dict[str, Any]) -> dict[str, Any]:
        mem = self._track(state)
        if not state["board"]:
            return self._preflop(state, mem)
        return self._postflop(state, mem)

    def _preflop(self, state: dict[str, Any], mem: HandMemory) -> dict[str, Any]:
        c, bb, r = CONFIG, CONFIG["big_blind"], self.rng.random()
        s = self._preflop_strength(state)
        to_call, legal = state["to_call"], state["legal"]
        raised = state["opp_street_bet"] > bb

        if not raised:
            if to_call == 0:  # big blind after a limp
                if s >= c["pre_iso_raise"] or (0.45 <= s < 0.55 and r < c["pre_iso_bluff_freq"]):
                    return self._raise_to(state, mem, c["pre_iso_size_bb"] * bb, street=0)
                return {"action": "check"}
            # small blind, first in
            if s >= c["pre_open_raise"] or (s >= c["pre_open_mix"] and r < c["pre_open_mix_freq"]):
                return self._raise_to(state, mem, c["pre_open_size_bb"] * bb, street=0)
            if s >= c["pre_open_play"]:
                return {"action": "call"}
            return {"action": "fold"}

        # Facing a raise
        price = mcc.pot_odds(to_call, state["pot"])
        stack_left = self._stack_left(state)
        if "raise" in legal and (s >= c["pre_3bet"] or (0.55 <= s < 0.60 and r < c["pre_3bet_bluff_freq"])):
            if to_call < 0.35 * stack_left:  # still room for a real re-raise
                return self._raise_to(state, mem, c["pre_3bet_mult"] * state["opp_street_bet"], street=0)
            return self._raise_to(state, mem, state.get("max_raise", 0), street=0)  # shove
        margin = c["pre_call_margin"]
        if to_call >= 0.4 * stack_left:  # big decision: demand more
            margin += 0.05
        if s > price + margin:
            return {"action": "call"}
        return {"action": "fold"}

    def _postflop(self, state: dict[str, Any], mem: HandMemory) -> dict[str, Any]:
        c, r = CONFIG, self.rng.random()
        hole = [parse_card(x) for x in state["hole"]]
        board = [parse_card(x) for x in state["board"]]
        street = STREETS.get(len(board), 3)
        thr, scare, improved = board_features(hole, board)
        eq = self._equity(state, hole, board)

        # Board-adjusted strength: equity vs a random hand overrates "the board plays".
        adj = eq
        if not improved:
            adj -= c["board_only_penalty"] * thr

        to_call, pot = state["to_call"], state["pot"]
        legal = state["legal"]
        opp_fold = self.opp.fold_rate()
        opp_aggr = self.opp.aggression()

        if to_call == 0:
            # --- nobody has bet: value bet, pot control, or bluff
            if adj >= c["post_strong"]:
                return self._bet(state, mem, 0.75, street)
            if adj >= c["post_good"]:
                return self._bet(state, mem, 0.5, street) if r < 0.75 else {"action": "check"}
            if adj >= c["post_medium"]:
                return self._bet(state, mem, 0.33, street) if (street == 1 and r < 0.25) else {"action": "check"}
            # weak hand: bluff sometimes
            p = c["cbet_bluff"] if (street == 1 and mem.preflop_aggressor) else c["bluff_base"]
            prev_checked = street >= 2 and not mem.opp_bet.get(street - 1) and not mem.we_raised.get(street - 1)
            if scare and prev_checked:
                p += c["scare_bluff_bonus"]  # represent the card that just came
            if opp_fold is not None:
                p *= 0.4 if opp_fold < 0.30 else (1.4 if opp_fold > 0.55 else 1.0)
            if r < min(p, 0.75):
                return self._bet(state, mem, 0.66 if scare else 0.5, street)
            return {"action": "check"}

        # --- facing a bet: discount for the opponent's range, then raise / call / fold
        bet_frac = to_call / max(1, pot - to_call)  # bet relative to the pot before it
        adj -= c["facing_bet_range_discount"] * min(bet_frac, 1.5)
        big_bet = to_call >= 0.75 * (pot - to_call) or to_call >= 0.9 * self._stack_left(state)
        if big_bet and thr > 0 and not improved:
            adj -= c["human_allin_penalty"]  # a human's big bet here usually has the hand
        if opp_aggr is not None:
            adj += 0.05 if opp_aggr > 0.5 else (-0.05 if opp_aggr < 0.2 else 0.0)

        if "raise" in legal:
            if adj >= c["post_strong"] + 0.05:
                return self._bet(state, mem, 1.0, street)
            if street == 1 and c["post_medium"] - 0.10 <= eq < c["post_good"] and r < c["semi_bluff_raise"] and not big_bet:
                return self._bet(state, mem, 1.0, street)
        price = mcc.pot_odds(to_call, pot)
        if adj > price + c["call_margin"]:
            return {"action": "call"}
        return {"action": "fold"}

    # ---- helpers --------------------------------------------------------------------
    def _preflop_strength(self, state: dict[str, Any]) -> float:
        """Preflop win chance. In Bazaar we know one opponent card: simulate against it."""
        known, dead = market_info(state)
        if known is None:
            return mcc.preflop_strength(state["hole"])
        hole = [parse_card(x) for x in state["hole"]]
        sims = min(CONFIG["max_sims"], int(self._budget(state) / (self.own_cost * 1.3)))
        if sims < CONFIG["min_sims"]:
            return mcc.preflop_strength(state["hole"])
        return sim_equity(hole, [], known, dead, sims, self.rng)

    def _equity(self, state: dict[str, Any], hole: list[int], board: list[int]) -> float:
        """Win chance. Simulates as much as the time bank allows; uses the known opponent
        card and the dead market cards in the Bazaar round."""
        c = CONFIG
        budget = self._budget(state)
        known, dead = market_info(state)
        if known is not None:
            sims = min(c["max_sims"], int(budget / (self.own_cost * 1.3))) if budget > 0 else 0
            if sims >= c["min_sims"]:
                return sim_equity(hole, board, known, dead, sims, self.rng)
            return quick_strength(hole, board)
        sims = int(budget / (self.sim_cost * 1.3)) if budget > 0 else 0
        if sims < c["min_sims"]:
            return quick_strength(hole, board)
        t = time.perf_counter()
        n = min(sims, c["max_sims"])
        if dead:
            try:
                eq = mcc.equity(state["hole"], state["board"], sims=n, dead=[str_card(x) for x in dead])
            except TypeError:
                eq = mcc.equity(state["hole"], state["board"], sims=n)
        else:
            eq = mcc.equity(state["hole"], state["board"], sims=n)
        per_sim = (time.perf_counter() - t) / min(sims, c["max_sims"])
        self.sim_cost = 0.7 * self.sim_cost + 0.3 * per_sim  # follow the real speed
        return eq

    @staticmethod
    def _stack_left(state: dict[str, Any]) -> int:
        """Chips I can still put in on this street (max_raise is my total for the street)."""
        if "max_raise" in state:
            my_street = state["opp_street_bet"] - state["to_call"]
            return max(1, state["max_raise"] - my_street)
        return 10 ** 9

    def _bet(self, state: dict[str, Any], mem: HandMemory, frac: float, street: int) -> dict[str, Any]:
        """Bet or raise by `frac` of the pot (pot after calling)."""
        target = state["opp_street_bet"] + frac * (state["pot"] + state["to_call"])
        return self._raise_to(state, mem, target, street)

    def _raise_to(self, state: dict[str, Any], mem: HandMemory, target: float, street: int) -> dict[str, Any]:
        if "raise" not in state["legal"]:
            return {"action": "call"} if state["to_call"] > 0 else {"action": "check"}
        lo, hi = state["min_raise"], state["max_raise"]
        amount = int(round(max(lo, min(target, hi))))
        if amount >= 0.7 * hi:  # most of the stack anyway: commit fully
            amount = hi
        mem.we_raised[street] = True
        if street == 0:
            mem.preflop_aggressor = True
        # remember flop/turn bets to learn the opponent's fold rate (not all-ins: those
        # run out to showdown and would look like folds)
        mem.last_bet_street = street if (street > 0 and amount < hi) else None
        return {"action": "raise", "amount": amount}

    @staticmethod
    def _safe(state: dict[str, Any], move: dict[str, Any]) -> dict[str, Any]:
        """Never return an illegal action."""
        legal = state["legal"]
        a = move.get("action")
        if a == "raise":
            if "raise" in legal:
                amt = int(max(state["min_raise"], min(move["amount"], state["max_raise"])))
                return {"action": "raise", "amount": amt}
            a = "call"
        if a == "fold" and state.get("to_call", 0) == 0 and "check" in legal:
            return {"action": "check"}  # never fold for free
        if a in legal:
            return {"action": a}
        for alt in ("check", "call", "fold"):
            if alt in legal:
                return {"action": alt}
        return {"action": legal[0]}

    @staticmethod
    def _fallback(state: dict[str, Any]) -> dict[str, Any]:
        legal = state.get("legal", ["fold"])
        for a in ("check", "call", "fold"):
            if a in legal:
                return {"action": a}
        return {"action": legal[0]}
