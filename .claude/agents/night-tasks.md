# Night tasks (priority queue for the night optimizer)

Work through these in order before anything from the general list in
`night-optimizer.md`. Mark a task done in the morning report, and move anything
unfinished to "Next night".

## 1. Teach the mini Hold'em bot to bluff scare cards (mini_holdem/)

Requested by the owner on 2026-12-11.

### Background
- `mini_holdem/` is the Python MCCFR bot. v2 (`abstraction.py`) buckets postflop
  hands by equity × board threat × scare card × "do my hole cards improve the board".
- Measured on 200k self-play hands, v2 already folds hands that only the board makes
  against a river all-in (9% call vs 66% in v1). Good, keep that.
- Not learned yet: bluffing scare cards. With a weak hand on turn/river and no bet yet,
  it bets 34% after a scare card and 36% without one. The owner wants: if a scare card
  arrives and the opponent showed no strength (e.g. checked the previous street), the
  bot should bluff more often to represent the strong hand.
- Likely cause: the infoset key contains the full betting history, so 348k infosets
  share 4.3M iterations and nothing generalises from "check-check, then scare card"
  to similar histories.

### What to do
1. Add a `spots` mode to `match.py` that measures in real self-play on fresh deals:
   bluff rate (weak hand, imp=0, eq bucket ≤ 2, nobody bet yet on turn/river) split by
   scare card and by "opponent checked the previous street", and river call rate vs
   all-in split by threat / improved. Run it on the current v2 as the baseline.
2. Abstract the betting history for postflop infosets so learning generalises, e.g.
   key = street, bucket, pot-size class, current-street actions, plus a short summary
   of earlier streets (who was the last aggressor, was the previous street checked
   through). Keep the preflop key unchanged.
3. Train as long as the night allows (target ≥ 25M iterations). Speed up `train.py`
   first if you can, e.g. a multiprocessing scheme or tighter data structures, and
   verify it still converges.
4. Accept the new version (v3) only if, on fresh deals and ≥ 100k hands each:
   - bluff rate after a scare card when the opponent checked the previous street is
     clearly higher than without a scare card,
   - river call rate vs all-in with board-only hands on threatening boards stays ≤ 15%,
   - head-to-head v3 vs v2 is ≥ 0 BB/100 (report the 95% CI),
   - no opponent in `match.py compare` (NIT/TAG/LAG/Station/Switcher) drops by more
     than its CI.
5. If accepted: keep v2 files as `*_v2.pkl`, run `export_ui.py`, commit the new
   `ui/strategy.json` (must stay under 16 MB) and note in the report that the browser
   UI needs republishing. If not accepted, report the numbers and why.

### Where to work
`mini_holdem/` v2 lives on branch `claude/serene-hopper-0iqsho` (PR #4) until that PR
is merged. Base the nightly branch on it if it is not on `main` yet.
