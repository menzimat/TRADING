"""Lazy finplot chart windows fed by the application's existing quote flow."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import hashlib
import logging
import math
import time

from trading_app.gui.theme import DARK

logger = logging.getLogger(__name__)

CANDLE_INTERVALS = {
    "10-second": 10,
    "1-minute": 60,
    "5-minute": 300,
}
BASE_INTERVAL_SECONDS = 10
BASE_CANDLE_LIMIT = 2160  # Six hours of 10-second candles per active symbol.
DISPLAY_CANDLE_LIMIT = 1200
DRAW_INTERVAL_MS = 33
QT_PUMP_INTERVAL_MS = 16
MAX_CHARTS_PER_FLUSH = 4
FLUSH_YIELD_MS = 5


@dataclass
class _Bar:
    timestamp: int
    open: float
    high: float
    low: float
    close: float


@dataclass
class _SymbolBars:
    candles: deque = field(
        default_factory=lambda: deque(maxlen=BASE_CANDLE_LIMIT)
    )


@dataclass
class _Chart:
    symbol: str
    interval: int
    window: object
    plot_window: object
    axis: object
    symbol_selector: object
    interval_selector: object
    settings_key: str
    bars: deque = field(
        default_factory=lambda: deque(maxlen=DISPLAY_CANDLE_LIMIT)
    )
    candle_item: object | None = None
    dirty: bool = False
    closed: bool = False
    close_filter: object | None = None
    screen_name: str | None = None
    tile_slot: int | None = None
    user_geometry: bool = False
    placing: bool = False
    save_after_id: object | None = None
    group: "_ChartGroup | None" = None


@dataclass
class _ChartGroup:
    screen_name: str
    row: int
    charts: list[_Chart] = field(default_factory=list)


class ChartWindowManager:
    """Manage independent chart windows without subscribing to extra data."""

    def __init__(self, root, *, buy_color="green", sell_color="red", get_quote=None):
        self.root = root
        self.buy_color = buy_color
        self.sell_color = sell_color
        self.get_quote = get_quote
        self._finplot = None
        self._qt_app = None
        self._qt_core = None
        self._qt_gui = None
        self._qt_widgets = None
        self._settings = None
        self._charts: list[_Chart] = []
        self._groups: list[_ChartGroup] = []
        self._charts_by_symbol: dict[str, list[_Chart]] = {}
        self._symbol_bars: dict[str, _SymbolBars] = {}
        self._symbols: list[str] = []
        self._flush_after_id = None
        self._pump_after_id = None
        self._stopping = False

    def open_symbol(self, symbol: str, quote=None, symbols=()):
        symbol = symbol.strip().upper()
        if not symbol:
            return
        self._load_finplot()
        self.set_symbols(symbols)
        if symbol not in self._symbols:
            self.set_symbols([*self._symbols, symbol])

        group = self._allocate_group()
        interval_labels = tuple(CANDLE_INTERVALS)
        for column, label in enumerate(interval_labels):
            self._open_chart_window(group, column, symbol, label)

        if quote is not None:
            self.update_quote(symbol, quote)
        elif self.get_quote is not None:
            latest = self.get_quote(symbol)
            if latest is not None:
                self.update_quote(symbol, latest)

        # finplot.show() refreshes and re-shows every window in its global
        # registry. That briefly disturbs existing charts whenever another
        # ticker row is opened. Each chart has its own QMainWindow host, so
        # show only the three windows created for this request.
        for chart in group.charts:
            chart.window.show()
        self._start_qt_pump()
        if any(chart.dirty for chart in group.charts):
            self._schedule_flush()

    def open_chart(self, symbol: str, quote=None, symbols=()):
        """Compatibility alias: opening one ticker opens its three-chart row."""
        self.open_symbol(symbol, quote, symbols)

    def set_symbols(self, symbols):
        """Update all chart symbol selectors from the current Quote Table."""
        ordered = list(dict.fromkeys(
            str(symbol).strip().upper()
            for symbol in symbols
            if str(symbol).strip()
        ))
        self._symbols = ordered
        for chart in self._charts:
            choices = list(ordered)
            if chart.symbol not in choices:
                choices.append(chart.symbol)
            blocker = self._qt_core.QSignalBlocker(chart.symbol_selector)
            chart.symbol_selector.clear()
            chart.symbol_selector.addItems(choices)
            chart.symbol_selector.setCurrentText(chart.symbol)
            del blocker

    def _open_chart_window(self, group, column, symbol, interval_label):
        interval = CANDLE_INTERVALS[interval_label]
        axis = self._finplot.create_plot(
            title=f"{symbol} — {interval_label} Candlesticks",
            init_zoom_periods=DISPLAY_CANDLE_LIMIT,
            maximize=False,
        )
        plot_window = axis.vb.win
        plot_window.show_maximized = False
        window = self._qt_widgets.QMainWindow()
        window.setWindowTitle(f"{symbol} — {interval_label} Candlesticks")
        window.setStyleSheet(
            f"QMainWindow {{ background: {DARK['bg']}; }}"
        )
        window.setAttribute(
            self._qt_core.Qt.WidgetAttribute.WA_DeleteOnClose,
            True,
        )

        symbol_selector = self._qt_widgets.QComboBox()
        choices = list(self._symbols)
        if symbol not in choices:
            choices.append(symbol)
        symbol_selector.addItems(choices)
        symbol_selector.setCurrentText(symbol)
        symbol_selector.setMinimumContentsLength(6)
        symbol_selector.setMinimumWidth(135)

        interval_selector = self._qt_widgets.QComboBox()
        interval_selector.addItems(tuple(CANDLE_INTERVALS))
        interval_selector.setCurrentText(interval_label)
        interval_selector.setMinimumWidth(100)
        selector_style = (
            f"QComboBox {{ background: {DARK['surface2']}; color: {DARK['fg']}; "
            f"border: 1px solid {DARK['border']}; padding: 4px; }} "
            f"QAbstractItemView {{ background: {DARK['surface2']}; "
            f"color: {DARK['fg']}; selection-background-color: {DARK['select_bg']}; }}"
        )
        symbol_selector.setStyleSheet(selector_style)
        interval_selector.setStyleSheet(selector_style)

        toolbar = self._qt_widgets.QToolBar()
        toolbar.setMovable(False)
        toolbar.setFloatable(False)
        toolbar.setContentsMargins(2, 0, 2, 0)
        toolbar.setStyleSheet(
            f"QToolBar {{ background: {DARK['bg']}; border: 0; spacing: 5px; }}"
        )
        toolbar.addWidget(symbol_selector)
        toolbar.addWidget(interval_selector)
        window.addToolBar(toolbar)
        window.setCentralWidget(plot_window)

        settings_key = self._slot_settings_key(group.screen_name, group.row, column)
        chart = _Chart(
            symbol=symbol,
            interval=interval,
            window=window,
            plot_window=plot_window,
            axis=axis,
            symbol_selector=symbol_selector,
            interval_selector=interval_selector,
            settings_key=settings_key,
            screen_name=group.screen_name,
            tile_slot=group.row * len(CANDLE_INTERVALS) + column,
            group=group,
        )
        chart.close_filter = self._make_close_filter(chart)
        self._configure_axes(chart)
        self._charts.append(chart)
        self._charts_by_symbol.setdefault(symbol, []).append(chart)
        group.charts.append(chart)
        self._restore_or_place_window(
            chart,
            self._screen_by_name(group.screen_name),
            group.row,
            column,
        )
        window.installEventFilter(chart.close_filter)
        self._rebuild_chart_bars(
            chart,
            self._symbol_bars.setdefault(symbol, _SymbolBars()),
        )
        symbol_selector.currentTextChanged.connect(
            lambda selected, target=chart: self._change_symbol(target, selected)
        )
        interval_selector.currentTextChanged.connect(
            lambda selected, target=chart: self._change_interval(target, selected)
        )

    def update_quote(self, symbol: str, quote) -> None:
        """Update 10-second candles only for symbols with open chart windows."""
        symbol = symbol.upper()
        charts = self._charts_by_symbol.get(symbol)
        symbol_bars = self._symbol_bars.get(symbol)
        if not charts or symbol_bars is None:
            return

        try:
            price = self._quote_field(quote, "last")
            price = float(price)
            if not math.isfinite(price) or price <= 0:
                return
            timestamp = self._quote_field(quote, "timestamp")
            if not timestamp:
                timestamp = self._quote_field(quote, "updated") or time.time()
            if hasattr(timestamp, "timestamp"):
                timestamp = timestamp.timestamp()
            timestamp = float(timestamp)
        except (TypeError, ValueError, OverflowError):
            return

        bucket = int(timestamp // BASE_INTERVAL_SECONDS) * BASE_INTERVAL_SECONDS
        base = symbol_bars.candles
        if base and bucket < base[-1].timestamp:
            return
        if base and bucket == base[-1].timestamp:
            candle = base[-1]
            candle.high = max(candle.high, price)
            candle.low = min(candle.low, price)
            candle.close = price
        else:
            candle = _Bar(bucket, price, price, price, price)
            base.append(candle)

        for chart in charts:
            self._apply_base_candle(chart, candle)
        self._schedule_flush()

    def shutdown(self):
        self._stopping = True
        for chart in tuple(self._charts):
            self._save_window(chart)
        for after_id in (self._flush_after_id, self._pump_after_id):
            if after_id is not None:
                try:
                    self.root.after_cancel(after_id)
                except Exception:
                    pass
        self._flush_after_id = self._pump_after_id = None
        for chart in tuple(self._charts):
            try:
                chart.window.close()
            except Exception:
                logger.debug("Error closing chart window", exc_info=True)

    def _load_finplot(self):
        if self._finplot is not None:
            return
        import finplot as fplt
        import pyqtgraph as pg
        from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

        self._finplot = fplt
        self._qt_core = QtCore
        self._qt_gui = QtGui
        self._qt_widgets = QtWidgets
        self._qt_app = pg.mkQApp()
        fplt.background = DARK["bg"]
        fplt.odd_plot_background = DARK["surface"]
        fplt.foreground = DARK["fg"]
        fplt.cross_hair_color = DARK["fg_muted"]
        fplt.draw_line_color = DARK["fg"]
        self._settings = QtCore.QSettings(
            "SingleTradingApp",
            "TradingCharts",
        )

    def _make_close_filter(self, chart):
        manager = self
        qt_core = self._qt_core

        class CloseFilter(qt_core.QObject):
            def eventFilter(self, watched, event):
                if event.type() == qt_core.QEvent.Type.Close:
                    manager._chart_closed(chart)
                elif (
                    event.type() in (
                        qt_core.QEvent.Type.Move,
                        qt_core.QEvent.Type.Resize,
                    )
                    and not chart.placing
                ):
                    chart.user_geometry = True
                    manager._schedule_window_save(chart)
                return False

        return CloseFilter(chart.window)

    def _chart_closed(self, chart):
        if chart.closed:
            return
        self._save_window(chart)
        if chart.save_after_id is not None:
            try:
                self.root.after_cancel(chart.save_after_id)
            except Exception:
                pass
            chart.save_after_id = None
        chart.closed = True
        if chart in self._charts:
            self._charts.remove(chart)
        group = chart.group
        if group is not None and chart in group.charts:
            group.charts.remove(chart)
            if not group.charts and group in self._groups:
                self._groups.remove(group)
        symbol_charts = self._charts_by_symbol.get(chart.symbol, [])
        if chart in symbol_charts:
            symbol_charts.remove(chart)
        if not symbol_charts:
            self._charts_by_symbol.pop(chart.symbol, None)
            self._symbol_bars.pop(chart.symbol, None)

        fplt = self._finplot
        if fplt is not None:
            if chart.plot_window in fplt.windows:
                fplt.windows.remove(chart.plot_window)
            fplt.master_data.pop(chart.plot_window, None)
            if fplt.last_ax is chart.axis:
                fplt.last_ax = self._charts[-1].axis if self._charts else None

        if not self._charts:
            if self._pump_after_id is not None:
                try:
                    self.root.after_cancel(self._pump_after_id)
                except Exception:
                    pass
                self._pump_after_id = None

    def _apply_base_candle(self, chart: _Chart, base: _Bar):
        interval = chart.interval
        bucket = base.timestamp // interval * interval
        bars = chart.bars
        if bars and bucket < bars[-1].timestamp:
            return
        if bars and bucket == bars[-1].timestamp:
            candle = bars[-1]
            candle.high = max(candle.high, base.high)
            candle.low = min(candle.low, base.low)
            candle.close = base.close
        else:
            bars.append(
                _Bar(bucket, base.open, base.high, base.low, base.close)
            )
        chart.dirty = True

    def _rebuild_chart_bars(self, chart: _Chart, symbol_bars: _SymbolBars):
        chart.bars.clear()
        for candle in symbol_bars.candles:
            self._apply_base_candle(chart, candle)

    def _change_interval(self, chart: _Chart, label: str):
        if chart.closed:
            return
        chart.interval = CANDLE_INTERVALS.get(label, BASE_INTERVAL_SECONDS)
        chart.window.setWindowTitle(
            f"{chart.symbol} — {label} Candlesticks"
        )
        symbol_bars = self._symbol_bars.get(chart.symbol)
        if symbol_bars is not None:
            self._rebuild_chart_bars(chart, symbol_bars)
            self._schedule_flush()

    def _change_symbol(self, chart: _Chart, symbol: str):
        symbol = symbol.strip().upper()
        if chart.closed or not symbol or symbol == chart.symbol:
            return

        old_symbol = chart.symbol
        old_charts = self._charts_by_symbol.get(old_symbol, [])
        if chart in old_charts:
            old_charts.remove(chart)
        if not old_charts:
            self._charts_by_symbol.pop(old_symbol, None)
            self._symbol_bars.pop(old_symbol, None)

        if chart.candle_item is not None:
            try:
                chart.axis.removeItem(chart.candle_item)
            except Exception:
                logger.debug("Unable to clear old candle item", exc_info=True)
            chart.candle_item = None
        # finplot keeps a data source on the axis for time tick conversion.
        # Reset it along with the old candle item before plotting another
        # symbol, otherwise the axis can retain timestamps from the old data.
        try:
            chart.axis.reset()
        except Exception:
            logger.debug("Unable to reset chart axis for symbol change", exc_info=True)
        chart.symbol = symbol
        chart.window.setWindowTitle(
            f"{symbol} — {self._interval_label(chart.interval)} Candlesticks"
        )
        chart.plot_window.setWindowTitle(chart.window.windowTitle())
        self._charts_by_symbol.setdefault(symbol, []).append(chart)
        symbol_bars = self._symbol_bars.setdefault(symbol, _SymbolBars())
        self._rebuild_chart_bars(chart, symbol_bars)

        if self.get_quote is not None:
            quote = self.get_quote(symbol)
            if quote is not None:
                self.update_quote(symbol, quote)
        if chart.dirty:
            self._schedule_flush()

    @staticmethod
    def _interval_label(interval):
        return next(
            label for label, seconds in CANDLE_INTERVALS.items()
            if seconds == interval
        )

    @staticmethod
    def _configure_axes(chart: _Chart):
        price_axis = chart.axis.getAxis("right")
        price_axis.setWidth(105)
        price_axis.tickStrings = lambda values, scale, spacing: [
            f"${value * scale:,.2f}" for value in values
        ]
        time_axis = chart.axis.getAxis("bottom")
        time_axis.setStyle(showValues=True)
        time_axis.setHeight(38)

    def _schedule_flush(self):
        if self._stopping or self._flush_after_id is not None:
            return
        self._flush_after_id = self.root.after(
            DRAW_INTERVAL_MS,
            self._flush_updates,
        )

    def _flush_updates(self):
        self._flush_after_id = None
        updated_count = 0
        for chart in self._charts:
            if not chart.dirty or chart.closed:
                continue
            if updated_count >= MAX_CHARTS_PER_FLUSH:
                continue
            updated_count += 1
            chart.dirty = False
            if not chart.bars:
                continue
            try:
                import pandas as pd

                frame = pd.DataFrame(
                    {
                        "Open": [bar.open for bar in chart.bars],
                        "Close": [bar.close for bar in chart.bars],
                        "High": [bar.high for bar in chart.bars],
                        "Low": [bar.low for bar in chart.bars],
                    },
                    index=pd.to_datetime(
                        # finplot 1.9.x has an exact-timestamp axis lookup that
                        # indexes a RangeIndex with nanosecond timestamps. A
                        # one millisecond display offset avoids that broken
                        # exact-match path; labels still display candle time.
                        [bar.timestamp + 0.001 for bar in chart.bars],
                        unit="s",
                    ),
                )
                frame.index.name = "Date"
                if chart.candle_item is None:
                    chart.candle_item = self._finplot.candlestick_ochl(
                        frame,
                        ax=chart.axis,
                    )
                    colors = chart.candle_item.colors
                    for prefix in ("bull", "weak_bull"):
                        for part in ("shadow", "frame", "body"):
                            colors[f"{prefix}_{part}"] = self.buy_color
                    for prefix in ("bear", "weak_bear"):
                        for part in ("shadow", "frame", "body"):
                            colors[f"{prefix}_{part}"] = self.sell_color
                else:
                    chart.candle_item.update_data(frame)
                self._set_price_range(chart)
            except Exception:
                logger.exception("Unable to update %s chart", chart.symbol)

        if any(chart.dirty and not chart.closed for chart in self._charts):
            self._flush_after_id = self.root.after(
                FLUSH_YIELD_MS,
                self._flush_updates,
            )

    @staticmethod
    def _set_price_range(chart: _Chart):
        if not chart.bars:
            return
        lowest_price = min(bar.low for bar in chart.bars)
        highest_price = max(bar.high for bar in chart.bars)
        lower = max(0, lowest_price * 0.95)
        chart.axis.vb.setLimits(yMin=lower)
        chart.axis.setYRange(lower, highest_price * 1.05, padding=0)

    def _start_qt_pump(self):
        if self._pump_after_id is None and self._charts and not self._stopping:
            self._pump_after_id = self.root.after(
                QT_PUMP_INTERVAL_MS,
                self._pump_qt_events,
            )

    def _pump_qt_events(self):
        self._pump_after_id = None
        if not self._charts or self._stopping:
            return
        try:
            self._qt_app.processEvents()
        except Exception:
            logger.exception("Qt chart event processing failed")
        self._start_qt_pump()

    def _allocate_group(self):
        screens = self._qt_gui.QGuiApplication.screens()
        if not screens:
            group = _ChartGroup(screen_name="", row=0)
            self._groups.append(group)
            return group

        # Fill three rows on each monitor before creating additional rows.
        for screen in screens:
            used_rows = {
                group.row for group in self._groups
                if group.screen_name == screen.name()
            }
            for row in range(3):
                if row not in used_rows:
                    group = _ChartGroup(screen.name(), row)
                    self._groups.append(group)
                    return group

        # When every monitor has three rows occupied, use the least-loaded
        # screen and append a row without changing existing window geometry.
        screen = min(
            screens,
            key=lambda candidate: sum(
                group.screen_name == candidate.name() for group in self._groups
            ),
        )
        rows = sorted(
            group.row for group in self._groups
            if group.screen_name == screen.name()
        )
        group = _ChartGroup(screen.name(), max(rows, default=-1) + 1)
        self._groups.append(group)
        return group

    def _screen_by_name(self, name):
        screens = self._qt_gui.QGuiApplication.screens()
        return next((screen for screen in screens if screen.name() == name), screens[0] if screens else None)

    @staticmethod
    def _screen_key(screen_name):
        return hashlib.sha1(screen_name.encode("utf-8")).hexdigest()[:12]

    def _slot_settings_key(self, screen_name, row, column):
        return f"chartSlots/{self._screen_key(screen_name)}/{row}/{column}"

    def _restore_or_place_window(self, chart: _Chart, target_screen, row, column):
        if target_screen is None:
            return
        key = chart.settings_key
        screens = self._qt_gui.QGuiApplication.screens()
        saved_geometry = self._settings.value(f"{key}/geometry")
        saved_screen = str(self._settings.value(f"{key}/screen", ""))
        saved_auto = bool(self._settings.value(f"{key}/autoTile", True))
        chart.user_geometry = not saved_auto

        if saved_geometry is not None:
            try:
                values = [int(value) for value in saved_geometry]
                screen = next(
                    (item for item in screens if item.name() == saved_screen),
                    None,
                )
                if len(values) == 4 and screen is not None:
                    rect = self._qt_core.QRect(*values)
                    area = screen.availableGeometry()
                    width = min(rect.width(), area.width())
                    height = min(rect.height(), area.height())
                    x = min(max(rect.x(), area.x()), area.x() + area.width() - width)
                    y = min(max(rect.y(), area.y()), area.y() + area.height() - height)
                    chart.screen_name = screen.name()
                    self._set_chart_geometry(
                        chart,
                        self._qt_core.QRect(x, y, width, height),
                    )
                    return
            except (TypeError, ValueError):
                chart.user_geometry = False

        chart.user_geometry = False
        area = target_screen.availableGeometry()
        rows = max(
            3,
            max(
                (group.row for group in self._groups if group.screen_name == target_screen.name()),
                default=2,
            ) + 1,
        )
        width = max(1, area.width() // 3)
        height = max(1, area.height() // rows)
        chart.screen_name = target_screen.name()
        self._set_chart_geometry(
            chart,
            self._grid_rect(area, row, column, width, height),
        )

    def _grid_rect(self, area, row, column, width, height):
        return self._qt_core.QRect(
            area.x() + column * width,
            area.y() + row * height,
            width,
            height,
        )

    @staticmethod
    def _set_chart_geometry(chart: _Chart, rect):
        chart.placing = True
        chart.window.setGeometry(rect)
        chart.placing = False

    def _schedule_window_save(self, chart: _Chart):
        if chart.save_after_id is not None:
            try:
                self.root.after_cancel(chart.save_after_id)
            except Exception:
                pass
        chart.save_after_id = self.root.after(
            250,
            lambda target=chart: self._save_window(target),
        )

    def _save_window(self, chart: _Chart):
        if self._settings is None:
            return
        chart.save_after_id = None
        geometry = chart.window.geometry()
        screen = chart.window.screen()
        if screen is not None:
            chart.screen_name = screen.name()
        key = chart.settings_key
        self._settings.setValue(
            f"{key}/geometry",
            [geometry.x(), geometry.y(), geometry.width(), geometry.height()],
        )
        self._settings.setValue(f"{key}/screen", chart.screen_name or "")
        self._settings.setValue(f"{key}/autoTile", not chart.user_geometry)
        if chart.tile_slot is not None:
            self._settings.setValue(f"{key}/tileSlot", chart.tile_slot)
        self._settings.sync()

    @staticmethod
    def _quote_field(quote, name):
        if isinstance(quote, dict):
            return quote.get(name)
        return getattr(quote, name, None)
