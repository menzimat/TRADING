"""Standalone, presentation-only NYSE and NASDAQ Level 2 book window."""
from __future__ import annotations

from collections import deque
import tkinter as tk
from tkinter import ttk

from trading_app.gui.theme import DARK

class Level2Window:
    def __init__(self, root, symbols_provider, on_symbol_changed, settings=None):
        self.root = root
        self.symbols_provider = symbols_provider
        self.on_symbol_changed = on_symbol_changed
        self.window = None
        self.symbol_var = tk.StringVar()
        self.state_var = tk.StringVar(value="Disconnected")
        self.summary_var = tk.StringVar(value="Select a symbol to view displayed depth")
        self.books = {}
        self._row_prices = []
        self.settings = settings
        self.max_levels = max(1, int(getattr(settings, "levels_per_side", 20)))
        self.elevated_multiple = float(getattr(settings, "elevated_multiple", 1.5))
        self.significant_multiple = float(getattr(settings, "significant_multiple", 2.0))
        self.exceptional_multiple = float(getattr(settings, "exceptional_multiple", 3.0))
        self._imbalance_history = deque(
            maxlen=max(2, int(getattr(settings, "imbalance_samples", 12)))
        )
        self._previous_best = (None, None)

    def open(self, symbol=None):
        if self.window is not None and self.window.winfo_exists():
            self.window.deiconify()
            self.window.lift()
            if symbol:
                self.select_symbol(symbol)
            return
        self.window = tk.Toplevel(self.root)
        self.window.title("Level 2 Market Depth")
        self.window.geometry("780x720")
        self.window.configure(bg=DARK["bg"])
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self._build()
        self.refresh_symbols()
        if symbol:
            self.select_symbol(symbol)

    def _build(self):
        top = ttk.Frame(self.window, padding=8)
        top.pack(fill="x")
        ttk.Label(top, text="Symbol").pack(side="left", padx=(0, 6))
        self.selector = ttk.Combobox(top, textvariable=self.symbol_var,
                                     state="readonly", width=14)
        self.selector.pack(side="left")
        self.selector.bind("<<ComboboxSelected>>", self._on_select)
        ttk.Label(top, textvariable=self.state_var).pack(side="right")
        ttk.Label(self.window, textvariable=self.summary_var,
                  anchor="w", padding=(10, 3), wraplength=760).pack(fill="x")

        self.canvas = tk.Canvas(self.window, bg=DARK["table_bg"],
                                highlightthickness=0)
        scrollbar = ttk.Scrollbar(self.window, orient="vertical",
                                  command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.canvas.pack(fill="both", expand=True, padx=8, pady=(4, 8))
        self.canvas.bind("<Configure>", lambda _event: self._draw())
        self.canvas.bind("<Button-1>", self._select_row)

        detail = ttk.LabelFrame(self.window, text="Venue contributions", padding=6)
        detail.pack(fill="x", padx=8, pady=(0, 8))
        self.detail = ttk.Treeview(detail,
                                   columns=("side", "source", "exchange", "volume", "quotes", "sequence"),
                                   show="headings", height=5, style="Dark.Treeview")
        for key, title, width in (("side", "Side", 55), ("source", "Book", 75),
                                  ("exchange", "Exchange ID", 100), ("volume", "Shares", 90),
                                  ("quotes", "Quotes", 75), ("sequence", "Sequence", 110)):
            self.detail.heading(key, text=title)
            self.detail.column(key, width=width, anchor="center")
        self.detail.pack(fill="x")
        self.detail.tag_configure("large", foreground="#e3c64b")
        ttk.Label(self.window,
                  text="Displayed NYSE and NASDAQ depth only, not a consolidated market-wide book. Brighter bars indicate larger levels versus nearby prices.",
                  foreground=DARK["fg_muted"]).pack(anchor="w", padx=10, pady=(0, 6))

    def refresh_symbols(self):
        symbols = list(self.symbols_provider() or [])
        if hasattr(self, "selector"):
            self.selector.configure(values=symbols)
            if self.symbol_var.get() not in symbols:
                had_symbol = bool(self.symbol_var.get())
                self.symbol_var.set("")
                if had_symbol:
                    self.books.clear()
                    self._clear_detail()
                    self.on_symbol_changed(None)
                    self._draw()

    def select_symbol(self, symbol):
        symbol = str(symbol).strip().upper()
        if not symbol:
            return
        self.refresh_symbols()
        self.symbol_var.set(symbol)
        self.books.clear()
        self._imbalance_history.clear()
        self._previous_best = (None, None)
        self.summary_var.set(f"{symbol}: waiting for NYSE and NASDAQ book data")
        self._clear_detail()
        self._draw()
        self.on_symbol_changed(symbol)

    def _on_select(self, _event=None):
        self.select_symbol(self.symbol_var.get())

    def apply_updates(self, updates):
        selected = self.symbol_var.get().upper()
        changed = False
        for venue, book in updates.items():
            if book and book.get("symbol", "").upper() == selected:
                self.books[venue] = book
                changed = True
        if changed:
            self._draw()

    def set_connection(self, state):
        self.state_var.set(state)
        if state != "Connected":
            self.books.clear()
            self._draw()

    def _combined(self):
        combined = {}
        for venue, book in self.books.items():
            for side in ("bids", "asks"):
                for level in book.get(side, []):
                    price = round(float(level["price"]), 6)
                    item = combined.setdefault(price, {"bid": 0.0, "ask": 0.0,
                                                       "bid_quotes": 0, "ask_quotes": 0,
                                                       "details": []})
                    key = "bid" if side == "bids" else "ask"
                    qkey = f"{key}_quotes"
                    item[key] += float(level.get("volume", 0) or 0)
                    item[qkey] += int(level.get("quote_count", 0) or 0)
                    for exchange in level.get("exchanges", []):
                        item["details"].append((key.upper(), venue,
                            exchange.get("exchange"), exchange.get("volume", 0),
                            level.get("quote_count", 0), exchange.get("sequence")))
        return combined

    def _draw(self):
        if not self.window or not self.window.winfo_exists():
            return
        canvas = self.canvas
        canvas.delete("all")
        combined = self._combined()
        width = max(canvas.winfo_width(), 500)
        symbol = self.symbol_var.get().upper()
        if not combined:
            self.summary_var.set(f"{symbol}: no displayed depth")
            canvas.configure(scrollregion=(0, 0, width, 65))
            canvas.create_text(18, 28, anchor="w", fill=DARK["fg_muted"],
                               text="Book data appears when the selected feed is available.")
            return
        prices = sorted(combined, reverse=True)
        bids = sorted((price for price in prices if combined[price]["bid"] > 0), reverse=True)
        asks = sorted(price for price in prices if combined[price]["ask"] > 0)
        best_bid = max(bids) if bids else None
        best_ask = min(asks) if asks else None
        best_bid_text = f"${best_bid:.4f}" if best_bid is not None else "—"
        best_ask_text = f"${best_ask:.4f}" if best_ask is not None else "—"
        visible_bids = bids[:self.max_levels]
        visible_asks = asks[:self.max_levels]
        bid_total = sum(combined[p]["bid"] for p in visible_bids)
        ask_total = sum(combined[p]["ask"] for p in visible_asks)
        largest_bid = max(visible_bids, key=lambda p: combined[p]["bid"], default=None)
        largest_ask = max(visible_asks, key=lambda p: combined[p]["ask"], default=None)
        denom = bid_total + ask_total
        imbalance = (bid_total - ask_total) / denom if denom else 0.0
        spread = best_ask - best_bid if best_ask is not None and best_bid is not None else None
        spread_text = f"${spread:.4f}" if spread is not None else "—"
        # Keep each side's best price on the first row so best bid and best
        # ask can be compared directly in their own price columns.
        row_count = max(len(visible_bids), len(visible_asks))
        visible = [
            (visible_bids[index] if index < len(visible_bids) else None,
             visible_asks[index] if index < len(visible_asks) else None)
            for index in range(row_count)
        ]
        self._row_prices = visible
        row_h, header_h = 27, 26
        x_bid_size = width * 0.16
        x_bid_price = width * 0.41
        x_ask_price = width * 0.59
        x_ask_size = width * 0.84
        bid_bar_left = x_bid_size + 60
        bid_bar_right = x_bid_price - 38
        ask_bar_left = x_ask_price + 38
        ask_bar_right = x_ask_size - 60
        max_bid = max((combined[p]["bid"] for p in visible_bids), default=1) or 1
        max_ask = max((combined[p]["ask"] for p in visible_asks), default=1) or 1
        prior_bid, prior_ask = self._previous_best
        changed_best = (best_bid != prior_bid or best_ask != prior_ask)
        self._previous_best = (best_bid, best_ask)
        self._imbalance_history.append(imbalance)
        trend = "→"
        if len(self._imbalance_history) > 1:
            delta = self._imbalance_history[-1] - self._imbalance_history[0]
            trend = "↑" if delta > 0.04 else "↓" if delta < -0.04 else "→"
        book_time = next((book.get("book_time") for book in self.books.values()
                          if book.get("book_time") is not None), "—")
        self.summary_var.set(
            f"Best bid  {best_bid_text}    Best ask  {best_ask_text}    "
            f"Spread  {spread_text}    Bid depth  {bid_total:,.0f}    "
            f"Ask depth  {ask_total:,.0f}    Imbalance  {imbalance:+.1%} "
            f"{trend}    Largest bid {('$%.4f' % largest_bid) if largest_bid is not None else '—'} "
            f"Largest ask {('$%.4f' % largest_ask) if largest_ask is not None else '—'} "
            f"NYSE/NASDAQ book time {book_time}"
        )
        canvas.create_text(x_bid_size, 14, text="BID SHARES (#)", fill=DARK["fg_muted"], anchor="center")
        canvas.create_text(x_bid_price, 14, text="BID PRICE", fill=DARK["fg_muted"], anchor="center")
        canvas.create_text(x_ask_price, 14, text="ASK PRICE", fill=DARK["fg_muted"], anchor="center")
        canvas.create_text(x_ask_size, 14, text="ASK SHARES (#)", fill=DARK["fg_muted"], anchor="center")

        def neighborhood_median(side_prices, price, side):
            try:
                side_index = side_prices.index(price)
            except ValueError:
                return 0
            neighbors = (side_prices[max(0, side_index - 2):side_index]
                         + side_prices[side_index + 1:side_index + 3])
            values = sorted(combined[p][side] for p in neighbors)
            return values[len(values) // 2] if values else 0

        for index, (bid_price, ask_price) in enumerate(visible):
            y = header_h + index * row_h
            bid_level = combined[bid_price] if bid_price is not None else None
            ask_level = combined[ask_price] if ask_price is not None else None
            if index == 0 and (bid_level is not None or ask_level is not None):
                canvas.create_rectangle(0, y, width, y + row_h,
                                        fill=DARK["surface2"], outline="")
            if changed_best and index == 0:
                canvas.create_rectangle(1, y + 1, width - 1, y + row_h - 1,
                                        outline="#e3c64b", width=2)
            bid_volume = bid_level["bid"] if bid_level else 0
            ask_volume = ask_level["ask"] if ask_level else 0
            bid_width = max(0, bid_bar_right - bid_bar_left) * bid_volume / max_bid
            ask_width = max(0, ask_bar_right - ask_bar_left) * ask_volume / max_ask
            bid_median = neighborhood_median(visible_bids, bid_price, "bid") if bid_price is not None else 0
            ask_median = neighborhood_median(visible_asks, ask_price, "ask") if ask_price is not None else 0
            bid_ratio = bid_volume / bid_median if bid_median > 0 else 0
            ask_ratio = ask_volume / ask_median if ask_median > 0 else 0
            if bid_width > 0:
                canvas.create_rectangle(bid_bar_right - bid_width, y + 5,
                                        bid_bar_right, y + row_h - 5,
                                        fill=("#a8df76" if bid_ratio >= self.exceptional_multiple
                                              else "#4eaf78" if bid_ratio >= self.significant_multiple
                                              else "#32825f" if bid_ratio >= self.elevated_multiple
                                              else "#237a55"), outline="")
            if ask_width > 0:
                canvas.create_rectangle(ask_bar_left, y + 5,
                                        ask_bar_left + ask_width, y + row_h - 5,
                                        fill=("#ff9d80" if ask_ratio >= self.exceptional_multiple
                                              else "#e46a62" if ask_ratio >= self.significant_multiple
                                              else "#b64d50" if ask_ratio >= self.elevated_multiple
                                              else "#9b3d43"), outline="")
            canvas.create_text(x_bid_size, y + row_h / 2,
                               text=(f"{bid_level['bid']:,.0f} ({bid_level['bid_quotes']})" if bid_level else ""),
                               fill="#66d19e", anchor="center")
            canvas.create_text(x_bid_price, y + row_h / 2,
                               text=f"${bid_price:.4f}" if bid_price is not None else "—",
                               fill=DARK["fg"], anchor="center")
            canvas.create_text(x_ask_price, y + row_h / 2,
                               text=f"${ask_price:.4f}" if ask_price is not None else "—",
                               fill=DARK["fg"], anchor="center")
            canvas.create_text(x_ask_size, y + row_h / 2,
                               text=(f"{ask_level['ask']:,.0f} ({ask_level['ask_quotes']})" if ask_level else ""),
                               fill="#ff7777", anchor="center")
        canvas.configure(scrollregion=(0, 0, width, header_h + len(visible) * row_h))

    def _select_row(self, event):
        index = int((self.canvas.canvasy(event.y) - 26) // 27)
        if not 0 <= index < len(self._row_prices):
            return
        bid_price, ask_price = self._row_prices[index]
        price = bid_price if event.x < self.canvas.winfo_width() / 2 else ask_price
        price = price if price is not None else (ask_price if bid_price is None else bid_price)
        if price is None:
            return
        item = self._combined().get(price, {})
        self._clear_detail()
        contributions = item.get("details", [])
        medians = {}
        for side in ("BID", "ASK"):
            volumes = sorted(float(row[3] or 0) for row in contributions
                             if row[0] == side and row[3] is not None)
            medians[side] = volumes[len(volumes) // 2] if volumes else 0
        for detail in contributions:
            median = medians[detail[0]]
            large = median > 0 and float(detail[3] or 0) >= self.significant_multiple * median
            self.detail.insert("", "end", values=detail,
                               tags=("large",) if large else ())

    def _clear_detail(self):
        if hasattr(self, "detail"):
            self.detail.delete(*self.detail.get_children())

    def close(self):
        if self.on_symbol_changed:
            self.on_symbol_changed(None)
        window, self.window = self.window, None
        self.books.clear()
        if window is not None:
            window.destroy()

