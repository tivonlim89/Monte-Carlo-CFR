"""LOCAL STAND-IN for the competition engine: heads-up no-limit hold'em. Testing only.

Emulates the posted rules as far as we know them:
  * 100 chips each, blinds 1/2; seat 0 = small blind / button acts first preflop,
    the big blind acts first after the flop
  * "raise" amount = total chips on this street ("raise to"), min_raise..max_raise
  * pot = all chips in the middle, including this street's bets
  * a match is played in halves of 20 deals; every half starts new Bot() instances
    (fresh process); every deal is played twice with the seats swapped
  * time bank per bot per half: 0.500 s + 0.015 s per hand dealt to it, charged with the
    wall time of every act()/pick()/hook call; an answer over 100 ms is a fault charged the
    full 100 ms; when the bank is empty the bot checks or folds for the rest of the half
  * a wrong, late or missing answer (or an exception) is a fault: check if legal, else fold
  * Bot() construction is not charged

variant="plain": the kit game (2 hole cards each).
variant="bazaar" (round 1 rule): each player gets 1 private card; 3 market cards lie face
up. After the blinds, before betting, bot.pick(state) returns 0..2. Different picks: each
adds its picked card (so each knows one opponent card), the third market card is out of
play. Same pick (clash): nobody gets a market card, all three are out of play, each gets one
more private card from the deck. Market cards never come back. A missing/invalid/late pick
is index 0 and a fault (a bot without pick() picks 0, no fault).
Stacks reset every hand.
"""
import os
import random
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "..", "mini_holdem"))
from cards import RANKS, SUITS, evaluate  # noqa: E402

SB, BB = 1, 2
BOARD_LEN = [0, 3, 4, 5]
STREET_NAMES = ["preflop", "flop", "turn", "river"]
DEALS_PER_HALF = 20
BANK_START = 0.500
BANK_PER_DEAL = 0.015
DECISION_LIMIT = 0.100
DECK_SIZE = 12  # cards drawn per deal: enough for bazaar (2 hole + 3 market + 5 board + 2 clash)


def card_str(c):
    return RANKS[c >> 2] + SUITS[c & 3]


def cstr(cs):
    return [card_str(c) for c in cs]


class Seat:
    """One bot across a whole match; the bot instance and bank are renewed every half."""

    def __init__(self, factory, name):
        self.factory, self.name = factory, name
        self.bot = None
        self.faults = 0
        self.late = 0
        self.illegal = 0
        self.crashes = 0
        self.bad_picks = 0
        self.bank_outs = 0
        self.decisions = 0
        self.time = 0.0
        self.max_time = 0.0
        self.min_bank = float("inf")
        self.fault_examples = []
        self.new_half()

    def new_half(self):
        self.bot = self.factory()  # start-up is not charged
        self.bank = BANK_START
        self.stopped = False
        self.hand_no = -1

    def new_deal(self):
        self.bank += BANK_PER_DEAL
        self.hand_no += 1

    def fault(self, kind, state, move=None):
        self.faults += 1
        if len(self.fault_examples) < 3:
            self.fault_examples.append((kind, dict(state), move))

    def call(self, method, arg, counts_as_decision=True):
        """Run bot.<method>(arg) on the clock. Returns (ok, result, late)."""
        fn = getattr(self.bot, method, None)
        if fn is None or self.stopped:
            return False, None, False
        if counts_as_decision:
            self.decisions += 1
        t = time.perf_counter()
        try:
            res = fn(arg)
            ok = True
        except Exception:
            res, ok = None, False
        dt = time.perf_counter() - t
        late = dt > DECISION_LIMIT
        self.bank -= DECISION_LIMIT if late else dt
        self.time += dt
        self.max_time = max(self.max_time, dt)
        self.min_bank = min(self.min_bank, self.bank)
        if self.bank <= 0 and not self.stopped:
            self.stopped = True
            self.bank_outs += 1
        return ok, res, late


