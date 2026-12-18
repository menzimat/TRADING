"""Example wiring; adapt names to the application's existing data handlers."""
import pandas as pd
from trading_app.charts.indicators import (
    SessionVWAP, LULDCalculator, build_indicator_bundle
)

# bars is one ticker's selected interval (10s, 1m, or 5m)
# daily is completed daily OHLCV history, including at least 250 prior sessions.
vwap_state = SessionVWAP()
luld_state = LULDCalculator(
    band_pct=0.05,  # illustrative only; obtain the applicable LULD tier/rate
    prior_close=float(daily["close"].iloc[-1]),
)

# In the Schwab trade-event handler, after deduplication:
# vwap_state.update_trade(price, size, trade_timestamp)
# luld_state.update_trade(price, trade_timestamp, eligible=True)
#
# In the GUI timer callback, construct a vwap Series aligned to candle times
# from your per-candle trade accumulator and pass it as vwap_series.
bundle = build_indicator_bundle(
    intraday_bars=bars,
    daily_history=daily,
    # vwap_series=exact_vwap_by_candle,
)
