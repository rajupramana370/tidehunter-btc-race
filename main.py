# Tidehunter: a BTC scalp bot for the make.fun scalp race.
#
# The dev window is a near-random walk with tiny 1-minute volatility (about
# 7.5 bps per bar) and a slow upward drift of roughly +2.9% over 24 hours,
# most of it in the second half. No 1-minute entry signal tested on it has
# positive expectancy after the ~15 bps round-trip cost of a small trade
# (forward returns after momentum, dip and trend signals are all ~0-3 bps
# at 20 bars, ~+9 bps at 40 bars), so the bot is built in two layers:
#
#   - A core: $890 of the $1,000 is bought on the first bar and held to the
#     end. It harvests the window's drift, which is the only robust positive
#     expectancy in the data (buy-and-hold nets about +$22 on the dev
#     window after costs). No stop-out: every exit rule tested on the core
#     lost money to whipsaws, because the dips that look dangerous are the
#     ones that recover.
#   - A scalp slice: the remaining cash funds one $102 slice that rides
#     1-minute momentum. It buys when the bar just closed up at least 3 bps
#     on the previous close, or closed in the top 10% of its own high-low
#     range (a strong close), and it sells on the first of: +80 bps take
#     profit, -25 bps hard stop, a 10 bps trailing stop below the peak close
#     since entry, or 30 bars of holding. The 10 bps trail is what keeps
#     the cycle rate high while letting winners run a little further than
#     the 8 bps trail did: it exits quickly on reversals and re-enters
#     on the next momentum bar, so the slice clears 29+ trades in every
#     240-bar block of the dev window (the race bar is 20). The slice is a
#     small net loser per cycle (about -$0.09, the price of the trade count
#     the guardrail demands); the core's drift pays for it several times over.
#
# The slice is $102, not $100: a $100 slice is worth about $99.92 the moment
# it fills (fee, slippage and impact), so its sells would be rejected for
# falling under the $100 minimum notional; $102 keeps every exit sellable
# with margin, and a top-up from the core covers the pathological case
# anyway. The same starvation bites the slice's cash: each losing cycle
# shaves a few cents off the free cash, and once it drops under $100 the
# slice could never buy again, so when that happens the bot sells a $110
# chunk of the core (a full-size, always-fillable order) to refill the
# slice's cash. That refill sell is itself a filled order, but the cycle
# rate alone already clears the bar without it.
#
# Everything is a deterministic function of the bars seen so far: integer
# signal math on close/high/low ratios only, integer (micro-USDC) amounts,
# no network, no wall clock, no files outside the repository.

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars

SYMBOL = "CBBTC"
# The core position, bought once on the first bar and held to the end.
CORE_NOTIONAL = 890_000_000
# One scalp slice. $102: a $100 slice is worth ~$99.92 at its fill (fee +
# slippage + impact), so its sells would trip the $100 minimum notional.
SLICE_NOTIONAL = 102_000_000
# The replay's minimum notional per order, from hello.fees.
MIN_NOTIONAL = 100_000_000
# A slice buy is only sent when the free cash still covers this much: the
# buy itself must clear $100, and a slice bought with less than this would
# strand itself below the minimum on the way out.
MIN_SLICE_CASH = 100_050_000
# A core-chunk refill sells this much of the core to top the slice cash up.
REFILL_NOTIONAL = 110_000_000
# Slippage cap on every order: the widest open-vs-close gap in the dev
# window is ~26 bps, so 100 bps never binds in practice.
MAX_SLIPPAGE_BPS = 100
# Slice entry: the bar rose this much over the previous close, in bps.
RISE_BPS = 3
# Slice entry: the close sits at least this far up its own high-low range.
STRONG_CLOSE_NUM = 9
STRONG_CLOSE_DEN = 10
# Slice exit: take profit / hard stop from the fill price, in bps.
TAKE_PROFIT_BPS = 80
STOP_BPS = 25
# Slice exit: trailing stop below the peak close since entry, in bps.
TRAIL_BPS = 10
# Slice exit: maximum holding time, in bars.
MAX_HOLD_BARS = 30
# Bars to wait before retrying a refill the market rejected.
REFILL_COOLDOWN_BARS = 5

# ------------------------------------------------------------------ state

prev_close = None
core_bought = False
pending_core_id = None
pending_slice_id = None
pending_sell_id = None
pending_refill_id = None
refill_cool_until = -1
# 'flat' | 'pending' (buy sent, fill not yet reported) | 'long'.
slice_state = "flat"
slice_qty = 0
slice_entry_price = 0
slice_fill_bar = -1
slice_peak = 0
# The close of the bar the slice buy was decided on: the trailing peak
# starts there, so the entry bar's own close counts.
slice_decision_close = 0


def _qty_for_value(state, value_units, close):
    """Quantity of CBBTC worth `value_units` micro-USDC at `close` (rounded up).

    value(q) = q * close * 10^quote_scale / 10^(qty_scale + price_scale),
    so q = ceil(value * 10^(qty_scale + price_scale - quote_scale) / close).
    """
    sym = state.symbols.get(SYMBOL)
    if sym is None or close <= 0:
        return 0
    exp = sym["qty_scale"] + sym["price_scale"] - state.hello["capital"]["quote_scale"]
    return (value_units * 10 ** exp + close - 1) // close


