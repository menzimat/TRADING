"""Optional Finplot rendering helpers.

The calculation layer itself does not import finplot. Import this adapter only
from the chart GUI process. The axes should be the three synchronized Finplot
axes already created by the application: price, volume, and MACD.
"""
from __future__ import annotations


def _finplot_ohlc(df):
    return df.rename(columns={
        "open": "Open", "close": "Close",
        "high": "High", "low": "Low", "volume": "Volume",
    })


def create_finplot_items(bundle, price_ax, volume_ax, macd_ax, *, fplt):
    """Create chart items once; retain returned dict for subsequent updates."""
    candles = _finplot_ohlc(bundle.candles)
    volume = _finplot_ohlc(bundle.volume.assign(
        high=bundle.volume["open"], low=bundle.volume["close"]
    ))
    items = {
        "candles": fplt.candlestick_ochl(
            candles[["Open", "Close", "High", "Low"]], ax=price_ax
        ),
        "volume": fplt.volume_ocv(
            volume[["Open", "Close", "Volume"]], ax=volume_ax
        ),
    }

    for col in bundle.overlays.columns:
        items[col] = fplt.plot(bundle.overlays[col], ax=price_ax, legend=col.upper())

    items["macd"] = fplt.plot(bundle.macd["macd"], ax=macd_ax, legend="MACD")
    items["macd_signal"] = fplt.plot(
        bundle.macd["signal"], ax=macd_ax, legend="Signal"
    )
    items["macd_histogram"] = fplt.plot(
        bundle.macd["histogram"], ax=macd_ax, legend="Histogram"
    )
    return items


def update_finplot_items(items, bundle):
    """Update existing Finplot items without recreating the plots."""
    candles = _finplot_ohlc(bundle.candles)
    volume = _finplot_ohlc(bundle.volume.assign(
        high=bundle.volume["open"], low=bundle.volume["close"]
    ))
    updates = {
        "candles": candles[["Open", "Close", "High", "Low"]],
        "volume": volume[["Open", "Close", "Volume"]],
        "macd": bundle.macd["macd"],
        "macd_signal": bundle.macd["signal"],
        "macd_histogram": bundle.macd["histogram"],
    }
    updates.update({col: bundle.overlays[col] for col in bundle.overlays.columns})

    # Update data first, then graphics, following Finplot's realtime example.
    for key, data in updates.items():
        if key in items and data is not None:
            items[key].update_data(data, gfx=False)
    for key in updates:
        if key in items:
            items[key].update_gfx()
