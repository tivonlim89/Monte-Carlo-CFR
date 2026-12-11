# Mini Hold'em MCCFR (Python)

A small, dependency-free Python port of the C# bot's algorithm, so a strategy can be
trained in minutes on an ordinary machine and played against.

| | C# bot (`Poker-MCCFRM/`) | Mini Hold'em |
|---|---|---|
| Game | Heads-up NLHE, 100 BB | Heads-up NLHE, 20 BB, blinds 1/2 |
| Actions | fold, call, 1×/1.5×/2× pot, all-in | fold, call, ½ pot, pot, all-in (max 3 raises/street) |
| Preflop abstraction | 169 lossless classes | 169 lossless classes |
| Postflop abstraction | 1000 k-means buckets (OCHS river, EMD flop/turn) | v2: 10 equity buckets × board texture = 120 buckets per street (see below) |
| Algorithm | External-sampling MCCFR, regret matching, pruning, Linear CFR discount | Same |
| Average strategy | Sampled action counter, preflop only | Strategy sum at opponent nodes, all streets |

## Board-aware abstraction (v2)

v1 bucketed a postflop hand only by its equity against a random hand. On a board
like 8♠8♦6♣6♠J♦ the hand A5 then looks strong (63% vs a random hand), although
the board makes the two pair and only the ace kicker is the bot's own.
`abstraction.py` adds what a human reads from the board:

- **threat** (0–2): paired board, 3+ cards of a suit, 3 ranks within a straight window
- **scare**: the newest card raised the threat (turn/river), the card to bluff on
- **improved**: do the hole cards make a better hand category than the board alone?

MCCFR learns from these features when an all-in on a scary board is strong and
when a scare card is worth a bluff. On top of that, an optional **human prior**
(`HUMAN_PRIOR`) lowers the call probability against an all-in on a threatening
board when only the board plays, assuming a human rarely bluffs all-in there.
The v1 files are kept as `pool_v1.pkl` / `strategy_v1.pkl` for comparison:

```bash
python3 match.py 100000 7 compare   # v1 vs v2 vs v2+prior against NIT/TAG/LAG/Station/Switcher + head-to-head
```

## Use

```bash
python3 build_pool.py 100000 64   # ~1 min on 4 cores: deals + equity buckets -> pool.pkl
python3 train.py 15               # train for 15 minutes -> strategy.pkl
python3 benchmark.py              # bot vs calling station / random player, in BB/100
python3 play.py new               # deal a hand against the bot
python3 play.py act c             # f fold, c check/call, h half pot, p pot, a all-in
```

`pool.pkl`, `strategy.pkl` and `.session.json` are generated files and are not committed.

## All-in bot

`bot.py` is a bot that goes all-in every time it is its turn (and calls when it
is already all-in). Every hand therefore ends preflop, so it needs no `pool.pkl` and no
training. `bot.py` is a single file without project imports, so it can be uploaded on
its own. `allin_bot.py` plays it against NIT, TAG, LAG and Station from `match.py`, and against the
trained MCCFR bot if `strategy.pkl` exists:

```bash
python3 allin_bot.py 20000      # hands per opponent, result in BB/100 for the all-in bot
```

## Browser UI

`ui/index.html` is a single-page table to play against the bot in the browser, with a
running score, the bot's action probabilities for every decision, and a test mode
(show the bot's cards, show its decisions live). The game rules and hand evaluator are
ported to JavaScript and checked against the Python versions.

```bash
python3 export_ui.py                      # after training: strategy.pkl -> ui/strategy.json
cd ui && python3 -m http.server 8000      # then open http://localhost:8000
```

Keys: F fold, C check/call, H ½ pot, P pot, A all-in, N or Enter next hand.
