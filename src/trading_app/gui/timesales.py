"""
timesales.py

Standalone Tkinter Time & Sales window for the Schwab trading application.

Integration contract
--------------------
    window = TimeSalesWindow(
        root,
        symbols_provider=lambda: current_symbols,
        on_symbol_changed=optional_callback,
    )

    # Call on the Tk main thread for each normalized LEVELONE_EQUITIES update:
    window.apply_quote(symbol, quote)

Expected normalized quote keys:
    bid, ask, last, last_size, trade_time, last_exchange

The current application parser does not yet pass last_size, trade_time, or
last_exchange. See the integration notes accompanying this module.

Important data limitation:
This is a best-effort print display built from LEVELONE_EQUITIES quote updates.
It is NOT a complete consolidated Time & Sales tape. Multiple executions can
occur between quote updates, and Schwab's TIMESALE_EQUITY subscription was
reported unavailable in the supplied project investigation.
"""

from __future__ import annotations

import math
import tkinter as tk
from tkinter import ttk
from datetime import datetime, timezone
from collections.abc import Callable, Iterable


# ---------------------------------------------------------------------------
# Dark-mode palette and trade classification colors
# ---------------------------------------------------------------------------

COLORS = {
    "window": "#1e1e1e",
    "panel": "#252526",
    "panel2": "#2d2d30",
    "border": "#3f3f46",
    "text": "#d4d4d4",
    "muted": "#9d9d9d",
    "table": "#181818",
    "heading": "#2d2d30",
    "white": "#ffffff",

    # User-defined trade classification:
    "bid_text": "#ff3333",       # trade exactly at bid
    "below_bid_bg": "#ff0000",   # trade below bid
    "ask_text": "#00e676",       # trade exactly at ask
    "above_ask_bg": "#00e676",   # trade above ask
    "inside_text": "#ffffff",    # trade between bid and ask
    "irregular_text": "#ff9800",
}


def _number(value):
    """Return a finite float, or None for missing/invalid values."""
    try:
        if value is None or value == "":
            return None
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError, OverflowError):
        return None


def _timestamp_text(value) -> str:
    """
    Format Schwab TRADE_TIME_MILLIS / trade_time as local display time.
    Accepts epoch milliseconds, epoch seconds, datetime, or ISO text.
    """
    if value is None or value == "":
        return ""

    try:
        if isinstance(value, datetime):
            dt = value
        elif isinstance(value, (int, float)) or str(value).strip().isdigit():
            stamp = float(value)
            if stamp > 10_000_000_000:
                stamp /= 1000.0
            dt = datetime.fromtimestamp(stamp).astimezone()
        else:
            raw = str(value).strip()
            try:
                dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                if dt.tzinfo is not None:
                    dt = dt.astimezone()
            except ValueError:
                return raw
        return dt.strftime("%H:%M:%S.%f")[:-3]
    except (ValueError, TypeError, OSError, OverflowError):
        return str(value)


