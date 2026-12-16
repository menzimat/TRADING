"""Daily EMA calculations and mapping of daily EMA values onto intraday bars."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .data import normalize_daily_closes


def ema_series(values, period: int) -> pd.Series:
    """SMA-seeded EMA.

    The first valid output is at period-1. This avoids seeding a long-term EMA
    with only the first historical close. Supply at least 3x the period of
    daily history for a well-settled 200-day EMA; 250-300 sessions is preferred.
    """
    if period < 1:
        raise ValueError("period must be >= 1")
    s = pd.Series(values, copy=True, dtype="float64")
    out = pd.Series(np.nan, index=s.index, dtype="float64")
    valid = s.dropna()
    if len(valid) < period:
        return out

    alpha = 2.0 / (period + 1.0)
    seed_index = valid.index[period - 1]
    previous = float(valid.iloc[:period].mean())
    out.loc[seed_index] = previous

    for idx, value in valid.iloc[period:].items():
        previous = alpha * float(value) + (1.0 - alpha) * previous
        out.loc[idx] = previous
    return out


def calculate_daily_emas(daily_data, periods=(20, 50, 200)) -> pd.DataFrame:
    """Calculate EMA values from completed daily closes."""
    close = normalize_daily_closes(daily_data)
    result = pd.DataFrame(index=close.index)
    for period in periods:
        result[f"ema{int(period)}"] = ema_series(close, int(period))
    return result


def map_daily_emas_to_intraday(
    intraday_bars: pd.DataFrame,
    daily_data,
    periods=(20, 50, 200),
    *,
    include_developing_session: bool = True,
    session_keys=None,
) -> pd.DataFrame:
    """Map daily EMA levels to each intraday candle.

    Prior completed sessions establish the EMA base. When
    include_developing_session=True, the current session's intraday close is
    treated as a provisional daily close, so the daily EMA moves during the
    session. This does NOT treat every intraday candle as a separate EMA day.

    `daily_data` should contain completed daily bars only. Do not include a
    partial current-day daily bar, or the current session will be counted twice.
    """
    intra = intraday_bars.copy()
    intra.index = pd.to_datetime(intra.index)
    if "close" not in [str(c).lower() for c in intra.columns]:
        raise ValueError("intraday_bars must contain close")
    close_col = next(c for c in intra.columns if str(c).lower() == "close")
    close = pd.to_numeric(intra[close_col], errors="coerce")
    daily_close = normalize_daily_closes(daily_data)

    out = pd.DataFrame(index=intra.index)
    session_dates = (
        pd.Index(intra.index.date)
        if session_keys is None
        else pd.Index(session_keys)
    )
    if len(session_dates) != len(intra):
        raise ValueError("session_keys length must match intraday bars")
    alpha = {int(p): 2.0 / (int(p) + 1.0) for p in periods}

    for session_date in pd.unique(session_dates):
        mask = session_dates == session_date
        positions = np.flatnonzero(mask)
        # Daily index may be timezone-aware; compare normalized date values.
        prior = daily_close[[idx.date() < session_date for idx in daily_close.index]]
        for period in periods:
            period = int(period)
            base_series = ema_series(prior, period)
            base = base_series.dropna()
            prior_ema = float(base.iloc[-1]) if not base.empty else np.nan
            col = f"ema{period}"
            values = np.full(len(positions), np.nan, dtype=float)
            if np.isfinite(prior_ema):
                if include_developing_session:
                    a = alpha[period]
                    for j, pos in enumerate(positions):
                        px = close.iloc[pos]
                        if pd.notna(px):
                            values[j] = a * float(px) + (1.0 - a) * prior_ema
                        else:
                            values[j] = prior_ema
                else:
                    values[:] = prior_ema
            out.loc[intra.index[positions], col] = values

    return out
