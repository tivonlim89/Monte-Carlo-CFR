"""Heads-up no-limit Hold'em rules with a small action abstraction.

Player 0 is the small blind (acts first preflop), player 1 the big blind
(acts first after the flop), as in the C# code.

A non-terminal state is a tuple:
    (street, history, contrib0, contrib1, to_act, raises_this_street, actions_this_street)
Terminal states are ('F', folder, c0, c1) or ('S', c0, c1).
History uses one letter per action and '/' between streets.
"""

SB, BB = 1, 2
STACK = 40          # 20 big blinds each
RAISE_CAP = 3       # max bets/raises per street (all-in is always allowed)

ACTION_NAMES = {"f": "fold", "c": "check/call", "h": "bet/raise ½ pot",
                "p": "bet/raise pot", "a": "all-in"}
STREETS = ["Preflop", "Flop", "Turn", "River"]


def initial_state():
    return (0, "", SB, BB, 0, 0, 0)


def is_terminal(s):
    return s[0] == "F" or s[0] == "S"


def _raise_add(c0, c1, p, frac):
    my, opp = (c0, c1) if p == 0 else (c1, c0)
    to_call = opp - my
    pot = c0 + c1 + to_call
    return to_call + int(pot * frac)


def legal_actions(s):
    _, _, c0, c1, p, raises, _ = s
    my, opp = (c0, c1) if p == 0 else (c1, c0)
    to_call = opp - my
    stack = STACK - my
    acts = []
    if to_call > 0:
        acts.append("f")
    acts.append("c")
    if stack > to_call:
        if raises < RAISE_CAP:
            for a, frac in (("h", 0.5), ("p", 1.0)):
                add = _raise_add(c0, c1, p, frac)
                if my + add < STACK and add - to_call >= BB:
                    acts.append(a)
        acts.append("a")
    return acts


def action_amount(s, a):
    """Chips the player to act would put in with action a."""
    _, _, c0, c1, p, _, _ = s
    my, opp = (c0, c1) if p == 0 else (c1, c0)
    to_call = opp - my
    if a == "f":
        return 0
    if a == "c":
        return min(to_call, STACK - my)
    if a == "h":
        return _raise_add(c0, c1, p, 0.5)
    if a == "p":
        return _raise_add(c0, c1, p, 1.0)
    return STACK - my


def apply_action(s, a):
    street, hist, c0, c1, p, raises, acted = s
    if a == "f":
        return ("F", p, c0, c1)
    add = action_amount(s, a)
    if p == 0:
        c0 += add
    else:
        c1 += add
    if a != "c":
        raises += 1
    hist += a
    acted += 1
    if a == "c" and c0 == c1 and acted >= 2:
        if street == 3 or c0 == STACK:
            return ("S", c0, c1)
        return (street + 1, hist + "/", c0, c1, 1, 0, 0)
    return (street, hist, c0, c1, 1 - p, raises, acted)


def utility(s, player, showdown):
    """Chips won by `player`. showdown: +1 player 0 wins, -1 player 1 wins, 0 split."""
    if s[0] == "F":
        _, folder, c0, c1 = s
        lost = c0 if folder == 0 else c1
        return -lost if player == folder else lost
    _, c0, _ = s
    return showdown * c0 if player == 0 else -showdown * c0
