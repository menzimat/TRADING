"""MACD calculation on the selected chart timeframe."""
from __future__ import annotations

import pandas as pd

from .ema import ema_series


def calculate_macd(
    bars: pd.DataFrame,
    *,
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
) -> pd.DataFrame:
    """Return MACD, signal, and histogram for the supplied candle interval.

    Call separately for 10-second, 1-minute, and 5-minute OHLCV frames.
    The periods count candles, not seconds or minutes.
    """
    if min(fast, slow, signal) < 1 or fast >= slow:
        raise ValueError("Require 1 <= fast < slow and signal >= 1")
    cols = {str(c).lower(): c for c in bars.columns}
    if "close" not in cols:
        raise ValueError("bars must contain close")
    close = pd.to_numeric(bars[cols["close"]], errors="coerce").astype(float)

    fast_ema = ema_series(close, fast)
    slow_ema = ema_series(close, slow)
    line = fast_ema - slow_ema
    signal_line = ema_series(line, signal)
    hist = line - signal_line

    return pd.DataFrame(
        {"macd": line, "signal": signal_line, "histogram": hist},
        index=bars.index,
    )
