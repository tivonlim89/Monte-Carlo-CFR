"""Play heads-up mini Hold'em against the trained MCCFR bot.

    python play.py new          deal a new hand (you alternate small/big blind)
    python play.py act <a>      f=fold  c=check/call  h=½-pot  p=pot  a=all-in
    python play.py status       show the current hand
    python play.py reset        reset the running score

The bot plays the average strategy from strategy.pkl. It sees only its own
cards and the board, bucketed exactly as in training.
"""
import json
import os
import pickle
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from abstraction import N_EQ, decode, human_adjust, post_bucket  # noqa: E402
from cards import (DECK, cards_str, equity, evaluate, hand_name,  # noqa: E402
                   preflop_class, preflop_class_name)
from game import (ACTION_NAMES, BB, STACK, STREETS, action_amount,  # noqa: E402
                  apply_action, initial_state, is_terminal, legal_actions, utility)

HERE = os.path.dirname(os.path.abspath(__file__))
SESSION = os.path.join(HERE, ".session.json")
BOARD_LEN = [0, 3, 4, 5]


def load_pickle(name):
    with open(os.path.join(HERE, name), "rb") as f:
        return pickle.load(f)


def load_session():
    if os.path.exists(SESSION):
        with open(SESSION) as f:
            return json.load(f)
    return {"score": 0, "hands": 0, "hand": None}


def save_session(sess):
    with open(SESSION, "w") as f:
        json.dump(sess, f)


def state_of(hand):
    s = hand["state"]
    return tuple(s) if not isinstance(s[0], str) else tuple(s)


def bot_bucket(hand, street, thresholds):
    hole = hand["holes"][hand["bot"]]
    if street == 0:
        return preflop_class(hole)
    board = hand["board"][:BOARD_LEN[street]]
    eq = equity(hole, board, 1500)
    return post_bucket(eq, hole, board, thresholds[street - 1])


def neighbours(street, bucket):
    """Buckets to borrow from for an unseen history, closest first.
    Preflop: neighbouring classes. Postflop: same board features, nearby equity."""
    if street == 0:
        for d in range(1, 169):
            yield bucket - d
            yield bucket + d
        return
    e, thr, scare, imp = decode(bucket)
    for d in range(1, N_EQ):
        for e2 in (e - d, e + d):
            if 0 <= e2 < N_EQ:
                yield ((e2 * 3 + thr) * 2 + scare) * 2 + imp


def bot_policy(hand, s, strategy, thresholds):
    street, hist = s[0], s[1]
    acts = legal_actions(s)
    bucket = bot_bucket(hand, street, thresholds)
    entry = strategy.get(f"{street}.{bucket}|{hist}")
    if entry is None:  # unseen history: borrow the closest bucket with this history
        for b in neighbours(street, bucket):
            entry = strategy.get(f"{street}.{b}|{hist}")
            if entry:
                break
    if entry is None or entry[0] != acts:
        return acts, [1.0 / len(acts)] * len(acts), bucket
    probs = entry[1]
    if street > 0:  # assume a human's all-in on a scary board is usually real
        probs = human_adjust(s, bucket, acts, probs, STACK)
    return acts, probs, bucket


def describe(s, a):
    amt = action_amount(s, a)
    if a == "f":
        return "fold"
    if a == "c":
        return "check" if amt == 0 else f"call {amt}"
    if a == "a":
        return f"all-in ({amt})"
    my = s[2] if s[4] == 0 else s[3]
    opp = s[3] if s[4] == 0 else s[2]
    size = " (½ pot)" if a == "h" else " (pot)"
    if opp == my and s[0] > 0:
        return f"bet {amt}{size}"
    return f"raise: call {opp - my} + raise {amt - (opp - my)}{size}"


def run_bot(hand, strategy, thresholds):
    s = state_of(hand)
    while not is_terminal(s) and s[4] == hand["bot"]:
        acts, probs, bucket = bot_policy(hand, s, strategy, thresholds)
        a = random.choices(acts, probs)[0]
        hand["last_street"] = s[0]
        hand["log"].append(f"{STREETS[s[0]]}: Bot {describe(s, a)}")
        hand["bot_decisions"].append({
            "street": STREETS[s[0]], "bucket": bucket,
            "probs": {ACTION_NAMES[x]: round(p, 3) for x, p in zip(acts, probs)},
            "chose": ACTION_NAMES[a]})
        s = apply_action(s, a)
    hand["state"] = list(s)


