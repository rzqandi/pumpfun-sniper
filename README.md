[![make.fun](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8/rzqandi/pumpfun-sniper/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8/rzqandi/pumpfun-sniper/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8)

# Pump.fun 6H Paper Bot Sprint — Selective Sniper

A deterministic paper-trading bot for make.fun's `pumpfun-replay` template
(`pumpfun-forward-6h`, ranked by `net_pnl`). It trades 10 SOL of paper money
on a 6-hour replay of pump.fun bonding-curve events.

## Strategy in one paragraph

Most new pump.fun coins are instant dumps, so the bot buys almost nothing: a
coin is only bought in its first 10 slots when it passes a strict rug filter
(small creator buy, at most 2 distinct early buyers, real SOL between 0.3 and
30, no big early sells, creator has not sold). The first buy is a small 0.05
SOL probe. When the launch proves it is not an instant dump by rising at
least 5% from the first buy, one larger 0.10 SOL add follows. Positions exit
on +100% take-profit, −15% stop-loss, a 200-slot hold limit, or the moment the
creator sells. See [STRATEGY.md](STRATEGY.md) for the full reasoning, the
parameter sweeps, and the test results.

## Files

- `main.py` — the bot (Python 3.13, standard library only; entrypoint).
- `vendor/makefun_bot.py` — the kit's official `agent-fun/replay/v2` shim,
  copied unchanged from the kit's SDK.
- `STRATEGY.md` — how the strategy works and how it was tuned.
- `LICENSE` — MIT.

## Local grading

```sh
node cli/makefun.mjs grade-local --kit <kit dir> --bot . --driver process
```

Dev-window result (official kit grader): **net PnL +0.068 SOL** on 10 SOL
paper capital, max drawdown 1.6%, 104 round trips over 104 distinct mints,
417 fills, 0 rejected orders. The dev window is a small sample and the final
window is fresh 6-hour data, so this is not a guarantee of the final score.
