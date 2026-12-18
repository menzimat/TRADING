"""Session VWAP: exact trade-based accumulator and OHLCV-bar approximation."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Hashable
import pandas as pd

from .data import normalize_ohlcv


@dataclass(frozen=True)
class VWAPState:
    session_key: Hashable | None
    cumulative_volume: float
    cumulative_price_volume: float
    value: float | None
    mode: str | None


class SessionVWAP:
    """Incremental VWAP calculator.

    Use update_trade() for trade-level VWAP. Use update_bar() only when trade
    prints are unavailable. Do not mix the two modes in one instance.

    By default, a calendar-date change starts a new session. If premarket and
    regular trading must have separate VWAPs, pass an explicit session_key
    (or call reset() at the desired session boundary).
    """

    def __init__(self):
        self.reset()

    def reset(self, session_key=None):
        self._session_key = session_key
        self._volume = 0.0
        self._price_volume = 0.0
        self._mode = None

    def _prepare_session(self, timestamp, session_key):
        key = session_key
        if key is None and timestamp is not None:
            ts = pd.Timestamp(timestamp)
            key = ts.date()
        if key is not None:
            if self._session_key is None:
                self._session_key = key
            elif key != self._session_key:
                self.reset(key)

    def _add(self, price, volume, mode):
        price, volume = float(price), float(volume)
        if volume < 0:
            raise ValueError("Volume cannot be negative")
        if volume == 0:
            return self.value
        if self._mode is not None and self._mode != mode:
            raise RuntimeError("Do not mix trade-level and bar-level VWAP inputs")
        self._mode = mode
        self._price_volume += price * volume
        self._volume += volume
        return self.value

    @property
    def value(self):
        return self._price_volume / self._volume if self._volume else None

    @property
    def state(self):
        return VWAPState(self._session_key, self._volume,
                         self._price_volume, self.value, self._mode)

    def update_trade(self, price, size, timestamp, *, session_key=None):
        self._prepare_session(timestamp, session_key)
        return self._add(price, size, "trade")

    def update_bar(self, high, low, close, volume, timestamp, *, session_key=None):
        self._prepare_session(timestamp, session_key)
        typical_price = (float(high) + float(low) + float(close)) / 3.0
        return self._add(typical_price, volume, "bar")


def calculate_vwap_from_bars(bars: pd.DataFrame, *, session_keys=None) -> pd.Series:
    """Calculate approximate VWAP from OHLCV bars, resetting per session date.

    Typical price = (high + low + close) / 3. For exact VWAP, feed individual
    eligible trades into SessionVWAP instead.
    """
    df = normalize_ohlcv(bars)
    typical = (df["high"] + df["low"] + df["close"]) / 3.0
    pv = typical * df["volume"]

    if session_keys is None:
        keys = pd.Series(df.index.date, index=df.index)
    else:
        keys = pd.Series(session_keys, index=df.index)
        if len(keys) != len(df):
            raise ValueError("session_keys length must match bars")

    cum_pv = pv.groupby(keys, sort=False).cumsum()
    cum_vol = df["volume"].groupby(keys, sort=False).cumsum()
    result = cum_pv.div(cum_vol.where(cum_vol != 0))
    result.name = "vwap"
    return result
