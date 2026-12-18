"""LULD reference-price/band helper.

IMPORTANT: This module can calculate an INDICATIVE LULD-style band when given
the applicable percentage. It cannot establish an official SIP band unless
official upper/lower bands are supplied by the market-data provider.

The LULD reference price is based on eligible transactions in the preceding
five-minute window (with rule-defined exceptions and update mechanics). A prior
day close is only a fallback display seed when no current-window reference can
yet be established; it is NOT the official LULD reference price.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Callable
import pandas as pd


@dataclass(frozen=True)
class LULDSnapshot:
    timestamp: pd.Timestamp
    reference_price: float | None
    upper_band: float | None
    lower_band: float | None
    band_pct: float
    source: str
    is_official: bool


class LULDCalculator:
    def __init__(
        self,
        band_pct: float | Callable[[float], float],
        *,
        window_seconds: int = 300,
        prior_close: float | None = None,
        price_increment: float | None = None,
    ):
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        self.band_pct = band_pct
        self.window = pd.Timedelta(seconds=window_seconds)
        self.prior_close = float(prior_close) if prior_close is not None else None
        self.price_increment = price_increment
        self._trades = deque()
        self._last_timestamp = None

    def seed_prior_close(self, close: float | None):
        self.prior_close = float(close) if close is not None else None

    def update_trade(
        self,
        price: float,
        timestamp,
        *,
        eligible: bool = True,
    ):
        ts = pd.Timestamp(timestamp)
        px = float(price)
        if px <= 0:
            raise ValueError("Trade price must be positive")
        if self._last_timestamp is not None and ts < self._last_timestamp:
            raise ValueError("LULDCalculator requires trades in timestamp order")
        self._last_timestamp = ts
        if eligible:
            self._trades.append((ts, px))
        self._prune(ts)

    def _prune(self, now):
        cutoff = pd.Timestamp(now) - self.window
        while self._trades and self._trades[0][0] < cutoff:
            self._trades.popleft()

    def _round_price(self, value):
        if not self.price_increment:
            return float(value)
        increment = Decimal(str(self.price_increment))
        units = (Decimal(str(value)) / increment).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        )
        return float(units * increment)

    def snapshot(
        self,
        timestamp,
        *,
        official_upper: float | None = None,
        official_lower: float | None = None,
        official_reference: float | None = None,
    ) -> LULDSnapshot:
        ts = pd.Timestamp(timestamp)
        self._prune(ts)

        if official_upper is not None and official_lower is not None:
            ref = float(official_reference) if official_reference is not None else None
            pct = float(self.band_pct(ref or self.prior_close or 0)
                        if callable(self.band_pct) else self.band_pct)
            return LULDSnapshot(ts, ref, float(official_upper),
                                float(official_lower), pct, "official_feed", True)

        if self._trades:
            # Simplified rolling arithmetic mean of eligible transaction prices.
            ref = sum(px for _, px in self._trades) / len(self._trades)
            source = "rolling_5m_eligible_trade_mean_indicative"
        else:
            ref = self.prior_close
            source = "prior_close_fallback_indicative" if ref is not None else "unavailable"

        if ref is None:
            return LULDSnapshot(ts, None, None, None, 0.0, source, False)

        pct = float(self.band_pct(ref) if callable(self.band_pct) else self.band_pct)
        if not 0 < pct < 1:
            raise ValueError("band_pct must be a decimal fraction between 0 and 1")
        upper = self._round_price(ref * (1.0 + pct))
        lower = self._round_price(ref * (1.0 - pct))
        return LULDSnapshot(ts, ref, upper, lower, pct, source, False)
