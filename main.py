"""Slow trend-following long-only bot for the make.fun BTC race.

Strategy (from first principles, no fitted magic):
  * One asset, CBBTC, 1-minute bars. We ride multi-hour trends and sit out
    chop: every round trip costs ~26 bps, and 1-minute noise is ~7 bps, so
    fast signals just pay the spread. A slow EMA pair (60/180 bars) only
    turns over on a real regime change.
  * Enter (flat only): fast EMA above slow EMA by >= 10 bps, close above
    the fast EMA, and the gap has held for the last 5 bars (confirmation
    kills noise crosses). Buy with all cash.
  * Exit (holding only): fast EMA crosses back below slow EMA, or the close
    falls 2% below the peak since entry (trailing stop). Sell the whole
    position. After an exit, wait 30 bars before any fresh entry, so a
    stop-out is not chased straight back into the same move.
  * Deterministic: pure function of the closes seen; no clock, no network,
    no randomness, no files. Seed from hello is accepted and unused because
    the strategy needs no randomness at all.

Wire protocol: agent-fun/bars-replay/v1 via the vendored kit shim
(vendor/makefun_bars.py, byte-for-byte copy of the kit SDK). The harness
sends one hello, then one batch per bar; we answer every batch with exactly
one reply echoing its seq. Orders decided on a batch fill at the next bar's
open, so every signal is evaluated on closes already seen.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars  # noqa: E402

SYMBOL = "CBBTC"

# --- strategy parameters (centre of a broad, flat plateau on the dev window;
# neighbouring values all behave alike, so these are not a knife-edge fit) ---
FAST_N = 60          # fast EMA length, in 1-minute bars
SLOW_N = 180         # slow EMA length, in 1-minute bars
GAP_BPS = 10         # fast EMA must clear slow EMA by this much (basis points)
CONFIRM_BARS = 5     # the gap must have held for this many bars before entry
TRAIL_BPS = 200      # trailing stop: exit if close falls this far below peak
COOLDOWN_BARS = 30   # bars to wait after an exit before a fresh entry
MAX_SLIPPAGE_BPS = 200  # cap on fill vs latest close; 1-min moves are ~7 bps


class TrendBot:
    """EMA trend state, updated once per bar that carries a close."""

    def __init__(self):
        self.closes = []          # raw integer closes, oldest first
        self.fast_ema = None      # float EMA of closes, fast
        self.slow_ema = None      # float EMA of closes, slow
        self.gap_ok_run = 0       # consecutive bars with gap >= GAP_BPS
        self.peak = None          # highest close since the current entry
        self.was_holding = False
        self.cooldown_until = -1  # bar index before which re-entry is barred

    def _update_ema(self, close):
        if self.fast_ema is None:
            self.fast_ema = float(close)
            self.slow_ema = float(close)
        else:
            kf = 2.0 / (FAST_N + 1)
            ks = 2.0 / (SLOW_N + 1)
            self.fast_ema += kf * (close - self.fast_ema)
            self.slow_ema += ks * (close - self.slow_ema)

    def on_bar(self, close):
        """Fold one bar's close in; returns the close as a float."""
        self.closes.append(close)
        self._update_ema(close)
        if self.fast_ema is not None and self.slow_ema > 0:
            gap_bps = (self.fast_ema / self.slow_ema - 1.0) * 10000.0
        else:
            gap_bps = 0.0
        if gap_bps >= GAP_BPS:
            self.gap_ok_run += 1
        else:
            self.gap_ok_run = 0
        return float(close)


def on_batch(state, batch):
    """Decide the orders for this batch (at most one: we hold one position)."""
    bot = state.bot
    holding = state.positions.get(SYMBOL)
    qty = holding.qty if holding is not None else 0

    bar = state.latest.get(SYMBOL)
    if bar is None:
        # No bar for our symbol in this batch: nothing new to decide on.
        return []
    close = int(bar["c"])
    close_f = bot.on_bar(close)

    # Track the peak only while holding; (re)seed it on the first bar after
    # a buy fill lands, which is when the position first shows up.
    if qty > 0:
        if not bot.was_holding:
            bot.peak = close_f
        elif bot.peak is not None and close_f > bot.peak:
            bot.peak = close_f
    else:
        bot.peak = None
    bot.was_holding = qty > 0

    if state.warming_up:
        # Warm-up bars build history only; orders on them are rejected.
        return []

    if qty == 0:
        # Flat: enter only on a confirmed uptrend with enough history, and
        # not inside the cooldown after an exit (avoids whipsaw re-entry
        # straight into the move that just stopped us out).
        if len(bot.closes) < SLOW_N:
            return []
        if len(bot.closes) <= bot.cooldown_until:
            return []
        if bot.fast_ema is None or bot.slow_ema is None:
            return []
        if close_f <= bot.fast_ema:
            return []
        if bot.gap_ok_run < CONFIRM_BARS:
            return []
        cash = state.cash
        if cash <= 0:
            return []
        room = state.weight_room(SYMBOL)
        spend = cash if cash < room else room
        if spend < 1_000_000:  # min notional is 1 USDC = 1,000,000 units
            return []
        return [{
            "side": "buy",
            "symbol": SYMBOL,
            "notional_quote_units": spend,
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }]

    # Holding: exit on trend reversal or on the trailing stop.
    cross_down = (
        bot.fast_ema is not None
        and bot.slow_ema is not None
        and bot.fast_ema < bot.slow_ema
    )
    trail_hit = (
        bot.peak is not None
        and close_f < bot.peak * (1.0 - TRAIL_BPS / 10000.0)
    )
    if cross_down or trail_hit:
        # Arm the re-entry cooldown from the bar this exit is decided on.
        bot.cooldown_until = len(bot.closes) + COOLDOWN_BARS
        return [{
            "side": "sell",
            "symbol": SYMBOL,
            "qty": qty,
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }]
    return []


def on_hello(state):
    # One bot instance per run; the seed is accepted for determinism but the
    # strategy itself needs no randomness, so it stays unused.
    state.bot = TrendBot()


if __name__ == "__main__":
    makefun_bars.run(on_batch, on_hello=on_hello)
