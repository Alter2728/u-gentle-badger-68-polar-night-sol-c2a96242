"""Polar Night SOL Hourly Sprint -- defensive momentum bot (bars-replay/v1).

Fresh strategy written for this entry. Paper trading only; stdlib only.

Idea, in plain terms:
  * Start with a modest sleeve in the liquid majors (SOL / WETH / JITOSOL)
    so the bot is never sitting in cash while it gathers its first history,
    but keep a large cash buffer in case the window opens by falling.
  * Every twelve hourly bars, rank the whole universe by a blend of 8-bar and
    24-bar momentum, penalised by hourly volatility, and require price to
    sit above its 18-bar exponential average. Only the top three names
    with a genuinely positive score earn a target weight (~21% each,
    inside the 25% per-symbol cap); if nothing qualifies, fall back to a
    half-size majors sleeve, or to cash when even the majors are falling
    hard. Beating buy-and-hold in a 3-day window is mostly about not
    riding the losers all the way down, so the cash option matters.
  * Between rebalances, protect each position: a hard stop at -5.5% versus
    cost, and a trailing exit when a position that was up more than 2%
    gives back 4.5% from its peak close. Stopped names cool down for
    several bars before they can be bought again.
  * Sells always go out alone; the buys they fund are sent on the next
    bar, once the proceeds are actually in cash (the harness never lets a
    sell fund a buy in the same reply). Rebalances only trade when the
    drift from target is material, so fees (10 bps + 5 bps slippage)
    stay small; late in the window the drift threshold tightens if the
    bot still owes trades toward the 8-trade guardrail.

Deterministic: no clock, no environment, no randomness -- the two graded
runs produce byte-identical action logs.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

MAJORS = ("SOL", "WETH", "JITOSOL")
STARTER_WEIGHT = 0.20          # each major at the open; 60% invested, 40% cash
TARGET_WEIGHT = 0.21           # each of the top-3 momentum names
FALLBACK_WEIGHT = 0.10         # half-size majors sleeve when nothing qualifies
REBALANCE_EVERY = 12            # hourly bars between momentum re-ranks
FIRST_REBALANCE = 12           # tradable bars of history before the first re-rank
DRIFT_BAND = 0.04              # only trade drift larger than 4% of equity
LATE_DRIFT_BAND = 0.006        # tighter band late, if trades are still owed
MIN_SCORE = 0.001              # momentum score must clear +0.1% to qualify
HARD_STOP = -0.055             # sell a position down 5.5% versus its cost
TRAIL_ARM = 0.02               # trailing exit arms once up 2% versus cost
TRAIL_DROP = 0.045             # ... and fires 4.5% below the peak close
STOP_COOLDOWN = 10             # bars a hard-stopped name stays benched
TRAIL_COOLDOWN = 6             # bars a trailing-exited name stays benched
SLIPPAGE_BPS = 500             # generous versus modelled impact, still a guard
CASH_RESERVE = 0.01            # keep 1% of equity unspent as a fee buffer

closes = {}        # symbol -> [close or None, ...] one entry per batch
peaks = {}         # symbol -> highest close seen while holding it
cooldown_until = {}  # symbol -> tradable seq when it may be bought again
pending_buys = None  # desired weights to buy on the next bar (after sells fill)
started = False
orders_sent = 0


def _ret(hist, bars):
    """Return over the last `bars` closes, or None without enough history."""
    if len(hist) <= bars:
        return None
    now, then = hist[-1], hist[-1 - bars]
    if now is None or then is None or then <= 0:
        return None
    return now / then - 1.0


def _hourly_vol(hist, bars=24):
    """Stdev of hourly log returns over the recent window (0 if too short)."""
    window = [c for c in hist[-(bars + 1):] if c]
    if len(window) < 6:
        return 0.0
    rets = [math.log(window[i] / window[i - 1]) for i in range(1, len(window))]
    mean = sum(rets) / len(rets)
    return math.sqrt(sum((r - mean) ** 2 for r in rets) / len(rets))


def _ema(hist, span=18):
    values = [c for c in hist if c]
    if not values:
        return None
    k = 2.0 / (span + 1)
    ema = float(values[0])
    for v in values[1:]:
        ema += k * (v - ema)
    return ema


def _score(symbol):
    """Blended momentum minus a volatility penalty; None if unrankable."""
    hist = closes.get(symbol, [])
    fast = _ret(hist, 8)
    slow = _ret(hist, 24)
    if slow is None:
        slow = _ret(hist, 12)
    if fast is None or slow is None:
        return None
    return 0.55 * fast + 0.45 * slow - 0.35 * _hourly_vol(hist)


def _desired_weights(state, tradable_seq):
    """Target weight per symbol from the current momentum ranking."""
    ranked = []
    for symbol in state.symbols:
        if tradable_seq < cooldown_until.get(symbol, -1):
            continue
        score = _score(symbol)
        if score is None:
            continue
        hist = closes[symbol]
        ema = _ema(hist)
        above_trend = ema is not None and hist[-1] is not None and hist[-1] > ema
        ranked.append((score, symbol, above_trend))
    ranked.sort(key=lambda item: (-item[0], item[1]))

    winners = [s for score, s, up in ranked if score > MIN_SCORE and up][:3]
    if winners:
        return {s: TARGET_WEIGHT for s in winners}

    # Nothing is trending up: hold a half-size majors sleeve unless even
    # the majors are in a clear slide, in which case cash beats holding.
    major_scores = [sc for sc, s, _ in ranked if s in MAJORS]
    if major_scores and sum(major_scores) / len(major_scores) > -0.02:
        return {s: FALLBACK_WEIGHT for s in MAJORS if s in state.symbols
                and tradable_seq >= cooldown_until.get(s, -1)}
    return {}


def _position_value(state, symbol):
    held = state.positions.get(symbol)
    return state.value(symbol, held.qty) if held else 0


def _sell_orders(state, desired, band):
    """Sell whole exits and material overweights; returns (orders, sold_any)."""
    orders = []
    for symbol in sorted(state.positions):
        held = state.positions[symbol]
        value = _position_value(state, symbol)
        target = desired.get(symbol, 0.0) * state.equity
        excess = value - target
        if excess <= band * state.equity or value <= 0:
            continue
        if target <= 0:
            qty = held.qty
        else:
            qty = min(held.qty, held.qty * int(excess) // value)
        if qty > 0:
            orders.append({"side": "sell", "symbol": symbol, "qty": qty,
                           "max_slippage_bps": SLIPPAGE_BPS})
    return orders


def _buy_orders(state, desired, band):
    """Buy material underweights, respecting cash, weight room and min notional."""
    min_notional = int(state.hello["fees"]["min_notional_quote_units"])
    budget = max(0, state.cash - int(CASH_RESERVE * state.equity))
    orders = []
    for symbol in sorted(desired, key=lambda s: (-desired[s], s)):
        if state.close(symbol) is None:
            continue
        target = desired[symbol] * state.equity
        shortfall = target - _position_value(state, symbol)
        if shortfall <= band * state.equity:
            continue
        amount = int(min(shortfall, state.weight_room(symbol), budget))
        if amount < min_notional:
            continue
        orders.append({"side": "buy", "symbol": symbol,
                       "notional_quote_units": amount,
                       "max_slippage_bps": SLIPPAGE_BPS})
        budget -= amount
    return orders


def _protective_sells(state, tradable_seq):
    """Hard-stop / trailing-exit sells for held positions, checked every bar."""
    orders = []
    for symbol in sorted(state.positions):
        held = state.positions[symbol]
        close = state.close(symbol)
        if close is None or held.cost <= 0:
            continue
        peaks[symbol] = max(peaks.get(symbol, close), close)
        pnl = _position_value(state, symbol) / held.cost - 1.0
        # Arm the trailing exit on the best PnL the position ever showed,
        # not the current one: by the time price has fallen TRAIL_DROP from
        # its peak, current PnL may already be back under TRAIL_ARM, and
        # arming on it would let a round-tripped winner slide to the stop.
        peak_pnl = (pnl + 1.0) * peaks[symbol] / close - 1.0
        reason = None
        if pnl <= HARD_STOP:
            reason = STOP_COOLDOWN
        elif peak_pnl >= TRAIL_ARM and close <= peaks[symbol] * (1.0 - TRAIL_DROP):
            reason = TRAIL_COOLDOWN
        if reason is not None:
            orders.append({"side": "sell", "symbol": symbol, "qty": held.qty,
                           "max_slippage_bps": SLIPPAGE_BPS})
            cooldown_until[symbol] = tradable_seq + reason
            peaks.pop(symbol, None)
    return orders


def on_batch(state, batch):
    global pending_buys, started, orders_sent

    for symbol in state.symbols:
        closes.setdefault(symbol, []).append(state.close(symbol))
    for symbol in list(peaks):
        if symbol not in state.positions:
            peaks.pop(symbol, None)

    if state.warming_up:
        return []
    tradable_seq = state.seq - state.warmup_bars

    # Opening sleeve in the majors, on the first bar we may trade.
    if not started:
        started = True
        desired = {s: STARTER_WEIGHT for s in MAJORS if s in state.symbols}
        orders = _buy_orders(state, desired, band=0.0)
        orders_sent += len(orders)
        return orders

    # Buys queued by yesterday's sells go out now that proceeds are cash.
    if pending_buys is not None:
        desired, pending_buys = pending_buys, None
        orders = _buy_orders(state, desired, band=DRIFT_BAND)
        orders_sent += len(orders)
        return orders

    # Risk exits first, on any bar.
    protective = _protective_sells(state, tradable_seq)
    if protective:
        orders_sent += len(protective)
        return protective

    # Scheduled momentum re-rank (and a late, tighter pass if the
    # 8-trade guardrail is still at risk near the end of a 72-bar window).
    late_pass = tradable_seq >= 54 and orders_sent < 8 and tradable_seq % 6 == 0
    if tradable_seq >= FIRST_REBALANCE and (tradable_seq % REBALANCE_EVERY == 0 or late_pass):
        band = LATE_DRIFT_BAND if late_pass else DRIFT_BAND
        desired = _desired_weights(state, tradable_seq)
        sells = _sell_orders(state, desired, band)
        if sells:
            pending_buys = desired
            orders_sent += len(sells)
            return sells
        orders = _buy_orders(state, desired, band)
        orders_sent += len(orders)
        return orders

    return []


if __name__ == "__main__":
    makefun_bars.run(on_batch)
