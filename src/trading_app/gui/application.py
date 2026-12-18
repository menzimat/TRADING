"""
gui/application.py

Main GUI composition root.

Responsibilities:
    - Create Tk application
    - Compose GUI components
    - Connect callbacks

Non-responsibilities:
    - Trading logic
    - Broker communication
    - Market data handling
"""

from __future__ import annotations

import logging
import re
import tkinter as tk
from tkinter import ttk, messagebox
from datetime import datetime, timedelta


from trading_app.gui.application_menus import (
    ApplicationMenus,
)

from trading_app.gui.table_renderer import (
    QuoteTable,
)

from trading_app.gui.status_bar import (
    StatusBar,
)

from trading_app.gui.trade_instruction_panel import (
    TradeInstructionPanel,
)

from trading_app.gui.momentum_table import (
    MomentumTable,
)
from trading_app.gui.charts import ChartWindowManager
from trading_app.gui.level2 import Level2Window
from trading_app.gui.level2_custom import Level2Window as MakerLevel2Window
from trading_app.gui.timesales import TimeSalesWindow
from trading_app.gui.market_hours import (
    CENTRAL,
    market_status,
    next_status_check,
)

from trading_app.gui.theme import (configure_dark_theme, DARK)

class TradingApplication:
    """
    Main trading GUI.

    The runtime layer creates this object.

    Example:

        gui = TradingApplication(
            on_order=processor.submit,
        )

        gui.run()

    """
    _SHIFT_SYMBOLS = {
        "!": "1",
        "@": "2",
        "#": "3",
        "$": "4",
        "%": "5",
        "^": "6",
        "&": "7",
        "*": "8",
        "(": "9",
        ")": "0",
    }

    def __init__(
        self,
        *,
        trading_config=None,
        trade_instruction_factory=None,
        hotkey_manager=None,
        get_quote=None,
        on_chart_history_request=None,
        on_order=None,
        on_instruction_submit=None,
        on_connect=None,
        on_disconnect=None,
        on_reload_symbols=None,
        on_exit=None,
        on_add_symbol=None,
        on_remove_symbol=None,
        resolve_instruction=None,
        on_refresh_positions=None,
        on_account_changed=None,
        on_ensure_symbol=None,
        on_flatten_position=None,
        on_simulation_changed=None,
        on_get_quote=None,
        on_realtime_trading_quotes_changed=None,
        on_level2_symbol_changed=None,
    ):
        self.on_order = on_order
        self.trading_config = trading_config
        self.hotkey_manager = hotkey_manager
        self.trade_instruction_factory = (
            trade_instruction_factory
        )
        self.get_quote = get_quote
        self.on_instruction_submit = (on_instruction_submit)
        self.on_connect = (on_connect)
        self.on_disconnect = (on_disconnect)
        self.on_reload_symbols = on_reload_symbols
        self.on_exit = on_exit
        self.on_add_symbol = on_add_symbol
        self.on_remove_symbol = on_remove_symbol
        self.resolve_instruction = resolve_instruction
        self.on_refresh_positions = on_refresh_positions
        self.on_account_changed = on_account_changed
        self.on_ensure_symbol = on_ensure_symbol
        self.on_flatten_position = on_flatten_position
        self.on_simulation_changed = on_simulation_changed
        self.on_get_quote = on_get_quote
        self.on_realtime_trading_quotes_changed = (
            on_realtime_trading_quotes_changed
        )
        self.on_level2_symbol_changed = on_level2_symbol_changed

        self.root = tk.Tk()
        chart_settings = getattr(trading_config, "charts", None)
        self.chart_manager = ChartWindowManager(
            self.root,
            buy_color=getattr(chart_settings, "buy_color", "green"),
            sell_color=getattr(chart_settings, "sell_color", "red"),
            indicator_settings=getattr(chart_settings, "indicators", {}),
            request_history=on_chart_history_request,
            get_quote=self.get_quote,
        )
        self.level2_window = Level2Window(
            self.root,
            lambda: self.quote_table.get_symbols() if hasattr(self, "quote_table") else [],
            lambda symbol: self._level2_symbol_changed(symbol, "standard"),
            settings=getattr(trading_config, "level2", None),
        )
        self.level2_custom_window = MakerLevel2Window(
            self.root,
            lambda: self.quote_table.get_symbols() if hasattr(self, "quote_table") else [],
            lambda symbol: self._level2_symbol_changed(symbol, "maker"),
            settings=getattr(trading_config, "level2", None),
        )
        self.timesales_window = None
        self._market_status_after_id = None
        self._market_close_watch_until = None

        self.root.title(
            "Schwab Trading Terminal"
        )

        self.root.geometry(
            "1400x800"
        )

        self.style = configure_dark_theme(self.root)

        self.logger = logging.getLogger(__name__)

        self._build_layout()

        self._build_menu()
        self.root.protocol("WM_DELETE_WINDOW", self._exit)
        self._refresh_market_status()
        self._schedule_market_status_update()


    # -------------------------------------------------------------
    # Construction
    # -------------------------------------------------------------

    def _configure_dark_theme(self):
        style = ttk.Style(self.root)

        # Use a theme that permits customization.
        style.theme_use("clam")

        colors = DARK

        self.root.configure(bg=colors["bg"])

        style.configure(
            ".",
            background=colors["bg"],
            foreground=colors["fg"],
        )

        style.configure(
            "TFrame",
            background=colors["bg"],
        )

        style.configure(
            "TLabel",
            background=colors["bg"],
            foreground=colors["fg"],
        )

        style.configure(
            "TButton",
            background=colors["surface2"],
            foreground=colors["fg"],
            bordercolor=colors["border"],
        )

        style.map(
            "TButton",
            background=[
                ("active", colors["select_bg"]),
                ("pressed", colors["select_bg"]),
            ],
            foreground=[
                ("active", colors["select_fg"]),
            ],
        )

        style.configure(
            "TEntry",
            fieldbackground=colors["entry_bg"],
            foreground=colors["fg"],
            insertcolor=colors["fg"],
        )

        style.configure(
            "TCombobox",
            fieldbackground=colors["entry_bg"],
            background=colors["surface2"],
            foreground=colors["fg"],
            arrowcolor=colors["fg"],
        )

        style.map(
            "TCombobox",
            fieldbackground=[
                ("readonly", colors["entry_bg"]),
            ],
            foreground=[
                ("readonly", colors["fg"]),
            ],
        )

        style.configure(
            "TCheckbutton",
            background=colors["bg"],
            foreground=colors["fg"],
        )

        style.configure(
            "TLabelFrame",
            background=colors["bg"],
            foreground=colors["fg"],
        )

        style.configure(
            "TLabelFrame.Label",
            background=colors["bg"],
            foreground=colors["fg"],
        )

    def _on_key_press(self, event):

        #
        # Ignore auto-repeat
        #

        if event.keysym in ("Shift_L", "Shift_R",
                            "Control_L", "Control_R",
                            "Alt_L", "Alt_R"):
            return

        if self.hotkey_manager is None:
            return

        self.hotkey_manager.handle_key_event(event)

    def attach_hotkey_manager(self, manager):
        self.hotkey_manager = manager
        self.root.bind_all("<KeyPress>", self._on_key_press)

    def debug_key(self, event):
        print(
            f"keysym={event.keysym!r} "
            f"keycode={event.keycode} "
            f"char={event.char!r} "
            f"state=0x{event.state:04x}"
        )


    def _build_layout(self):

        self.root.columnconfigure(
            0,
            weight=1,
        )

        self.root.rowconfigure(
            0,
            weight=1,
        )


        main = ttk.Frame(
            self.root
        )

