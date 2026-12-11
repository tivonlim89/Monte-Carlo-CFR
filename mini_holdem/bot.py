"""All-in bot as a single, standalone file: it imports nothing from this project.

Upload this file on its own (for example as /bot/bot.py). The bot goes all-in
whenever it may; when it is already all-in, or the opponent is, it calls.

State: the mini_holdem game tuple
    (street, history, contrib0, contrib1, to_act, raises_this_street, actions_this_street)
Answer: "a" (all-in) or "c" (check/call).
"""

STACK = 40  # chips per player, as in game.py


def bot(state, *args, **kwargs):
    """Always all-in; call only when all-in is no longer possible."""
    _, _, c0, c1, p = state[:5]
    my, opp = (c0, c1) if p == 0 else (c1, c0)
    return "a" if STACK - my > opp - my else "c"
