"""One-call calculation bundle for Finplot."""
from __future__ import annotations

from dataclasses import dataclass
import pandas as pd

from .data import normalize_ohlcv
from .ema import map_daily_emas_to_intraday
from .macd import calculate_macd
from .vwap import calculate_vwap_from_bars


@dataclass
class IndicatorBundle:
    candles: pd.DataFrame
    volume: pd.DataFrame
    overlays: pd.DataFrame
    macd: pd.DataFrame


def build_indicator_bundle(
    intraday_bars: pd.DataFrame,
    daily_history: pd.DataFrame | pd.Series,
    *,
    vwap_series: pd.Series | None = None,
    luld_bands: pd.DataFrame | None = None,
    ema_periods=(20, 50, 200),
    macd_fast=12,
    macd_slow=26,
    macd_signal=9,
    session_keys=None,
    developing_daily_ema=True,
) -> IndicatorBundle:
    """Build calculations for one ticker and one selected intraday interval.

    `intraday_bars` must be OHLCV candles for exactly one ticker/timeframe.
    `daily_history` must contain completed daily closes and should include
    approximately 250-300 prior sessions for a stable EMA200.

    `vwap_series` should be supplied when exact trade-level VWAP is maintained
    by SessionVWAP. If omitted, VWAP is approximated from the intraday OHLCV
    candles using typical price.

    `luld_bands`, when supplied, must have upper_band/lower_band columns and
    timestamps aligned to the intraday candle index. Prefer official SIP bands.
    """
    candles = normalize_ohlcv(intraday_bars)
    volume = candles[["open", "close", "volume"]].copy()

    overlays = map_daily_emas_to_intraday(
        candles, daily_history, periods=ema_periods,
        include_developing_session=developing_daily_ema,
    )

    if vwap_series is None:
        overlays["vwap"] = calculate_vwap_from_bars(
            candles, session_keys=session_keys
        )
    else:
        overlays["vwap"] = pd.Series(vwap_series).reindex(candles.index)

    if luld_bands is not None:
        bands = luld_bands.copy()
        bands.columns = [str(c).lower() for c in bands.columns]
        for col in ("upper_band", "lower_band"):
            if col not in bands.columns:
                raise ValueError(f"luld_bands must contain {col}")
            overlays[col] = bands[col].reindex(candles.index)

    macd = calculate_macd(
        candles, fast=macd_fast, slow=macd_slow, signal=macd_signal
    )
    return IndicatorBundle(candles, volume, overlays, macd)