class TimeSalesWindow:
    """
    Independent Time & Sales Toplevel.

    Public methods:
        refresh_symbols()
        set_symbols(symbols)
        select_symbol(symbol)
        apply_quote(symbol, quote)
        close()

    All public methods that touch widgets must be called on Tk's main thread.
    """

    def __init__(
        self,
        root: tk.Misc,
        symbols_provider: Callable[[], Iterable[str]] | None = None,
        on_symbol_changed: Callable[[str], None] | None = None,
        *,
        max_rows: int = 500,
        title: str = "Time & Sales",
    ):
        self.root = root
        self.symbols_provider = symbols_provider
        self.on_symbol_changed = on_symbol_changed
        self.max_rows = max(20, int(max_rows))
        self._symbols: list[str] = []
        self._selected_symbol: str | None = None
        self._quotes: dict[str, dict] = {}
        self._last_trade_signature: dict[str, tuple] = {}
        self._paused = False

        self.window = tk.Toplevel(root)
        self.window.title(title)
        self.window.configure(bg=COLORS["window"])
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.minsize(430, 300)

        self._build_ui()
        self.refresh_symbols()

    @property
    def selected_symbol(self) -> str | None:
        return self._selected_symbol

    def _build_ui(self):
        outer = tk.Frame(self.window, bg=COLORS["window"], padx=8, pady=8)
        outer.pack(fill="both", expand=True)

        top = tk.Frame(
            outer, bg=COLORS["panel"], highlightbackground=COLORS["border"],
            highlightthickness=1, padx=8, pady=7,
        )
        top.pack(fill="x")

        tk.Label(
            top, text="SYMBOL", bg=COLORS["panel"], fg=COLORS["muted"],
            font=("TkDefaultFont", 8, "bold"),
        ).pack(side="left", padx=(0, 6))

        self.symbol_var = tk.StringVar()
        self.symbol_combo = ttk.Combobox(
            top, textvariable=self.symbol_var, state="readonly", width=10,
        )
        self.symbol_combo.pack(side="left", padx=(0, 12))
        self.symbol_combo.bind("<<ComboboxSelected>>", self._on_combo_selected)

        tk.Label(
            top, text="LAST", bg=COLORS["panel"], fg=COLORS["muted"],
            font=("TkDefaultFont", 8, "bold"),
        ).pack(side="left", padx=(0, 5))

        self.last_label = tk.Label(
            top, text="—", bg=COLORS["panel"], fg=COLORS["text"],
            font=("TkDefaultFont", 13, "bold"), width=9, anchor="w",
        )
        self.last_label.pack(side="left", padx=(0, 14))

        self.bid_label = tk.Label(
            top, text="BID  —", bg=COLORS["panel"], fg=COLORS["bid_text"],
            font=("TkDefaultFont", 10, "bold"), anchor="w",
        )
        self.bid_label.pack(side="left", padx=(0, 12))

        self.ask_label = tk.Label(
            top, text="ASK  —", bg=COLORS["panel"], fg=COLORS["ask_text"],
            font=("TkDefaultFont", 10, "bold"), anchor="w",
        )
        self.ask_label.pack(side="left", padx=(0, 8))

        self.pause_button = ttk.Button(
            top, text="Pause", command=self._toggle_pause, width=8,
        )
        self.pause_button.pack(side="right")

        table_frame = tk.Frame(outer, bg=COLORS["window"])
        table_frame.pack(fill="both", expand=True, pady=(8, 0))

        columns = ("time", "price", "size")
        self.tree = ttk.Treeview(
            table_frame, columns=columns, show="headings",
            style="TimeSales.Treeview", selectmode="browse",
        )
        self.tree.heading("time", text="Time")
        self.tree.heading("price", text="Price")
        self.tree.heading("size", text="Size")
        self.tree.column("time", width=135, minwidth=110, anchor="center", stretch=True)
        self.tree.column("price", width=115, minwidth=90, anchor="e", stretch=True)
        self.tree.column("size", width=90, minwidth=70, anchor="e", stretch=True)

        scrollbar = ttk.Scrollbar(
            table_frame, orient="vertical", command=self.tree.yview,
        )
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        self.tree.tag_configure(
            "at_bid", foreground=COLORS["bid_text"], background=COLORS["table"],
        )
        self.tree.tag_configure(
            "below_bid", foreground=COLORS["white"], background=COLORS["below_bid_bg"],
        )
        self.tree.tag_configure(
            "at_ask", foreground=COLORS["ask_text"], background=COLORS["table"],
        )
        self.tree.tag_configure(
            "above_ask", foreground=COLORS["window"], background=COLORS["above_ask_bg"],
        )
        self.tree.tag_configure(
            "inside", foreground=COLORS["inside_text"], background=COLORS["table"],
        )
        self.tree.tag_configure(
            "irregular", foreground=COLORS["irregular_text"], background=COLORS["table"],
        )

        self.status_var = tk.StringVar(value="Waiting for trade updates")
        tk.Label(
            outer, textvariable=self.status_var, bg=COLORS["window"],
            fg=COLORS["muted"], anchor="w", font=("TkDefaultFont", 8),
        ).pack(fill="x", pady=(5, 0))

        style = ttk.Style(self.window)
        style.configure(
            "TimeSales.Treeview",
            background=COLORS["table"], foreground=COLORS["text"],
            fieldbackground=COLORS["table"], rowheight=23,
            bordercolor=COLORS["border"],
        )
        style.map(
            "TimeSales.Treeview",
            background=[("selected", "#264f78")],
            foreground=[("selected", COLORS["white"])],
        )
        style.configure(
            "TimeSales.Treeview.Heading",
            background=COLORS["heading"], foreground=COLORS["text"],
            relief="flat", padding=(5, 5),
        )
        style.map(
            "TimeSales.Treeview.Heading",
            background=[("active", "#264f78")],
            foreground=[("active", COLORS["white"])],
        )
        style.configure(
            "TCombobox",
            fieldbackground=COLORS["panel2"], background=COLORS["panel2"],
            foreground=COLORS["text"], arrowcolor=COLORS["text"],
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", COLORS["panel2"])],
            foreground=[("readonly", COLORS["text"])],
        )
        style.configure(
            "TButton", background=COLORS["panel2"], foreground=COLORS["text"],
        )

    def refresh_symbols(self):
        symbols = []
        if self.symbols_provider is not None:
            try:
                symbols = list(self.symbols_provider() or [])
            except Exception:
                symbols = []
        self.set_symbols(symbols)

    def set_symbols(self, symbols: Iterable[str]):
        normalized = sorted({
            str(symbol).strip().upper()
            for symbol in (symbols or [])
            if str(symbol).strip()
        })
        self._symbols = normalized
        self.symbol_combo["values"] = normalized

        if self._selected_symbol not in normalized:
            self.select_symbol(normalized[0] if normalized else None)
        elif self._selected_symbol:
            self.symbol_var.set(self._selected_symbol)

    def select_symbol(self, symbol: str | None, *, notify: bool = True):
        symbol = str(symbol).strip().upper() if symbol else None
        changed = symbol != self._selected_symbol
        self._selected_symbol = symbol
        self.symbol_var.set(symbol or "")
        if changed:
            self.clear()
            if symbol:
                self._last_trade_signature.pop(symbol, None)
        self._render_header()
        self._render_status()

        if notify and symbol and self.on_symbol_changed:
            self.on_symbol_changed(symbol)

    def _on_combo_selected(self, _event=None):
        self.select_symbol(self.symbol_var.get())

    def _toggle_pause(self):
        self._paused = not self._paused
        self.pause_button.configure(text="Resume" if self._paused else "Pause")
        self._render_status()

    def _render_status(self):
        if self._paused:
            self.status_var.set("Paused — incoming updates are ignored")
        elif self._selected_symbol:
            self.status_var.set(
                f"{self._selected_symbol}  |  LEVELONE_EQUITIES last-trade updates"
            )
        else:
            self.status_var.set("No symbols available")

    @staticmethod
    def _classify(price: float, bid: float | None, ask: float | None) -> str:
        # An absent, locked, or crossed market is not reliable for side tagging.
        if bid is None or ask is None or bid <= 0 or ask <= 0 or bid >= ask:
            return "irregular"
        if price < bid:
            return "below_bid"
        if math.isclose(price, bid, rel_tol=0.0, abs_tol=1e-8):
            return "at_bid"
        if price > ask:
            return "above_ask"
        if math.isclose(price, ask, rel_tol=0.0, abs_tol=1e-8):
            return "at_ask"
        if bid < price < ask:
            return "inside"
        return "irregular"

    def _render_header(self):
        symbol = self._selected_symbol
        quote = self._quotes.get(symbol, {}) if symbol else {}
        bid = _number(quote.get("bid"))
        ask = _number(quote.get("ask"))
        last = _number(quote.get("last"))

        self.bid_label.configure(
            text=f"BID  {bid:.4f}" if bid is not None else "BID  —",
        )
        self.ask_label.configure(
            text=f"ASK  {ask:.4f}" if ask is not None else "ASK  —",
        )

        if last is None:
            self.last_label.configure(text="—", fg=COLORS["text"])
        else:
            tag = self._classify(last, bid, ask)
            fg = {
                "at_bid": COLORS["bid_text"],
                "below_bid": COLORS["white"],
                "at_ask": COLORS["ask_text"],
                "above_ask": COLORS["window"],
                "inside": COLORS["inside_text"],
                "irregular": COLORS["irregular_text"],
            }[tag]
            bg = {
                "below_bid": COLORS["below_bid_bg"],
                "above_ask": COLORS["above_ask_bg"],
            }.get(tag, COLORS["panel"])
            self.last_label.configure(text=f"{last:.4f}", fg=fg, bg=bg)

    def apply_quote(self, symbol: str, quote: dict):
        """
        Apply one normalized L1 update.

        quote keys accepted:
            bid, ask, last, last_size, trade_time, last_exchange

        Updates to bid/ask refresh the header. A row is added only when a
        distinct last-trade signature is received and last_size is positive.
        """
        if not isinstance(quote, dict):
            return

        symbol = str(symbol or quote.get("symbol") or "").strip().upper()
        if not symbol:
            return

        current = self._quotes.setdefault(symbol, {})
        for key in ("bid", "ask", "last", "last_size", "trade_time", "last_exchange"):
            if key in quote and quote[key] is not None:
                current[key] = quote[key]

        if symbol != self._selected_symbol:
            return

        self._render_header()

        if self._paused:
            return

        price = _number(quote.get("last"))
        size = _number(quote.get("last_size"))
        trade_time = quote.get("trade_time")
        exchange = quote.get("last_exchange")

        # A quote-only update must not be misrepresented as a new execution.
        if price is None or size is None or size <= 0:
            return

        signature = (price, size, str(trade_time), str(exchange))
        if self._last_trade_signature.get(symbol) == signature:
            return
        self._last_trade_signature[symbol] = signature

        bid = _number(current.get("bid"))
        ask = _number(current.get("ask"))
        tag = self._classify(price, bid, ask)

        # If Schwab does not supply a usable trade timestamp, show local
        # receipt time rather than inventing an exchange execution time.
        timestamp = _timestamp_text(trade_time)
        if not timestamp:
            timestamp = datetime.now().astimezone().strftime("%H:%M:%S.%f")[:-3]

        self.tree.insert(
            "", 0,
            values=(timestamp, f"{price:.4f}", f"{int(size):,}"),
            tags=(tag,),
        )

        children = self.tree.get_children("")
        if len(children) > self.max_rows:
            for item in children[self.max_rows:]:
                self.tree.delete(item)

        self.status_var.set(
            f"{symbol}  |  {len(self.tree.get_children(''))} displayed updates"
            + (f"  |  exchange {exchange}" if exchange not in (None, "") else "")
        )

    def clear(self):
        for item in self.tree.get_children(""):
            self.tree.delete(item)

    def close(self):
        if self.window.winfo_exists():
            self.window.destroy()
