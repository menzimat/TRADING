"""Maker-by-maker Level 2 display with configurable price-tier colors.

Drop-in alternative to ``level2.py``.  It preserves the public integration
surface used by the application: Level2Window(root, symbols_provider,
on_symbol_changed, settings=None), open(), select_symbol(), apply_updates(),
and set_connection().

Tier palette configuration is read from ``trading.yaml`` (or ``trading.yml``)
when available.  Supported palette keys include:

    level2_tier_colors: ["#35e900", "#8be75a", "#fff176", ...]
    level2:
      tier_colors: ["#35e900", "#8be75a", "#fff176", ...]

The loader also recognizes colors.level2_tiers, colors.level2, and
ui.level2_tier_colors.  An explicit ``settings.level2_tier_colors`` value
(or ``settings['level2_tier_colors']``) takes precedence over the file.

Each maker contribution's displayed size is volume / 100, matching the
sample Level II window's hundreds-of-shares convention.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import tkinter as tk
from tkinter import ttk

try:
    from trading_app.gui.theme import DARK
except Exception:  # Allows standalone preview/testing outside the application.
    DARK = {
        "bg": "#202124", "fg": "#eeeeee", "fg_muted": "#aeb4bb",
        "table_bg": "#17191c", "surface2": "#34383d",
    }


DEFAULT_TIER_COLORS = (
    "#31e900",  # best bid / best (lowest) ask
    "#83e66b",
    "#fff18a",
    "#ffe0a3",
    "#f5c5c5",
    "#c9e7f2",
    "#d7d7d7",
    "#b9c4d0",
)


def _setting(settings, key, default=None):
    if isinstance(settings, dict):
        return settings.get(key, default)
    return getattr(settings, key, default) if settings is not None else default


def _nested(mapping, path):
    value = mapping
    for key in path.split("."):
        if not isinstance(value, dict) or key not in value:
            return None
        value = value[key]
    return value


def _valid_palette(value):
    if isinstance(value, dict):
        # Allow a keyed tier map: {1: "#...", 2: "#..."}.
        try:
            value = [v for _, v in sorted(value.items(), key=lambda item: int(item[0]))]
        except (TypeError, ValueError):
            return None
    if not isinstance(value, (list, tuple)) or not value:
        return None
    colors = [str(item).strip() for item in value]
    # Tk accepts the short and full RGB forms used by this palette.  An
    # arbitrary 9-character value may pass a superficial check but fail in
    # Treeview.tag_configure at window creation time.
    if not all(color.startswith("#") and len(color) in (4, 7) for color in colors):
        return None
    return tuple(colors)


def _load_palette(settings):
    configured = _valid_palette(_setting(settings, "level2_tier_colors"))
    if configured:
        return configured

    # An application may pass the parsed trading.yaml mapping as settings.
    candidates = []
    if isinstance(settings, dict):
        candidates.extend((
            settings.get("level2_tier_colors"),
            _nested(settings, "level2.tier_colors"),
            _nested(settings, "level2.colors"),
            _nested(settings, "colors.level2_tiers"),
            _nested(settings, "colors.level2"),
            _nested(settings, "ui.level2_tier_colors"),
        ))
    else:
        for key in ("level2_tier_colors", "tier_colors", "colors"):
            candidates.append(_setting(settings, key))

    config_path = _setting(settings, "trading_yaml") or _setting(settings, "config_path")
    paths = [Path(config_path).expanduser()] if config_path else []
    here = Path(__file__).resolve().parent
    cwd = Path.cwd()
    for base in (cwd, cwd / "cfg", here, here / "cfg", here.parent / "cfg"):
        paths.extend((base / "trading.yaml", base / "trading.yml"))

    try:
        import yaml  # PyYAML is already used by the application configuration.
    except ImportError:
        yaml = None

    if yaml is not None:
        seen = set()
        for path in paths:
            try:
                resolved = path.resolve()
                if resolved in seen or not resolved.is_file():
                    continue
                seen.add(resolved)
                with resolved.open("r", encoding="utf-8") as stream:
                    config = yaml.safe_load(stream) or {}
                if isinstance(config, dict):
                    candidates.extend((
                        config.get("level2_tier_colors"),
                        _nested(config, "level2.tier_colors"),
                        _nested(config, "level2.colors"),
                        _nested(config, "colors.level2_tiers"),
                        _nested(config, "colors.level2"),
                        _nested(config, "ui.level2_tier_colors"),
                    ))
            except (OSError, ValueError, TypeError):
                continue

    for candidate in candidates:
        palette = _valid_palette(candidate)
        if palette:
            return palette
    return DEFAULT_TIER_COLORS


class Level2Window:
    """Separate Tk window showing all maker rows at each price tier."""

    def __init__(self, root, symbols_provider, on_symbol_changed, settings=None):
        self.root = root
        self.symbols_provider = symbols_provider
        self.on_symbol_changed = on_symbol_changed
        self.settings = settings
        self.window = None
        self.symbol_var = tk.StringVar()
        self.state_var = tk.StringVar(value="Disconnected")
        self.summary_var = tk.StringVar(value="Select a symbol to view displayed depth")
        self.books = {}
        self.max_levels = max(1, int(_setting(settings, "levels_per_side", 20)))
        self.tier_colors = _load_palette(settings)
        self._bid_tree = None
        self._ask_tree = None

    def open(self, symbol=None):
        if self.window is not None and self.window.winfo_exists():
            self.window.deiconify()
            self.window.lift()
            if symbol:
                self.select_symbol(symbol)
            return

        self.window = tk.Toplevel(self.root)
        self.window.title("Level II — Maker Depth")
        self.window.geometry("900x680")
        self.window.minsize(620, 360)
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
        self.selector = ttk.Combobox(
            top, textvariable=self.symbol_var, state="readonly", width=14
        )
        self.selector.pack(side="left")
        self.selector.bind("<<ComboboxSelected>>", self._on_select)
        ttk.Label(top, textvariable=self.state_var).pack(side="right")
        ttk.Label(
            self.window, textvariable=self.summary_var, anchor="w",
            padding=(10, 3), wraplength=880,
        ).pack(fill="x")

        body = ttk.Frame(self.window, padding=(8, 4, 8, 8))
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1, uniform="book")
        body.columnconfigure(1, weight=1, uniform="book")
        body.rowconfigure(1, weight=1)
        ttk.Label(body, text="BIDS", anchor="center").grid(
            row=0, column=0, sticky="ew", padx=(0, 4), pady=(0, 3)
        )
        ttk.Label(body, text="ASKS", anchor="center").grid(
            row=0, column=1, sticky="ew", padx=(4, 0), pady=(0, 3)
        )
        self._bid_tree = self._make_tree(body, 0)
        self._ask_tree = self._make_tree(body, 1)

        ttk.Label(
            self.window,
            text="Rows are grouped by price tier; all makers at a tier share its color. "
                 "Size is shown in hundreds of shares.",
            foreground=DARK["fg_muted"],
        ).pack(anchor="w", padx=10, pady=(0, 6))

    def _make_tree(self, parent, column):
        frame = ttk.Frame(parent)
        frame.grid(row=1, column=column, sticky="nsew",
                   padx=(0, 4) if column == 0 else (4, 0))
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        tree = ttk.Treeview(
            frame, columns=("maker", "price", "size"), show="headings",
            height=20, selectmode="browse",
        )
        for key, label, width, anchor in (
            ("maker", "Maker", 105, "w"),
            ("price", "Price", 100, "e"),
            ("size", "Size", 85, "e"),
        ):
            tree.heading(key, text=label)
            tree.column(key, width=width, minwidth=45, anchor=anchor, stretch=True)
        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scrollbar.set)
        tree.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        for index, color in enumerate(self.tier_colors):
            tree.tag_configure(f"tier_{index}", background=color, foreground="#171717")
        return tree

    def refresh_symbols(self):
        symbols = list(self.symbols_provider() or [])
        if hasattr(self, "selector"):
            self.selector.configure(values=symbols)
            if self.symbol_var.get() not in symbols:
                had_symbol = bool(self.symbol_var.get())
                self.symbol_var.set("")
                if had_symbol:
                    self.books.clear()
                    self.on_symbol_changed(None)
                    self._draw()

    def select_symbol(self, symbol):
        symbol = str(symbol).strip().upper()
        if not symbol:
            return
        self.refresh_symbols()
        self.symbol_var.set(symbol)
        self.books.clear()
        self.summary_var.set(f"{symbol}: waiting for NYSE and NASDAQ book data")
        self._draw()
        if self.on_symbol_changed:
            self.on_symbol_changed(symbol)

    def _on_select(self, _event=None):
        self.select_symbol(self.symbol_var.get())

    def apply_updates(self, updates):
        selected = self.symbol_var.get().upper()
        changed = False
        for venue, book in (updates or {}).items():
            if book and str(book.get("symbol", "")).upper() == selected:
                self.books[venue] = book
                changed = True
        if changed:
            self._draw()

    def set_connection(self, state):
        self.state_var.set(state)
        if state != "Connected":
            self.books.clear()
            self._draw()

    @staticmethod
    def _maker_rows(books, side):
        """Return {price: {maker: raw_share_volume}} across service books."""
        by_price = defaultdict(lambda: defaultdict(float))
        side_key = "bids" if side == "bid" else "asks"
        for venue, book in books.items():
            for level in book.get(side_key, []) or []:
                try:
                    price = round(float(level["price"]), 6)
                except (KeyError, TypeError, ValueError):
                    continue
                exchanges = level.get("exchanges") or []
                if exchanges:
                    for contribution in exchanges:
                        maker = (contribution.get("exchange")
                                 or contribution.get("maker")
                                 or contribution.get("venue")
                                 or venue)
                        volume = contribution.get("volume")
                        if volume is None:
                            volume = contribution.get("size", 0)
                        try:
                            by_price[price][str(maker).upper()] += float(volume or 0)
                        except (TypeError, ValueError):
                            continue
                else:
                    maker = str(level.get("maker") or level.get("exchange") or venue).upper()
                    try:
                        by_price[price][maker] += float(level.get("volume", 0) or 0)
                    except (TypeError, ValueError):
                        continue
        return by_price

    @staticmethod
    def _size_text(raw_volume):
        # The reference display suppresses the final two zeroes (e.g. 6700 -> 67).
        shown = float(raw_volume) / 100.0
        if shown.is_integer():
            return f"{int(shown):,}"
        return f"{shown:,.1f}"

    def _render_side(self, tree, price_map, descending):
        tree.delete(*tree.get_children())
        prices = sorted(price_map, reverse=descending)[:self.max_levels]
        for tier_index, price in enumerate(prices):
            tag = f"tier_{tier_index % len(self.tier_colors)}"
            makers = sorted(price_map[price].items(), key=lambda item: item[0])
            for maker, volume in makers:
                tree.insert(
                    "", "end",
                    values=(maker, f"{price:.2f}", self._size_text(volume)),
                    tags=(tag,),
                )

    def _draw(self):
        if self.window is None or not self.window.winfo_exists():
            return
        if self._bid_tree is None or self._ask_tree is None:
            return
        bids = self._maker_rows(self.books, "bid")
        asks = self._maker_rows(self.books, "ask")
        self._render_side(self._bid_tree, bids, descending=True)
        self._render_side(self._ask_tree, asks, descending=False)

        bid_prices = sorted(bids, reverse=True)
        ask_prices = sorted(asks)
        best_bid = bid_prices[0] if bid_prices else None
        best_ask = ask_prices[0] if ask_prices else None
        bid_total = sum(sum(bids[p].values()) for p in bid_prices[:self.max_levels])
        ask_total = sum(sum(asks[p].values()) for p in ask_prices[:self.max_levels])
        fmt = lambda value: f"${value:.4f}" if value is not None else "—"
        spread = best_ask - best_bid if best_ask is not None and best_bid is not None else None
        symbol = self.symbol_var.get().upper()
        if not bids and not asks:
            self.summary_var.set(f"{symbol}: no displayed depth")
            return
        self.summary_var.set(
            f"Best bid {fmt(best_bid)}    Best ask {fmt(best_ask)}    "
            f"Spread {fmt(spread)}    Bid depth {bid_total / 100:,.0f}    "
            f"Ask depth {ask_total / 100:,.0f}    "
            f"Bid tiers {len(bid_prices)}    Ask tiers {len(ask_prices)}"
        )

    def close(self):
        if self.on_symbol_changed:
            self.on_symbol_changed(None)
        window, self.window = self.window, None
        self.books.clear()
        self._bid_tree = self._ask_tree = None
        if window is not None:
            window.destroy()