def play_hand(seats, deck, stack=100, variant="plain"):
    """seats[0] = small blind / button. Returns chips won by seat 0 and seat 1."""
    for s in seats:
        s.new_deal()
    stacks, contrib = [stack, stack], [0, 0]
    street_bet = [0, 0]
    history = []  # (street name, seat, action, amount)
    market, picks, clash = [], [None, None], False

    if variant == "bazaar":
        hole = [[deck[0]], [deck[1]]]
        market = deck[2:5]
        board_all = deck[5:10]
    else:
        hole = [deck[0:2], deck[2:4]]
        board_all = deck[4:9]

    def put(p, x):
        x = min(x, stacks[p])
        stacks[p] -= x
        contrib[p] += x
        street_bet[p] += x
        return x

    for p in (0, 1):
        seats[p].call("on_hand_start", {"hand": seats[p].hand_no, "button": p == 0,
                                       "hole": cstr(hole[p]), "market": cstr(market)},
                      counts_as_decision=False)
    put(0, SB)
    put(1, BB)

    if variant == "bazaar":
        for p in (0, 1):
            seat = seats[p]
            pstate = {"hand": seat.hand_no, "hole": cstr(hole[p]), "board": [], "market": cstr(market),
                      "button": p == 0, "variant": variant}
            pick = 0
            if hasattr(seat.bot, "pick") and not seat.stopped:
                ok, res, late = seat.call("pick", dict(pstate))
                if not ok:
                    seat.crashes += 1
                    seat.fault("pick crash", pstate)
                elif late:
                    seat.late += 1
                    seat.fault("pick late", pstate, res)
                elif isinstance(res, int) and not isinstance(res, bool) and 0 <= res <= 2:
                    pick = res
                else:
                    seat.bad_picks += 1
                    seat.fault("pick invalid", pstate, res)
            picks[p] = pick
        if picks[0] != picks[1]:
            hole = [hole[0] + [market[picks[0]]], hole[1] + [market[picks[1]]]]
        else:
            clash = True
            hole = [hole[0] + [deck[10]], hole[1] + [deck[11]]]

    last_street = 0
    sides = [None, None]
    for street in range(4):
        board = board_all[:BOARD_LEN[street]]
        if street > 0:
            street_bet[:] = [0, 0]
        if street == 3 and variant == "seesaw":
            for q in (0, 1):
                seat = seats[q]
                side = "high"
                if hasattr(seat.bot, "seesaw") and not seat.stopped:
                    sst = {"hand": seat.hand_no, "hole": cstr(hole[q]), "board": cstr(board_all),
                           "pot": contrib[0] + contrib[1], "button": q == 0, "variant": variant}
                    ok, res_, late = seat.call("seesaw", sst)
                    if not ok:
                        seat.crashes += 1
                        seat.fault("seesaw crash", sst)
                    elif late:
                        seat.late += 1
                        seat.fault("seesaw late", sst, res_)
                    elif res_ in ("high", "low"):
                        side = res_
                    else:
                        seat.illegal += 1
                        seat.fault("seesaw invalid", sst, res_)
                sides[q] = side
        need = [True, True]
        p = 0 if street == 0 else 1
        last_raise = BB
        while need[0] or need[1]:
            if not need[p]:
                p = 1 - p
                continue
            opp = 1 - p
            to_call = street_bet[opp] - street_bet[p]
            if stacks[p] == 0 or (stacks[opp] == 0 and to_call <= 0):
                need[p] = False
                p = opp
                continue
            last_street = street
            seat = seats[p]
            legal = ["fold", "call"] if to_call > 0 else ["check"]
            state = {"hand": seat.hand_no, "street": STREET_NAMES[street],
                     "hole": cstr(hole[p]), "board": cstr(board),
                     "pot": contrib[0] + contrib[1], "my_street_bet": street_bet[p],
                     "opp_street_bet": street_bet[opp], "to_call": min(to_call, stacks[p]),
                     "my_stack": stacks[p], "opp_stack": stacks[opp], "legal": legal,
                     "history": [[h[0], "me" if h[1] == p else "opp", h[2], h[3]] for h in history],
                     "clock_ms": round(seat.bank * 1000, 1), "button": p == 0, "variant": variant}
            if sides[0] is not None:
                state["my_side"], state["opp_side"] = sides[p], sides[opp]
            if variant == "bazaar":
                state.update({"market": cstr(market), "my_pick": picks[p], "opp_pick": picks[opp],
                              "clash": clash})
            if stacks[p] > to_call and stacks[opp] > 0:
                legal.append("raise")
                max_r = street_bet[p] + stacks[p]
                state["max_raise"] = max_r
                state["min_raise"] = min(street_bet[opp] + max(last_raise, BB), max_r)
            a, move = ("check" if "check" in legal else "fold"), None
            if not seat.stopped:
                ok, move, late = seat.call("act", dict(state, legal=list(legal)))
                if not ok:
                    seat.crashes += 1
                    seat.fault("crash", state)
                elif late:
                    seat.late += 1
                    seat.fault("late", state, move)
                else:
                    cand = move.get("action") if isinstance(move, dict) else None
                    good = cand in legal
                    if good and cand == "raise":
                        amt = move.get("amount")
                        good = (isinstance(amt, (int, float)) and not isinstance(amt, bool)
                                and state["min_raise"] <= amt <= state["max_raise"])
                    if good:
                        a = cand
                    else:
                        seat.illegal += 1
                        seat.fault("illegal", state, move)
            if a == "fold":
                history.append((STREET_NAMES[street], p, "fold", 0))
                lost = contrib[p]  # the folder loses what it put in
                res = (lost, -lost) if opp == 0 else (-lost, lost)
                _end(seats, res, False, board, hole, picks, clash, sides)
                return res
            if a == "call":
                history.append((STREET_NAMES[street], p, "call", put(p, to_call)))
            elif a == "check":
                history.append((STREET_NAMES[street], p, "check", 0))
            elif a == "raise":
                amt = int(move["amount"])
                inc = amt - street_bet[opp]
                if inc >= last_raise:
                    last_raise = inc
                put(p, amt - street_bet[p])
                history.append((STREET_NAMES[street], p, "raise", amt))
                need[opp] = True
            need[p] = False
            p = opp
    # showdown; an uncalled excess goes back to its owner
    v0 = evaluate(hole[0] + board_all)
    v1 = evaluate(hole[1] + board_all)
    matched = min(contrib)
    if sides[0] is not None and sides[0] != sides[1]:
        v0 = v1
    elif sides[0] == "low":
        v0, v1 = -v0, -v1
    res = (0, 0) if v0 == v1 else ((matched, -matched) if v0 > v1 else (-matched, matched))
    _end(seats, res, True, board_all, hole, picks, clash, sides)
    return res


