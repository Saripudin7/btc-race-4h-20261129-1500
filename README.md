# cbBTC Trend Scalper — btc-race-4h-20261129-1500

[![make.fun · btc-race-4h-20261129-1500](https://make.fun/badge/btc-race-4h-20261129-1500.svg)](https://make.fun/bounty/btc-race-4h-20261129-1500?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261129-1500)
[![rank](https://make.fun/badge/btc-race-4h-20261129-1500/Saripudin7/btc-race-4h-20261129-1500/rank.svg)](https://make.fun/bounty/btc-race-4h-20261129-1500/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261129-1500)
[![reward](https://make.fun/badge/btc-race-4h-20261129-1500/Saripudin7/btc-race-4h-20261129-1500/reward.svg)](https://make.fun/bounty/btc-race-4h-20261129-1500?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261129-1500)

A trend-following bot that trades Coinbase Wrapped BTC (cbBTC) against
USDC on 1-minute bars with $1,000 of paper money, for the
[make.fun BTC scalp race](https://make.fun/bounty/btc-race-4h-20261129-1500).

## Strategy

Dual-EMA crossover trend following, tuned on the published 24h dev window:

- **Entry:** fast EMA(6) crosses above slow EMA(15) on the 1-minute
  close. Long only, no shorts, no leverage.
- **Volatility sizing:** each entry risks 50% of equity, scaled by
  `4 / ATR(14)` in bps (clamped 0.6x–1.4x) — smaller when the market
  is choppy, larger when it is calm. Every buy is at least $100.
- **Exits:** half the position is sold at +100 bps from the average
  entry; the rest rides to +150 bps, a 2× ATR trailing stop below the
  peak close, or a −100 bps hard stop. There is deliberately **no**
  exit on the cross back — 1-minute EMA crosses whipsaw, so winners
  are given room to run.

## Files

- `main.py` — the bot (Python 3 stdlib only, speaks
  `agent-fun/bars-replay/v1` over stdin/stdout).
- `vendor/makefun_bars.py` — the kit's Python SDK shim, copied
  byte-for-byte from the competition kit.
- `LICENSE` — MIT.

## Dev-window result (local grade, `grade-local --driver process`)

- Net PnL: **+$4.44 USDC** on the 1,440-bar dev window (passes the dev gate)
- Trades: 33 filled orders (8 round trips), win rate 37.5%
- Max drawdown: 0.82% — well under the 25% guardrail
- Net PnL at 2x fees: still +$1.05 USDC
- Determinism: two runs reproduce byte-for-byte (`l1.reproduced: true`)

## Run locally

```sh
node cli/makefun.mjs grade-local --kit <kit-dir> --bot . --driver process
```
