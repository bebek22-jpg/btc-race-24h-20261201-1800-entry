# BTC Race 24h — slow trend-following long-only bot

Trades CBBTC/USDC on 1-minute bars, starting from $1,000 USDC, long only.

## Strategy

1-minute noise is ~7 bps and a round trip costs ~26 bps (4 bps fee + 2 bps
slippage + price impact), so fast signals just pay the spread. This bot only
trades multi-hour regime changes:

- **Enter** (flat only): fast EMA (60 bars) above slow EMA (180 bars) by
  ≥ 10 bps, close above the fast EMA, and the gap held for the last 5 bars.
  Buy with all cash.
- **Exit** (holding only): fast EMA crosses back below slow EMA, or the
  close falls 2% below the peak since entry (trailing stop). Sell all.
- At most one position, at most one order per batch reply.

Parameters sit in the centre of a broad plateau on the dev window
(neighbouring EMA lengths 48–72 / 144–216 all score alike), so they are not
a knife-edge fit to one day. The bot is deterministic: a pure function of
the closes seen, no clock, no network, no randomness.

## Files

- `main.py` — the bot (Python 3.13, stdlib only + vendored shim).
- `vendor/makefun_bars.py` — byte-for-byte copy of the kit's
  `sdk/makefun_bars.py` (agent-fun/bars-replay/v1 shim).

## Local grade

From the kit directory:

```
node cli/makefun.mjs grade-local --kit . --bot <this repo> --driver process
```