#       self.root.bind_all("<KeyPress>", self.debug_key)

        main.grid(
            row=0,
            column=0,
            sticky="nsew",
        )


        main.columnconfigure(
            0,
            weight=3,
        )

        main.columnconfigure(
            1,
            weight=1,
        )


        main.rowconfigure(
            0,
            weight=1,
        )


        #
        # Quote table
        #

        

        left = ttk.Panedwindow(
            main,
            orient="vertical",
        )

        left.grid(
            row=0,
            column=0,
            sticky="nsew",
        )


        self.momentum_table = MomentumTable(
            left
        )

        self.quote_table = QuoteTable(
                    left,
                    period_seconds=self.momentum_table.period_seconds,
                    on_chart=self._open_chart,
                    on_select=
                        self._symbol_selected,
                    on_delete=
                        self._remove_symbol,
                )

        left.add(
            self.quote_table.widget(),
            weight=3,
        )
        left.add(
            self.momentum_table.widget(),
            weight=1,
        )

        #
        # Order panel
        #

        self.trade_instruction_panel = TradeInstructionPanel(
            main,
            on_submit=
                self._trade_instruction_submit,

            on_symbol_entered=
                self._add_symbol,

            on_account_changed=
                self._account_changed,

            resolve_instruction=
                self.resolve_instruction,

            on_get_quote=
                self.on_get_quote,
            on_realtime_quotes_changed=(
                self.on_realtime_trading_quotes_changed
            ),

            trading_config=
                self.trading_config,

            trade_instruction_factory=
                self.trade_instruction_factory,
        )

        self.attach_hotkey_manager(self.hotkey_manager)

        self.trade_instruction_panel.widget().grid(
            row=0,
            column=1,
            sticky="nsew",
            padx=5,
        )

        self.trade_instruction_panel.load_templates()


        #
        # Status bar
        #

        self.status_bar = StatusBar(
            self.root, on_simulation_changed=self._simulation_changed
        )

        self.status_bar.widget().grid(
            row=1,
            column=0,
            sticky="ew",
        )


    def _build_menu(self):

        self.menus = ApplicationMenus(
            self.root,

            on_connect=
                self._connect,

            on_disconnect=
                self._disconnect,
            
            on_flatten_position=self._flatten_position,

            on_exit=
                self._exit,

            on_about=
                self._about,

            on_refresh=
                self._refresh_positions,

            on_reload_symbols=
                self._reload_symbols,

            on_level2=self._open_level2,
            on_level2_custom=self._open_level2_custom,
            on_timesales=self._open_timesales,
        )

    def _level2_symbol_changed(self, symbol, source="standard"):
        peers = {
            "standard": (self.level2_custom_window, self.timesales_window),
            "maker": (self.level2_window, self.timesales_window),
            "timesales": (self.level2_window, self.level2_custom_window),
        }.get(source, (self.level2_window, self.level2_custom_window,
                       self.timesales_window))
        if symbol:
            for peer in peers:
                if peer is None:
                    continue
                if isinstance(peer, TimeSalesWindow):
                    if peer.window.winfo_exists():
                        peer.select_symbol(symbol, notify=False)
                else:
                    peer.symbol_var.set(symbol)
                    peer.books.clear()
                    peer._draw()
            if (self.timesales_window is not None
                    and self.timesales_window.window.winfo_exists()):
                cached = self.quote_table.row_cache.get(symbol)
                if cached is not None:
                    self.timesales_window.apply_quote(symbol, cached)
        else:
            candidates = (
                (self.level2_custom_window, self.timesales_window)
                if source == "standard" else
                (self.level2_window, self.timesales_window)
                if source == "maker" else ()
            )
            for peer in candidates:
                if peer.window is not None and peer.window.winfo_exists():
                    symbol = (peer.selected_symbol if isinstance(peer, TimeSalesWindow)
                              else peer.symbol_var.get().strip().upper())
                    if symbol:
                        break
        if self.on_level2_symbol_changed:
            self.on_level2_symbol_changed(symbol)

    def _open_level2(self):
        symbol = self.quote_table.get_selected_symbol() or self.get_selected_symbol()
        if not symbol:
            symbols = self.quote_table.get_symbols()
            symbol = symbols[0] if symbols else None
        self.level2_window.open(symbol)

    def _open_level2_custom(self):
        symbol = self.quote_table.get_selected_symbol() or self.get_selected_symbol()
        if not symbol:
            symbols = self.quote_table.get_symbols()
            symbol = symbols[0] if symbols else None
        self.level2_custom_window.open(symbol)

    def _open_timesales(self):
        if (self.timesales_window is None
                or not self.timesales_window.window.winfo_exists()):
            self.timesales_window = TimeSalesWindow(
                self.root,
                symbols_provider=lambda: self.quote_table.get_symbols(),
                on_symbol_changed=lambda symbol: self._level2_symbol_changed(
                    symbol, "timesales"
                ),
            )
            symbol = self.timesales_window.selected_symbol
            quote = self.quote_table.row_cache.get(symbol) if symbol else None
            if quote is not None:
                self.timesales_window.apply_quote(symbol, quote)
        else:
            self.timesales_window.window.deiconify()
            self.timesales_window.window.lift()
            self.timesales_window.refresh_symbols()

    def apply_level2_updates(self, updates):
        self.level2_window.apply_updates(updates)
        self.level2_custom_window.apply_updates(updates)

    def set_level2_connection(self, state):
        self.level2_window.set_connection(state)
        self.level2_custom_window.set_connection(state)


    # -------------------------------------------------------------
    # GUI callbacks
    # -------------------------------------------------------------

    def _update_execution_indicator(self, enabled):
        if enabled:
            self.logger.debug("***** SIMULATION MODE ENABLED *****\n"
                "Orders will NOT be transmitted to Schwab.")

            self.status_bar.set_execution_mode(enabled)
            self.logger.debug(f"SIMULATION ENABLED: {enabled}")
        else:
            self.logger.debug(f"***** LIVE TRADING ENABLED {enabled}*****")
            if not messagebox.askyesno(
                "Enable Live Trading",
                "Simulation Mode will be disabled.\n\n"
                "REAL orders will be sent to Schwab.\n\n"
                "Continue?"
            ):
                self.logger.debug(f"***** LIVE TRADING REJECTED ? {enabled}*****")
                self.status_bar.set_execution_mode(tk.BooleanVar(value=True))
                return

            self.logger.debug("***** LIVE TRADING ENABLED2 *****")
            self.status_bar.set_execution_mode(enabled)
            

    def _simulation_changed(self, enabled):

        self.logger.debug(f"_simulation_changed: {enabled}")
        if self.on_simulation_changed:
            self.on_simulation_changed(enabled)

        self._update_execution_indicator(enabled)
            
        

    def set_accounts(
        self,
        accounts,
        default_account_number,
    ):
        self.logger.debug("APPLICATION set_accounts: %s", accounts)
        self.trade_instruction_panel.set_accounts(accounts, default_account_number)

    def _symbol_selected(
        self,
        symbol,
    ):

        self.logger.debug("APPLICATION: selected symbol: %s", symbol,)

        #
        # Change panel context first
        #

        self.trade_instruction_panel.set_symbol(
            symbol
        )


        #
        # Load most recent cached quote
        #

        if self.on_get_quote:

            quote = self.on_get_quote(
                symbol
            )
            self.logger.debug("Cached quote for %s", symbol)

            if quote is not None:

                self.trade_instruction_panel.set_quote(
                    quote
                )

            else:

                #
                # No cached quote exists.
                # Clear stale values from previous symbol.
                #

                self.trade_instruction_panel.clear_quote()
                
    def get_selected_symbol(self):
        return (
            self.trade_instruction_panel
            .get_symbol()
        )

    def _trade_instruction_submit(
        self,
        instruction,
    ):
        """
        Receive TradeInstruction from GUI.

        The GUI does not know about:
            - Runtime
            - Broker
            - OrderRequest
        """

        if self.on_instruction_submit:

            self.on_instruction_submit(
                instruction
            )

    def _add_symbol(self, symbol):
        """Add a symbol typed in the trade panel to the watchlist and table."""

        symbol = symbol.strip().upper()

        if not symbol or symbol == "-":
            return

        if not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,9}", symbol):
            self.status_bar.set_message(
                "Invalid symbol. Use 1–10 letters, numbers, dots, or hyphens."
            )
            self.logger.warning("Rejected invalid manually entered symbol: %r", symbol)
            return

        if self.quote_table.find_symbol(symbol):
            self.quote_table.select_symbol(symbol)
            return

        if self.on_add_symbol and not self.on_add_symbol(symbol):
            self.status_bar.set_message(
                f"Could not add {symbol}. Check its watchlist or connection, then retry."
            )
            self.logger.warning("Manual symbol add rejected for %s", symbol)
            return

        if self.quote_table.add_symbol(symbol):
            self.quote_table.select_symbol(symbol)
            self.status_bar.set_message(f"Adding {symbol}…")
            self._sync_chart_symbols()
        else:
            self.status_bar.set_message(f"Could not create a table row for {symbol}.")
            self.logger.error("Table rejected manual symbol row for %s", symbol)

    def symbol_add_failed(self, symbol, error=None):
        """Remove a placeholder whose market-data subscription failed."""

        self.quote_table.remove_symbol(symbol)
        self._sync_chart_symbols()
        if self.trade_instruction_panel.selected_symbol == symbol.upper():
            self.trade_instruction_panel.set_symbol(None)
        self.status_bar.set_message(
            f"Could not subscribe to {symbol}; row removed. Correct the symbol or "
            "check the connection, then enter it again to retry."
        )
        self.logger.error("Subscription failed for manually added symbol %s: %s", symbol, error)

    def _remove_symbol(self, symbol):
        """Remove a table symbol and its market-data subscription."""

        if self.on_remove_symbol and not self.on_remove_symbol(symbol):
            return

        self.quote_table.remove_symbol(symbol)
        self._sync_chart_symbols()

        if self.trade_instruction_panel.selected_symbol == symbol.upper():
            self.trade_instruction_panel.set_symbol(None)
    
    def _order_request(
        self,
        request,
    ):

        if self.on_order:

            self.on_order(
                request
            )


    def _connect(self):

        if self.on_connect:

            self.on_connect()


    def _disconnect(self):

        if self.on_disconnect:

            self.on_disconnect()

    def _reload_symbols(self):
        if self.on_reload_symbols:
            self.on_reload_symbols()

    def _exit(self):
        if self.on_exit:
            self.on_exit()
        else:
            self.shutdown()


    def _flatten_position(self):

        symbol = self.quote_table.get_selected_symbol()

        if not symbol:
            return

        self.on_flatten_position(symbol)

    def _about(self):

        messagebox.showinfo(
            "About",
            "Schwab Trading Terminal",
        )

    def _refresh_positions(self):
        if self.on_refresh_positions:
            self.on_refresh_positions()

    def _account_changed(
        self,
        account_hash: str | None,
    ):
        """
        Notify the runtime that the selected account changed.

        The runtime owns the authoritative selected-account state
        and is responsible for refreshing the displayed positions.
        """

        if (
            self.on_account_changed
            and account_hash is not None
        ):
            self.on_account_changed(
                account_hash
            )

    # -------------------------------------------------------------
    # Public API used by runtime
    # -------------------------------------------------------------

    def update_scanner(
        self,
        scanner_data,
    ):
        """
        Update momentum scanner display.

        Called from runtime after SCANNER_UPDATED 
        event.
        """
        self.logger.debug(
                "GUI received %d scanner symbols",
                len(scanner_data),
            )
        
        self.momentum_table.update_scanner(
            scanner_data
        )
        self.quote_table.update_scanner_metrics(scanner_data)


    def update_quote(
        self,
        symbol,
        quote,
    ):
        self.logger.debug("GUI: %s", symbol)
        self.quote_table.update_quote(
            symbol,
            quote,
        )
        #
        # Only update trade panel
        # if it is watching this symbol.
        #
        if (
            self.trade_instruction_panel.selected_symbol
            == symbol
        ):
            self.trade_instruction_panel.set_quote(
                quote
            )
        self.chart_manager.update_quote(symbol, quote)
        if (self.timesales_window is not None
                and self.timesales_window.window.winfo_exists()):
            self.timesales_window.apply_quote(symbol, quote)
        if symbol.upper() not in self.chart_manager._symbols:
            self._sync_chart_symbols()

    def update_quote_volume_metric(self, symbol, volume_change_60s):
        self.quote_table.update_volume_change_60s(symbol, volume_change_60s)

    def update_trading_panel_quote(self, symbol, quote):
        """Update the trade panel without redrawing the QuoteTable."""
        if self.trade_instruction_panel.selected_symbol == symbol:
            self.trade_instruction_panel.set_quote(quote)

    def update_positions(self, quantities):

        if not quantities:
            return
        
        for symbol, quantity in quantities.items():
            self.on_ensure_symbol(symbol)
            self.quote_table.update_position(
                symbol,
                quantity,
            )
        self._sync_chart_symbols()

    def replace_symbols(self, symbols, positions=None):
        """Rebuild QuoteTable from current complete quotes after reload."""

        positions = (
            dict(self.quote_table.position_cache)
            if positions is None
            else dict(positions)
        )
        existing_quotes = dict(self.quote_table.row_cache)
        self.quote_table.clear()
        self.quote_table.position_cache.update(positions)

        # Position symbols must remain visible/actionable even when they were
        # not in either ticker file.  Prefer StateEngine's latest quote cache;
        # the pre-reload row cache covers the short event-queue race before a
        # fresh streaming update is delivered.
        refreshed_symbols = list(dict.fromkeys([*symbols, *positions]))
        for symbol in refreshed_symbols:
            quote = self.get_quote(symbol) if self.get_quote else None
            quote = quote or existing_quotes.get(symbol)
            if self._has_complete_quote(quote):
                self.quote_table.update_quote(symbol, quote)

        self.trade_instruction_panel.set_symbol(None)
        self._sync_chart_symbols()

    def _sync_chart_symbols(self):
        self.chart_manager.set_symbols(self.quote_table.get_symbols())
        self.level2_window.refresh_symbols()
        self.level2_custom_window.refresh_symbols()
        if (self.timesales_window is not None
                and self.timesales_window.window.winfo_exists()):
            self.timesales_window.refresh_symbols()

    def apply_chart_history(self, symbol, session_day, payload=None, error=None):
        self.chart_manager.apply_symbol_history(
            symbol,
            session_day,
            payload,
            error,
        )

    @staticmethod
    def _has_complete_quote(quote):
        if quote is None:
            return False

        for field in ("last", "bid", "ask", "volume"):
            value = quote.get(field) if isinstance(quote, dict) else getattr(quote, field, None)
            if value is None or value == "":
                return False
        return True

    def set_connection_status(
        self,
        status,
    ):

        self.status_bar.set_connection(
            status
        )

    def _open_chart(self, symbol):
        quote = self.get_quote(symbol) if self.get_quote else None
        try:
            self.chart_manager.open_symbol(
                symbol,
                quote,
                self.quote_table.get_symbols(),
            )
        except Exception:
            self.logger.exception("Unable to open candlestick chart for %s", symbol)
            self.status_bar.set_message(f"Unable to open chart for {symbol}.")


    def set_market_status(
        self,
        status,
    ):

        self.status_bar.set_market_state(
            status
        )

    def _refresh_market_status(self):
        self.set_market_status(market_status())

    def _schedule_market_status_update(self):
        event_time, close_time = next_status_check()
        self._market_close_watch_until = close_time
        delay_ms = max(
            1,
            int((event_time - datetime.now(CENTRAL)).total_seconds() * 1000),
        )
        self._market_status_after_id = self.root.after(
            delay_ms,
            self._market_status_timer_fired,
        )

    def _market_status_timer_fired(self):
        self._market_status_after_id = None
        self._refresh_market_status()

        close_time = self._market_close_watch_until
        now = datetime.now(CENTRAL)
        if close_time is not None and now < close_time + timedelta(minutes=1):
            self._market_status_after_id = self.root.after(
                30_000,
                self._market_status_timer_fired,
            )
            return

        self._market_close_watch_until = None
        self._schedule_market_status_update()


    def run(self):

        self.root.mainloop()


    def shutdown(self):

        self.chart_manager.shutdown()
        if self.level2_window.window is not None:
            self.level2_window.close()
        if self.level2_custom_window.window is not None:
            self.level2_custom_window.close()
        if (self.timesales_window is not None
                and self.timesales_window.window.winfo_exists()):
            self.timesales_window.close()

        if self._market_status_after_id is not None:
            try:
                self.root.after_cancel(self._market_status_after_id)
            except tk.TclError:
                pass
            self._market_status_after_id = None

        self.root.destroy()