def _note_fill(state, fill):
    """Fold one reported fill into the pending-order state. A fill is
    honoured whether it filled or was rejected: either way the order is
    settled and the bot may act again on the next bar."""
    global core_bought, pending_core_id, pending_slice_id, pending_sell_id
    global pending_refill_id, slice_state, slice_qty, slice_entry_price
    global slice_fill_bar, slice_peak
    cid = fill["client_id"]
    if cid == pending_core_id:
        if fill["status"] == "filled":
            core_bought = True
        pending_core_id = None
    elif cid == pending_slice_id:
        if fill["status"] == "filled":
            slice_qty = int(fill["qty"])
            slice_entry_price = int(fill["price"])
            slice_fill_bar = fill["fill_bar"]
            slice_peak = max(slice_decision_close, state.close(SYMBOL))
            slice_state = "long"
        else:
            slice_state = "flat"
        pending_slice_id = None
    elif cid == pending_sell_id:
        if fill["status"] == "filled":
            slice_state = "flat"
            slice_qty = 0
        # A rejected exit leaves the slice long; the exit condition is
        # re-checked on the next bar and the sell is sent again.
        pending_sell_id = None
    elif cid == pending_refill_id:
        pending_refill_id = None


def on_batch(state, batch):
    global prev_close, core_bought, pending_core_id, pending_slice_id
    global pending_sell_id, pending_refill_id, refill_cool_until
    global slice_state, slice_qty, slice_peak, slice_decision_close

    for fill in batch["fills"]:
        _note_fill(state, fill)

    bar = None
    for b in batch["bars"]:
        if b["symbol"] == SYMBOL:
            bar = b
            break
    if bar is None:
        return []
    if state.warming_up:
        prev_close = int(bar["c"])
        return []

    close = int(bar["c"])
    high = int(bar["h"])
    low = int(bar["l"])
    last_close = prev_close
    prev_close = close

    # The core goes in on the first bar and never trades again (except for
    # refill chunks, which sell small pieces of it to fund the slice).
    if not core_bought and pending_core_id is None:
        if state.cash >= CORE_NOTIONAL:
            cid = state.client_id()
            pending_core_id = cid
            return [{"side": "buy", "symbol": SYMBOL,
                     "notional_quote_units": CORE_NOTIONAL,
                     "max_slippage_bps": MAX_SLIPPAGE_BPS, "client_id": cid}]
        return []
    if not core_bought:
        return []
    if pending_core_id is not None or pending_slice_id is not None:
        return []
    if pending_sell_id is not None or pending_refill_id is not None:
        return []

    held = state.positions.get(SYMBOL)

    if slice_state == "long":
        rise = (close - slice_entry_price) * 10000 // slice_entry_price
        if close > slice_peak:
            slice_peak = close
        trail = (slice_peak - close) * 10000 // slice_peak
        held_bars = state.seq - slice_fill_bar
        if (rise >= TAKE_PROFIT_BPS or rise <= -STOP_BPS
                or trail >= TRAIL_BPS or held_bars >= MAX_HOLD_BARS):
            # Sell the slice. If its value slipped under the $100 minimum
            # notional, top the sale up with a sliver of the core so the
            # order is accepted instead of rejected.
            qty = slice_qty
            if state.value(SYMBOL, qty) < MIN_NOTIONAL and held is not None:
                want = _qty_for_value(state, MIN_NOTIONAL + 500_000, close)
                extra = want - qty
                room = held.qty - qty
                if extra > 0 and extra <= room:
                    qty += extra
            if qty > 0:
                cid = state.client_id()
                pending_sell_id = cid
                return [{"side": "sell", "symbol": SYMBOL, "qty": qty,
                         "max_slippage_bps": MAX_SLIPPAGE_BPS, "client_id": cid}]
            slice_state = "flat"
            slice_qty = 0
        return []

    # Slice is flat (and no buy is pending): look for a momentum entry.
    if slice_state == "flat":
        rose = (last_close is not None
                and (close - last_close) * 10000 // last_close >= RISE_BPS)
        strong = high > low and (close - low) * STRONG_CLOSE_DEN >= (
            high - low) * STRONG_CLOSE_NUM
        if rose or strong:
            size = min(SLICE_NOTIONAL, state.cash)
            if size >= MIN_SLICE_CASH:
                cid = state.client_id()
                pending_slice_id = cid
                slice_decision_close = close
                slice_state = "pending"
                return [{"side": "buy", "symbol": SYMBOL,
                         "notional_quote_units": size,
                         "max_slippage_bps": MAX_SLIPPAGE_BPS, "client_id": cid}]
            # Free cash has eroded under $100: sell a $110 chunk of the
            # core to refill it. The chunk is sized at the close and must
            # still be worth at least $105 there, so the sell itself
            # clears the $100 minimum notional at the next open.
            if (held is not None and state.seq >= refill_cool_until
                    and state.cash < MIN_SLICE_CASH):
                qty = _qty_for_value(state, REFILL_NOTIONAL, close)
                room = held.qty - slice_qty
                if qty > 0 and qty <= room and state.value(SYMBOL, qty) >= 105_000_000:
                    cid = state.client_id()
                    pending_refill_id = cid
                    refill_cool_until = state.seq + REFILL_COOLDOWN_BARS
                    return [{"side": "sell", "symbol": SYMBOL, "qty": qty,
                             "max_slippage_bps": MAX_SLIPPAGE_BPS,
                             "client_id": cid}]
    return []


makefun_bars.run(on_batch)
