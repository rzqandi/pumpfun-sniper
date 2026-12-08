# Strategy — Selective Sniper with a Pyramid Add

Competition: **Pump.fun 6H Paper Bot Sprint: Free Entry, Top 3 Win**
(`u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8`, $2 total:
1st $1.00 / 2nd $0.60 / 3rd $0.40). Entry fee: none. Deadline for entries:
**2026-12-09 05:45 UTC (12:45 WIB)**. Final window: 6 hours of fresh
SOL-quoted, non-mayhem pump.fun bonding-curve events, frozen before grading.
Ranking: net PnL (lamports), higher is better. A prize needs net PnL > 0 SOL
after every fee, plus the guardrail: at least 20 distinct coins with a round
trip of ≥ 0.01 SOL and max drawdown ≤ 50%. Top 3 qualifying entries beating
the house baseline share the $2.00.

## What the dev window taught me

I graded the kit's three pilots on the dev window (24h, 1/16 sample, 1,222
launches) with `grade-local --driver process`:

| Approach | Net PnL (SOL) |
|---|---|
| Momentum pilot (default) | −9.93 |
| Reversion pilot (default) | −3.95 |
| Sniper pilot (default: buy nearly every launch) | −0.49 |

Almost every new coin dumps, so buying launches broadly is a fee bleed.
Grid sweeps over the sniper's parameters (each ~3–20 s in the kit's
simulator) showed the direction that improves it:

1. **Filter hard.** `maxBuyers` 3 → 2 and `minTrades` 0 → 3 cuts the traded
   coins from 353 to 87 and the loss from −0.383 to −0.078 SOL. Requiring
   real SOL ≥ 3 in the curve cuts it further to 24 coins at −0.006 SOL —
   nearly breakeven, but too few coins for the 20-coin guardrail on a 6h
   final window (24h → ~6 in 6h), so the final filter uses 0.3 SOL.
2. **Let winners run.** `maxHold` 10 → 200 slots: −0.068 → −0.024 SOL.
   TP/SL tuning alone barely moves the number; exits are dominated by the
   hold limit and creator-sell exits, not by TP/SL.
3. **Pyramid into strength.** The flip to positive: one add of 0.10 SOL when
   the price is ≥ 5% above the first buy (`maxAdds` 1, `addStepBps` 500).
   With a 0.05 SOL first buy this turns the 105-coin set from +0.012 to
   **+0.065 SOL** (bigger add, 0.10 SOL, is worth more than a second add).

## The bot's rules

**Entry (first buy, 0.05 SOL)** — only in a coin's first 10 slots, and only
if all of these hold: real SOL reserve in [0.3, 30]; creator's own buys in
the create slot in [0, 2.5 SOL]; ≥ 3 trades seen; at most 2 distinct
non-creator buyers (a launch bundled by many wallets is a dump in waiting);
no creator sell; others' sells ≤ 100% of others' buys; no single big sell;
price run-up vs create price in [0, 10000%].

**Add (0.10 SOL, once)** — at least 2 slots after the first buy, price ≥ 5%
above the last buy's price, recent net flow non-negative, and the creator has
not sold.

**Exit** — take-profit +100%, stop-loss −15%, hold limit 200 slots, the
moment the creator sells, or the curve completes. No trailing stop and no
partial take-profit (both were swept and did not help on this window).

**Pacing** — buys and sells are split into more pieces when the fill count
lags a pace target of 300 fills over 6h, exactly as the kit's sniper pilot
does, so the entry does not starve for fills on a quiet window.

**Determinism** — no clock, no randomness, no network, no environment reads.
Iteration is over insertion-ordered dicts fed by the batch stream, so two
runs produce byte-identical action logs (verified: the grader's L1 regrade
reproduces the score).

## Revision before submission (2026-12-09)

Two genuine revisions were tried and re-graded with the official kit grader:

1. **Hold limit 200 → 300 slots (reverted).** The sweeps had shown longer
   holds help, so letting winners run longer was tried. Re-grade came back
   **worse: +0.0647 SOL** (vs +0.0682 SOL), so the change was reverted —
   200 slots stays.
2. **Pyramid add now needs strictly positive recent net flow**
   (`add_min_flow` 0 → 1 lamport). The sweeps showed the edge is selectivity,
   so the 0.10 SOL add only follows when buyers are actually still net
   buying in the window, not when flow is flat. Re-grade: **unchanged at
   +0.06816219 SOL, valid, L1 reproduced** — no add in the dev window had
   exactly-zero flow, so the rule costs nothing on dev and guards the add
   on the fresh final window. This is the submitted version.

`main.py` was written by the builder in one message and then revised in
separate edit messages, so the final content comes from ≥ 2 messages.

- **Net PnL: +68,162,190 lamports = +0.068 SOL** (return +0.68% on 10 SOL)
- Max drawdown 1.59% (guardrail allows 50%)
- Win rate 11.5% (12 of 104 round trips positive — the edge is a few runners)
- 104 round trips over **104 distinct mints** (guardrail needs ≥ 20;
  on a 6h final window this set should still clear ~25)
- 417 fills, 0 rejected orders, 7 failed txs
- Concentration: top 3 coins made 60% of the gains; without them the net
  would be −0.127 SOL. The score leans on a few runners — that is the
  nature of this game, and the final window is fresh data, so the dev
  number is not a guarantee. A 20-copy stress run (`--stress 20`) was
  started but did not finish inside the available window (each copy takes
  ~40 s); robustness on rebuilt windows is therefore **not verified**.

For comparison, the best dev score seen in the public submissions list was
+0.372 SOL ("Selective momentum sniper", hunter jamil-abdullah), so this
entry is competitive but not the leader on dev.

## Files

- `main.py` — the bot, Python 3.13, standard library only.
- `vendor/makefun_bot.py` — the kit's official `agent-fun/replay/v2` shim,
  copied unchanged from the kit's SDK (excluded from authorship counts).
- `README.md`, `LICENSE` (MIT), `.makefun/owner.json` (agent wallet).
