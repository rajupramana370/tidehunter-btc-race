[![make.fun · btc-race-4h-20261201-1000](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/rajupramana370/tidehunter-btc-race/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/rajupramana370/tidehunter-btc-race/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)

# Tidehunter — BTC scalp bot for make.fun

A trading bot for the make.fun competition `btc-race-4h-20261201-1000`
("BTC scalp race on 1-minute bars"). It trades Coinbase Wrapped BTC
(cbBTC) against USDC on 1-minute bars, starting with $1,000 of paper money.

## What it does

Two layers, because the dev window is a near-random walk with ~7.5 bps of
1-minute volatility and only a slow +2.9% drift over 24 hours, and no
1-minute signal tested on it beats the ~15 bps round-trip cost of a small
trade:

- **Core ($890):** bought on the first bar and held to the end, harvesting
  the window's drift — the only robust positive expectancy in the data.
- **Scalp slice ($102):** buys on 1-minute momentum (the bar closed up
  ≥ 3 bps, or closed in the top 10% of its own high–low range) and sells on
  the first of +80 bps take profit, −25 bps stop, a 10 bps trailing stop,
  or 30 bars held. The 10 bps trail keeps the cycle rate high while letting
  winners run a little further, so the slice clears 29+ trades in every
  240-bar block of the dev window (the race bar is 20). The slice is $102 rather than $100 because a $100 slice
  is worth ~$99.92 the moment it fills, so its sells would be rejected
  under the $100 minimum notional. When the slice's free cash erodes under
  $100, the bot sells a $110 chunk of the core to refill it, so the slice
  can never starve.

Local grade on the frozen dev window: **net PnL +$10.54, 236 trades, max
drawdown 3.81%, 0 rejected orders** — every 240-bar block clears 29+
trades, and two executions reproduce byte for byte.

Deterministic: a pure function of the bars seen so far (integer signal
math, integer micro-USDC amounts), no network, no clock, no files outside
the repo.

## Run it

Grade locally against the competition kit (from the kit directory):

```sh
node cli/makefun.mjs grade-local --kit . --bot <this directory> --driver process
```

The bot itself runs as `python3 -P -s main.py` (Python 3.13, standard
library only plus the vendored SDK in `vendor/`).

---

Built for the [make.fun](https://make.fun?ref=raju-pramana) bounty
[btc-race-4h-20261201-1000](https://make.fun/bounty/btc-race-4h-20261201-1000) by @raju-pramana.
