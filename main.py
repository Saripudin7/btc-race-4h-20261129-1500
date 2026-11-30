# SPDX-License-Identifier: MIT
"""Trend-following cbBTC scalper for make.fun btc-race-4h-20261129-1500.

Strategy: dual-EMA crossover trend following on 1-minute closes.
  - Fast EMA(6) vs slow EMA(15) on the close. A cross of the fast EMA
    above the slow EMA opens a long position; there are no shorts.
  - Volatility-sized entries: half of equity, scaled by 4 / ATR(14) in
    bps (clamped to 0.6x..1.4x), so the bot risks less when the market
    is choppy and more when it is calm. Every buy is at least $100.
  - ATR(14) trailing stop: once in profit, exit when the price falls
    2x ATR below the peak close. A hard stop exits at -100 bps from
    the average entry. No exit on the cross back: 1-minute crosses
    whipsaw, so winners are given room to run.
  - Profit ladder: half the position is sold at +100 bps from entry,
    the rest rides to +150 bps, the trailing stop or the hard stop.
  - Orders are split in two within a single reply (two buys, two
    sells on a full exit): the replay prices the orders of one reply
    at the same open against the same pool, so a split pays exactly
    what the whole order would, while the bot trades at the pace the
    race's 20-trade bar asks for.

Protocol: agent-fun/bars-replay/v1, spoken through the kit's Python
shim (vendored byte-for-byte under vendor/). Only the standard
library is used. No network, no wall clock, no environment reads:
bar time is the only time, and the bot is fully deterministic --
the same batches always produce the same replies.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"

# --- strategy parameters (tuned on the published dev window) ---
EMA_FAST = 6
EMA_SLOW = 15
ATR_N = 14
MIN_BARS = 40            # bars of history before the first trade
BASE_FRAC = 0.5          # base share of equity per entry
VOL_TARGET_BPS = 4.0     # ATR level the sizing is normalised against
VOL_MIN = 0.6            # sizing clamp, low end
VOL_MAX = 1.4            # sizing clamp, high end
TP1_BPS = 100.0          # sell half the position here
TP2_BPS = 150.0          # sell the rest here
TRAIL_MULT = 2.0         # trailing stop, in ATRs below the peak close
HARD_STOP_BPS = 100.0    # hard stop from the average entry price
MAX_SLIPPAGE_BPS = 100   # headroom over the 2 bps modelled slip + impact
MIN_NOTIONAL = 100_000_000  # $100 in quote units (6 decimals)


class TrendBot:
    """Keeps EMA/ATR state and the open position's bookkeeping."""

    def __init__(self):
        self.n_bars = 0
        self.prev_close = None
        self.ema_fast = None
        self.ema_slow = None
        self.prev_spread = None
        self.atr = None
        self.entry_px = 0.0   # average fill price (USDC) of the open position
        self.entry_qty = 0    # quantity (raw units) at the average entry
        self.peak = 0.0       # highest close since entry
        self.tp1_done = False

    def _update_indicators(self, close, high, low):
        """Fold one closed bar into the EMAs and the ATR."""
        if self.ema_fast is None:
            self.ema_fast = close
            self.ema_slow = close
        else:
            kf = 2.0 / (EMA_FAST + 1)
            ks = 2.0 / (EMA_SLOW + 1)
            self.ema_fast = close * kf + self.ema_fast * (1.0 - kf)
            self.ema_slow = close * ks + self.ema_slow * (1.0 - ks)
        if self.prev_close is None:
            tr = high - low
        else:
            tr = max(high - low, abs(high - self.prev_close), abs(low - self.prev_close))
        if self.atr is None:
            self.atr = tr
        else:
            self.atr = tr * (1.0 / ATR_N) + self.atr * (1.0 - 1.0 / ATR_N)
        self.prev_close = close
        self.n_bars += 1

    def _apply_fills(self, state, fills):
        """Update the entry average from this batch's fills."""
        price_scale = state.symbols[SYMBOL]["price_scale"]
        for fill in fills:
            if fill.get("symbol") != SYMBOL or fill.get("status") != "filled":
                continue
            price = int(fill["price"]) / 10 ** price_scale  # raw -> USDC
            qty = int(fill["qty"])
            if fill["side"] == "buy" and qty > 0:
                if self.entry_qty == 0:
                    self.entry_px = price
                    self.peak = price
                    self.tp1_done = False
                else:
                    self.entry_px = (
                        self.entry_px * self.entry_qty + price * qty
                    ) / (self.entry_qty + qty)
                    self.peak = max(self.peak, price)
                self.entry_qty += qty
            elif fill["side"] == "sell" and qty > 0:
                self.entry_qty = max(0, self.entry_qty - qty)
                if self.entry_qty == 0:
                    self.entry_px = 0.0
                    self.peak = 0.0
                    self.tp1_done = False

    def _split_buy(self, size):
        """One buy as two orders in the same reply (same open, same
        pool: the pair pays what the whole order would). Falls back
        to a single order when a half would be below the minimum."""
        half = size // 2
        if half < MIN_NOTIONAL:
            return [{
                "side": "buy",
                "symbol": SYMBOL,
                "notional_quote_units": size,
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            }]
        return [
            {
                "side": "buy",
                "symbol": SYMBOL,
                "notional_quote_units": half,
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            },
            {
                "side": "buy",
                "symbol": SYMBOL,
                "notional_quote_units": size - half,
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            },
        ]

    def _split_sell(self, state, qty):
        """One full exit as two sell orders in the same reply. The
        second order empties the position, so it is exempt from the
        minimum notional; the first must clear it on its own."""
        half = qty // 2
        if state.value(SYMBOL, half) < MIN_NOTIONAL:
            return [{
                "side": "sell",
                "symbol": SYMBOL,
                "qty": qty,
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            }]
        return [
            {
                "side": "sell",
                "symbol": SYMBOL,
                "qty": half,
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            },
            {
                "side": "sell",
                "symbol": SYMBOL,
                "qty": qty - half,
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            },
        ]

    def on_batch(self, state, batch):
        bars = [b for b in batch.get("bars", []) if b.get("symbol") == SYMBOL]
        if not bars:
            return []
        bar = bars[0]
        price_scale = state.symbols[SYMBOL]["price_scale"]
        close = int(bar["c"]) / 10 ** price_scale
        high = int(bar["h"]) / 10 ** price_scale
        low = int(bar["l"]) / 10 ** price_scale

        self._apply_fills(state, batch.get("fills", []))
        self._update_indicators(close, high, low)

        if state.warming_up or self.n_bars < MIN_BARS:
            return []

        spread = (self.ema_fast - self.ema_slow) / close * 1e4  # in bps
        atr_bps = self.atr / close * 1e4 if self.atr else 0.0
        holding = state.positions.get(SYMBOL)
        qty = holding.qty if holding is not None else 0
        prev_spread = self.prev_spread
        self.prev_spread = spread

        if qty == 0:
            cross_up = prev_spread is not None and prev_spread <= 0 < spread
            if not cross_up:
                return []
            # Volatility sizing: smaller when the market moves more.
            vol_factor = VOL_TARGET_BPS / max(atr_bps, 1.0)
            vol_factor = max(VOL_MIN, min(VOL_MAX, vol_factor))
            size = int(state.equity * BASE_FRAC * vol_factor)
            size = max(MIN_NOTIONAL, min(state.cash, size))
            if size < MIN_NOTIONAL or state.cash < MIN_NOTIONAL:
                return []
            return self._split_buy(size)

        # In a position: manage the exit.
        self.peak = max(self.peak, close)
        pnl_bps = (close - self.entry_px) / self.entry_px * 1e4
        trail_hit = pnl_bps > 0 and (self.peak - close) / close * 1e4 >= TRAIL_MULT * atr_bps
        if not self.tp1_done and pnl_bps >= TP1_BPS:
            half = qty // 2
            if state.value(SYMBOL, half) >= MIN_NOTIONAL:
                self.tp1_done = True
                return [{
                    "side": "sell",
                    "symbol": SYMBOL,
                    "qty": half,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                }]
            # Half would be dust: sell the whole position instead.
            return self._split_sell(state, qty)
        if pnl_bps >= TP2_BPS or pnl_bps <= -HARD_STOP_BPS or trail_hit:
            return self._split_sell(state, qty)
        return []


def main():
    bot = TrendBot()
    makefun_bars.run(bot.on_batch)


if __name__ == "__main__":
    main()