def show(sess):
    hand = sess["hand"]
    if hand is None:
        print("No hand in progress. Run: python play.py new")
        return
    s = state_of(hand)
    you, bot = 1 - hand["bot"], hand["bot"]
    seat = "small blind" if you == 0 else "big blind"
    print(f"=== Hand #{sess['hands']} — you are the {seat} (stacks {STACK}, blinds 1/{BB}) ===")
    print(f"Your cards: {cards_str(hand['holes'][you])}")
    if is_terminal(s):
        street = 3 if s[0] == "S" else hand["last_street"]
    else:
        street = s[0]
        hand["last_street"] = street
    if BOARD_LEN[street]:
        print(f"Board:      {cards_str(hand['board'][:BOARD_LEN[street]])}")
    for line in hand["log"]:
        print("  " + line)
    if not is_terminal(s):
        c = [s[2], s[3]]
        print(f"Pot {c[0] + c[1]} | you have {STACK - c[you]} behind, bot has {STACK - c[bot]} behind")
        print("Your options: " + ", ".join(f"[{a}] {describe(s, a)}" for a in legal_actions(s)))
        return
    sd = hand["showdown"]
    won = utility(s, you, sd)
    if s[0] == "S":
        print(f"Showdown — bot shows {cards_str(hand['holes'][bot])}")
        print(f"  You: {hand_name(hand['holes'][you] + hand['board'])}   "
              f"Bot: {hand_name(hand['holes'][bot] + hand['board'])}")
    else:
        print(f"{'Bot' if s[1] == bot else 'You'} folded. Bot had {cards_str(hand['holes'][bot])} "
              f"({preflop_class_name(preflop_class(hand['holes'][bot]))})")
    print(f"Result: you {'won' if won > 0 else 'lost' if won < 0 else 'split'} {abs(won)} chips"
          f"  ({won / BB:+.1f} BB)")
    print(f"Running score after {sess['hands']} hands: {sess['score']:+d} chips "
          f"({sess['score'] / BB:+.1f} BB)")
    print("Bot's decisions (probabilities from its trained strategy):")
    for d in hand["bot_decisions"]:
        probs = ", ".join(f"{k} {v:.0%}" for k, v in d["probs"].items())
        print(f"  {d['street']} (bucket {d['bucket']}): {probs} -> {d['chose']}")


def finish_if_over(sess):
    hand = sess["hand"]
    s = state_of(hand)
    if is_terminal(s) and not hand.get("scored"):
        sess["score"] += utility(s, 1 - hand["bot"], hand["showdown"])
        hand["scored"] = True


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    sess = load_session()
    if cmd == "reset":
        sess = {"score": 0, "hands": 0, "hand": None}
        save_session(sess)
        print("Score reset.")
        return
    if cmd == "status":
        show(sess)
        return
    strategy = load_pickle("strategy.pkl")["strategy"]
    thresholds = load_pickle("pool.pkl")["thresholds"]
    if cmd == "new":
        if sess["hand"] and not is_terminal(state_of(sess["hand"])):
            print("Finish the current hand first.")
            show(sess)
            return
        cards = random.SystemRandom().sample(DECK, 9)
        holes, board = [cards[0:2], cards[2:4]], cards[4:9]
        v0, v1 = evaluate(holes[0] + board), evaluate(holes[1] + board)
        sess["hands"] += 1
        sess["hand"] = {
            "holes": holes, "board": board, "bot": sess["hands"] % 2,  # alternate seats
            "showdown": 1 if v0 > v1 else -1 if v0 < v1 else 0,
            "state": list(initial_state()), "log": [], "bot_decisions": [], "last_street": 0}
        run_bot(sess["hand"], strategy, thresholds)
    elif cmd == "act":
        hand = sess["hand"]
        if not hand or is_terminal(state_of(hand)):
            print("No hand in progress. Run: python play.py new")
            return
        s = state_of(hand)
        a = sys.argv[2] if len(sys.argv) > 2 else ""
        if a not in legal_actions(s):
            print(f"'{a}' is not a legal action here.")
            show(sess)
            return
        hand["log"].append(f"{STREETS[s[0]]}: You {describe(s, a)}")
        hand["last_street"] = s[0]
        hand["state"] = list(apply_action(s, a))
        run_bot(hand, strategy, thresholds)
    finish_if_over(sess)
    save_session(sess)
    show(sess)


if __name__ == "__main__":
    main()
