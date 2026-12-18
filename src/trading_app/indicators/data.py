"""Input normalization helpers.

All calculation modules use a DatetimeIndex and lowercase OHLCV columns:
open, high, low, close, volume.
"""
from __future__ import annotations

import pandas as pd

_REQUIRED = ("open", "high", "low", "close", "volume")


def normalize_ohlcv(data: pd.DataFrame, *, copy: bool = True) -> pd.DataFrame:
    if not isinstance(data, pd.DataFrame):
        raise TypeError("OHLCV input must be a pandas DataFrame")
    df = data.copy() if copy else data
    df.columns = [str(c).strip().lower() for c in df.columns]

    if not isinstance(df.index, pd.DatetimeIndex):
        time_col = next((c for c in ("datetime", "timestamp", "time", "date")
                         if c in df.columns), None)
        if time_col is None:
            raise ValueError("DataFrame needs a DatetimeIndex or datetime/timestamp column")
        df[time_col] = pd.to_datetime(df[time_col], errors="coerce")
        df = df.set_index(time_col)

    df.index = pd.to_datetime(df.index)
    if df.index.hasnans:
        raise ValueError("DatetimeIndex contains invalid timestamps")
    missing = [c for c in _REQUIRED if c not in df.columns]
    if missing:
        raise ValueError(f"Missing OHLCV columns: {missing}")

    for col in _REQUIRED:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    df = df.dropna(subset=["open", "high", "low", "close", "volume"])
    df = df.sort_index()
    if df.index.has_duplicates:
        # Duplicate candle timestamps should be consolidated, not double-counted.
        df = df.groupby(level=0).agg(
            open=("open", "first"),
            high=("high", "max"),
            low=("low", "min"),
            close=("close", "last"),
            volume=("volume", "sum"),
        )
    return df


def normalize_daily_closes(data: pd.DataFrame | pd.Series) -> pd.Series:
    if isinstance(data, pd.Series):
        close = data.copy()
        close.index = pd.to_datetime(close.index)
        close.name = "close"
    else:
        df = data.copy()
        df.columns = [str(c).strip().lower() for c in df.columns]
        if not isinstance(df.index, pd.DatetimeIndex):
            time_col = next((c for c in ("date", "datetime", "timestamp", "time")
                             if c in df.columns), None)
            if time_col is None:
                raise ValueError("Daily data needs a DatetimeIndex or date column")
            df[time_col] = pd.to_datetime(df[time_col], errors="coerce")
            df = df.set_index(time_col)
        if "close" not in df.columns:
            raise ValueError("Daily data must contain a close column")
        close = pd.to_numeric(df["close"], errors="coerce")
    close = close.dropna().sort_index()
    if close.index.has_duplicates:
        close = close.groupby(level=0).last()
    return close.astype(float)
