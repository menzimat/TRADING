# TRADING application: indicator calculation modules

This package is a standalone calculation layer intended to be copied into:

    trading_app/charts/indicators/

It does not change Schwab subscriptions, order handling, scanner logic, or the
existing Tkinter/Finplot window lifecycle.

## Dependencies

    pip install pandas numpy

Finplot is only needed if using `finplot_adapter.py` (the application already
has it installed).

## Input conventions

- One ticker and one interval per intraday DataFrame.
- DatetimeIndex (timezone-aware preferred).
- OHLCV columns: open, high, low, close, volume. Column case is normalized.
- `daily_history` contains completed daily bars with a close column, or a
  Series of daily closes indexed by date.
- Provide 250-300 prior completed sessions for EMA200.
- Supported chart intervals are 10 seconds, 1 minute, and 5 minutes. The
  calculation functions are interval-agnostic: run them on the selected bars.

## Basic use

    from trading_app.charts.indicators import build_indicator_bundle

    bundle = build_indicator_bundle(
        intraday_bars=bars_10s,       # or bars_1m / bars_5m
        daily_history=completed_daily_bars,
    )

    # bundle.candles: normalized OHLCV
    # bundle.volume: open, close, volume for Finplot volume_ocv
    # bundle.overlays: ema20, ema50, ema200, vwap (+ optional LULD bands)
    # bundle.macd: macd, signal, histogram

For exact VWAP, maintain a SessionVWAP instance per ticker and feed each
eligible execution exactly once:

    from trading_app.charts.indicators import SessionVWAP

    vwap = SessionVWAP()
    value = vwap.update_trade(price, size, trade_timestamp)

Then pass a Series indexed by candle timestamp as `vwap_series` to
build_indicator_bundle. Do not also include those same trades through the
bar-based VWAP path.

For a chart interval change, pass that interval's own OHLCV frame to the
bundle builder. MACD is calculated in candle units, so 12/26/9 means 12, 26,
and 9 bars at the selected interval.

## Daily EMA semantics

EMA20/50/200 are calculated from daily closes, not intraday candle counts.
Prior completed daily closes establish the base. By default,
`developing_daily_ema=True` projects today's EMA from the previous completed
daily EMA and the latest intraday close. This produces a provisional daily EMA
line that moves during the current session. Set it to False to show the last
completed daily EMA as a flat level throughout the session.

Do not include today's partial daily bar in `daily_history` when using the
developing mode; that would double-count today's price.

## VWAP semantics

VWAP resets by calendar date by default. That combines premarket and regular
hours into one session if both are present. If the strategy requires regular
session-only VWAP, filter the bars/trades to regular hours or provide explicit
session keys / call `SessionVWAP.reset()` at the session boundary. Prior-day
closing prices are not part of VWAP.

Trade-based VWAP is exact for the trade observations received. Bar-based VWAP
uses typical price `(high + low + close) / 3` and is an approximation.

## LULD safety / correctness

`LULDCalculator` supports:
- a rolling five-minute eligible-trade reference-price estimate;
- an explicitly supplied band percentage (or a callable tier policy);
- prior close as an indicative fallback before eligible current-session trades;
- official upper/lower bands supplied by a provider.

It does NOT independently implement every LULD Plan exception, security tier,
price rounding, update cadence, or SIP dissemination rule. The arithmetic
rolling mean and calculated bands are indicative only. Do not label them
"official" or use them to make order/risk decisions. For official levels,
supply the actual upper/lower bands from a qualified SIP/exchange data feed.
Prior-day close is not the official LULD reference price.

Example:

    from trading_app.charts.indicators import LULDCalculator

    luld = LULDCalculator(
        band_pct=0.05,       # example only; select correct tier/rule externally
        prior_close=previous_daily_close,
    )
    luld.update_trade(last_price, trade_time, eligible=True)
    snapshot = luld.snapshot(now)

    # snapshot.upper_band / lower_band are indicative unless official values
    # were passed to snapshot(official_upper=..., official_lower=...).

## Finplot integration

`finplot_adapter.py` is optional. Create the three synchronized axes in the
existing chart window, call `create_finplot_items(...)` once, then call
`update_finplot_items(...)` with each newly built bundle. Call updates from the
GUI thread (e.g. the application's existing Finplot timer callback), not
directly from a Schwab websocket callback.

The adapter follows Finplot's `update_data(..., gfx=False)` then `update_gfx()`
pattern. Validate the exact column expectations against the Finplot version
installed in the project before wiring it into the production chart.

## Current application chart integration

When a symbol is selected, the chart manager requests daily history and the
current trading session's one-minute history asynchronously through the
application's authenticated Schwab client. EMA20/50/200 use completed daily
closes as their seed and the available extended-hours minute closes for the
developing session. A single EMA toolbar toggle controls the three overlays.
New quote updates revise the latest developing EMA points. The histories are
cached per symbol and trading session, so the three interval windows share one
pair of API requests.

VWAP is plotted from observed chart bars and cumulative quote-volume changes.
It is approximate and may omit activity from before the chart opened; it is
not exact trade VWAP. LULD lines need eligible transaction data and a tier
policy or official provider bands. The current quote flow does not provide
those inputs, so those overlays remain unwired. MACD remains a separate
pane/window integration task.

## Operational notes

- Keep one indicator state per ticker; keep interval-specific candle frames.
- Do not create duplicate Schwab subscriptions for each chart interval.
- Deduplicate trades before feeding VWAP/LULD.
- Preserve exchange timestamps and timezone information.
- Do not calculate volume from quote sizes.
- For out-of-order trade corrections/cancels, amend/rebuild the affected bar
  and recompute the affected indicator window.
