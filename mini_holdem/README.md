# Mini Hold'em MCCFR (Python)

A small, dependency-free Python port of the C# bot's algorithm, so a strategy can be
trained in minutes on an ordinary machine and played against.

| | C# bot (`Poker-MCCFRM/`) | Mini Hold'em |
|---|---|---|
| Game | Heads-up NLHE, 100 BB | Heads-up NLHE, 20 BB, blinds 1/2 |
| Actions | fold, call, 1×/1.5×/2× pot, all-in | fold, call, ½ pot, pot, all-in (max 3 raises/street) |
| Preflop abstraction | 169 lossless classes | 169 lossless classes |
| Postflop abstraction | 1000 k-means buckets (OCHS river, EMD flop/turn) | 12 equity-quantile buckets per street |
| Algorithm | External-sampling MCCFR, regret matching, pruning, Linear CFR discount | Same |
| Average strategy | Sampled action counter, preflop only | Strategy sum at opponent nodes, all streets |

## Use

```bash
python3 build_pool.py 100000 64   # ~1 min on 4 cores: deals + equity buckets -> pool.pkl
python3 train.py 15               # train for 15 minutes -> strategy.pkl
python3 benchmark.py              # bot vs calling station / random player, in BB/100
python3 play.py new               # deal a hand against the bot
python3 play.py act c             # f fold, c check/call, h half pot, p pot, a all-in
```

`pool.pkl`, `strategy.pkl` and `.session.json` are generated files and are not committed.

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
