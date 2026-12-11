"""The MCC starter bot (level 1), copied unchanged as a sparring partner for local tests."""

from typing import Any

import mcc


class Bot:
    def act(self, state: dict[str, Any]) -> dict[str, Any]:
        legal = state["legal"]
        board = state["board"]

        # 1. How strong is my hand?  A number from 0 to 1: the chance to win.
        if not board:
            strength = mcc.preflop_strength(state["hole"])  # table lookup, instant
        else:
            strength = mcc.equity(state["hole"], board, sims=100)  # simulation

        # 2. Strong hand and nobody has raised yet: bet.  Before the flop the opponent
        #    has only posted a blind (at most 2 chips), so "not raised" means <= 2.
        wanted = 0.60 if not board else 0.70
        if "raise" in legal and state["opp_street_bet"] <= 2 and strength > wanted:
            size = 6 if not board else state["pot"] // 2  # 3 big blinds, or half the pot
            size = max(state["min_raise"], min(size, state["max_raise"]))
            return {"action": "raise", "amount": size}

        # 3. Otherwise stay in only if the price is right.
        if state["to_call"] == 0:
            return {"action": "check"}  # free: never fold when you can check
        price = mcc.pot_odds(state["to_call"], state["pot"])
        if strength > price + 0.10:
            return {"action": "call"}
        return {"action": "fold"}