def _end(seats, res, showdown, board, hole, picks, clash, sides=(None, None)):
    for p in (0, 1):
        extra = {"my_side": sides[p], "opp_side": sides[1 - p]} if sides[0] is not None else {}
        seats[p].call("on_hand_end", {**extra, "hand": seats[p].hand_no, "delta": res[p], "showdown": showdown,
                                     "board": cstr(board), "opp_hole": cstr(hole[1 - p]) if showdown else None,
                                     "my_pick": picks[p], "opp_pick": picks[1 - p], "clash": clash},
                      counts_as_decision=False)


def run_match(make_a, make_b, hands=2000, stack=100, seed=1, names=("A", "B"), variant="plain"):
    """Halves of DEALS_PER_HALF deals with fresh bots; every deal is played twice with the
    seats swapped. `hands` counts both plays of a deal."""
    rng = random.Random(seed)
    a, b = Seat(make_a, names[0]), Seat(make_b, names[1])
    # Platform format: a half = DEALS_PER_HALF deals (button alternates) with fresh bots,
    # then a second half with fresh bots plays the same deals with seats and cards swapped.
    pairs = []
    deals = hands // 2
    decks = [rng.sample(range(52), DECK_SIZE) for _ in range(deals)]
    for start in range(0, deals, DEALS_PER_HALF):
        block = decks[start:start + DEALS_PER_HALF]
        first, second = [], []
        for half, out in ((0, first), (1, second)):
            if start > 0 or half > 0:
                a.new_half()
                b.new_half()
            for k, deck in enumerate(block):
                a_small_blind = (k % 2 == 0) != (half == 1)
                seats = [a, b] if a_small_blind else [b, a]
                out.append(play_hand(seats, deck, stack, variant)[0 if a_small_blind else 1])
        pairs += [x + y for x, y in zip(first, second)]
    n = len(pairs)
    mean = sum(pairs) / n
    var = sum((x - mean) ** 2 for x in pairs) / max(1, n - 1)
    bb100 = 100 * (mean / 2) / BB
    ci = 1.96 * 100 * ((var / n) ** 0.5 / 2) / BB

    def info(s):
        return {"faults": s.faults, "fault_pct": 100 * s.faults / max(1, s.decisions),
                "late": s.late, "illegal": s.illegal, "crashes": s.crashes, "bad_picks": s.bad_picks,
                "bank_outs": s.bank_outs, "decisions": s.decisions,
                "ms_avg": 1000 * s.time / max(1, s.decisions), "ms_max": 1000 * s.max_time,
                "min_bank_ms": 1000 * s.min_bank, "examples": s.fault_examples}

    return {"bb100": bb100, "ci": ci, "chips": sum(pairs), "hands": 2 * n, "a": info(a), "b": info(b)}
