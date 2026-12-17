"""
engine/runtime.py

Runtime coordinator.

Responsibilities:

    - Own asyncio event loop thread
    - Start backend async services
    - Consume EventBus events
    - Bridge async world -> Tk world
    - Submit GUI commands into EventBus

Does NOT:

    - Own trading logic
    - Own broker API logic
    - Own GUI widgets
"""

from __future__ import annotations

import asyncio
import threading
import queue
import math
from dataclasses import replace
from typing import Optional
import logging
import re
import threading
from datetime import datetime, time as datetime_time, timedelta
from zoneinfo import ZoneInfo

from trading_app.bus import (
    CommandEvent,
    CommandType,
    SystemEvent,
)

from trading_app.models.order import OrderType, Side
from trading_app.trading_config import PriceBasis, QuantityType
from trading_app.scanner.scanner_engine import ScannerEngine
from trading_app.services.price_calculator import PriceCalculator

logger = logging.getLogger(__name__)


class Runtime:
    """
    Async runtime coordinator.

    One instance owned by Engine.
    """

    def __init__(
        self,
        *,
        bus,
        streamer,
        command_processor,
        state_engine,
        order_factory=None,
        account_list=None,
        trading_config=None,
        trade_instruction_factory=None,
    ):

        self.bus = bus

        self.streamer = streamer

        self.command_processor = (
            command_processor
        )

        self.state_engine = (
            state_engine
        )

        self.scanner_state = self.state_engine.scanner_state

        self.order_factory = order_factory
        self.trade_instruction_factory = trade_instruction_factory

        #
        # Assigned after construction
        #

        self.gui = None


        #
        # Async runtime state
        #

        self.loop = None

        self.thread = None

        self.running = False
        self.streamer_task = None

        self.hotkeys_enabled = False

        self.simulation_mode = True

        #
        # Async -> GUI bridge
        #

        self.gui_queue = queue.Queue(maxsize=5000)
        self.gui_critical_queue = queue.Queue(maxsize=500)
        self.gui_events_per_poll = 250

        # The quote table deliberately uses the normal GUI polling cadence.
        # When enabled, this one-slot queue gives the Trade Instruction panel
        # the newest Schwab quote without making Treeview redraw for every tick.
        self.realtime_trading_quotes = False
        self.realtime_quote_queue = queue.Queue(maxsize=1)
        self.realtime_quote_poll_ms = 5
        self._chart_history_pending = set()
        self._chart_history_requested = set()
        self._chart_history_lock = threading.Lock()
        self._chart_history_semaphore = None
        self._level2_lock = threading.Lock()
        self._level2_symbol = None
        self._level2_latest = {}

        self.trading_config = trading_config

        #self.account_list is a dictionary of the account numbers loaded from the
        #secure database. { "brokerage_account": "12345678", "hsa_account": "87654321" }
        #The DEFAULT account to use will be determines based on which account name is
        #listed in the trading.yaml file default account entry: brokerage_account or hsa_account.

        self.account_list = account_list
        self.accounts = []
        self.selected_account_hash = None

        self.scanner_engine = ScannerEngine( self.bus, self.scanner_state,)

    def _enqueue_gui_event(self, event):
        """Keep status and order events ahead of high-rate display updates."""
        critical_names = {
            "ORDER_SUBMITTED", "ORDER_ACCEPTED", "ORDER_REJECTED",
            "CONNECTED", "DISCONNECTED", "STREAM_ERROR",
            "ACCOUNTS_LOADED", "POSITIONS_UPDATED", "SYMBOL_ADD_FAILED",
            "SYMBOL_ADD_SUCCEEDED", "SYMBOLS_RELOADED",
            "CHART_HISTORY_READY",
        }
        critical = (
            isinstance(event, SystemEvent)
            and event.name in critical_names
        )
        target = self.gui_critical_queue if critical else self.gui_queue
        target.put_nowait(event)

    def set_simulation_mode(self, enabled):
        self.simulation_mode = enabled

    def set_realtime_trading_quotes(self, enabled: bool):
        """Enable low-latency quote redraws for the Trade Instruction panel."""

        self.realtime_trading_quotes = bool(enabled)
        if not self.realtime_trading_quotes:
            self._clear_realtime_quote_queue()

    def _clear_realtime_quote_queue(self):
        while True:
            try:
                self.realtime_quote_queue.get_nowait()
            except queue.Empty:
                return

    def _queue_realtime_quote(self, payload):
        """Keep only the newest quote; old ticks are never useful to an order panel."""

        try:
            self.realtime_quote_queue.put_nowait(payload)
        except queue.Full:
            try:
                self.realtime_quote_queue.get_nowait()
            except queue.Empty:
                pass
            try:
                self.realtime_quote_queue.put_nowait(payload)
            except queue.Full:
                pass

    @property
    def live_trading(self):

        return not self.simulation_mode
    
    def on_simulation_changed(self, enabled ):
        logger.debug(f"RUNTIME on_simulation_changed: {enabled}")
        self.set_simulation_mode(enabled)

        

    # ==========================================================
    # GUI Attachment
    # ==========================================================

    def attach_gui(
        self,
        gui,
    ):

        self.gui = gui

    def set_level2_symbol(self, symbol):
        """Select the one symbol whose book is forwarded to the GUI."""
        symbol = str(symbol).strip().upper() if symbol else None
        self._level2_symbol = symbol
        self.streamer.set_level2_target(symbol)
        with self._level2_lock:
            self._level2_latest.clear()
        loop = self.loop
        if loop is not None and loop.is_running():
            asyncio.run_coroutine_threadsafe(
                self.streamer.update_level2_symbol(symbol), loop
            )

    def request_chart_history(self, symbol, session_day):
        """Fetch daily and current-session minute bars on the shared async client."""
        symbol = str(symbol).strip().upper()
        session_day = session_day.isoformat() if hasattr(session_day, "isoformat") else str(session_day)
        key = (symbol, session_day)
        with self._chart_history_lock:
            if key in self._chart_history_requested:
                return
            self._chart_history_requested.add(key)
            loop = self.loop
            if loop is None or not loop.is_running():
                self._chart_history_pending.add(key)
                return
        self._submit_chart_history(key, loop)

    def _submit_chart_history(self, key, loop):
        symbol, session_day = key
        future = asyncio.run_coroutine_threadsafe(
            self._fetch_chart_history(symbol, session_day),
            loop,
        )
        future.add_done_callback(
            lambda completed, request_key=key:
                self._chart_history_finished(request_key, completed)
        )

    async def _fetch_chart_history(self, symbol, session_day):
        from datetime import date

        from trading_app.gui.market_hours import CENTRAL

        target_day = date.fromisoformat(session_day)
        now = datetime.now(CENTRAL)
        minute_start = datetime.combine(
            target_day - timedelta(days=1),
            datetime_time(20, 0),
            tzinfo=CENTRAL,
        )
        client = self.command_processor.client
        chart_settings = getattr(self.trading_config, "charts", None)
        indicator_settings = getattr(chart_settings, "indicators", {}) or {}
        ema_settings = indicator_settings.get("ema", {})
        async with self._chart_history_semaphore:
            daily_response, minute_response = await asyncio.gather(
                client.get_price_history_every_day(
                    symbol,
                    start_datetime=now - timedelta(
                        days=int(ema_settings.get("history_days", 550))
                    ),
                    end_datetime=now,
                    need_extended_hours_data=False,
                ),
                client.get_price_history_every_minute(
                    symbol,
                    start_datetime=minute_start,
                    end_datetime=now,
                    need_extended_hours_data=bool(
                        ema_settings.get("include_extended_hours", True)
                    ),
                ),
            )
        daily_response.raise_for_status()
        minute_response.raise_for_status()
        return {
            "daily": daily_response.json(),
            "minute": minute_response.json(),
        }

    def _chart_history_finished(self, key, future):
        symbol, session_day = key
        try:
            payload = future.result()
            error = None
        except Exception as exc:
            logger.exception("Unable to fetch chart history for %s", symbol)
            payload = None
            error = str(exc)
            with self._chart_history_lock:
                self._chart_history_requested.discard(key)
        if self.gui is None:
            return
        try:
            self._enqueue_gui_event(
                SystemEvent(
                    "CHART_HISTORY_READY",
                    {
                        "symbol": symbol,
                        "session_day": session_day,
                        "payload": payload,
                        "error": error,
                    },
                )
            )
        except queue.Full:
            logger.error("GUI queue full; chart history result dropped for %s", symbol)

    def add_symbol(self, symbol: str) -> bool:
        """Queue a new market-data subscription requested by the Tk GUI."""

        symbol = symbol.strip().upper()

        if not symbol or symbol == "-" or not re.fullmatch(
            r"[A-Z][A-Z0-9.-]{0,9}", symbol
        ):
            logger.warning("Rejected invalid watchlist symbol: %r", symbol)
            return False

        if not self.running or self.loop is None:
            logger.warning("Cannot add %s: runtime is not running", symbol)
            return False

        # The GUI table may have lost a row while the streamer still owns a
        # valid subscription. Rebuild the missing row instead of rejecting it.
        if self.streamer.has_symbol(symbol):
            logger.info("Symbol %s is already subscribed; restoring its table row", symbol)
            try:
                self._enqueue_gui_event(
                    SystemEvent("SYMBOL_ADD_SUCCEEDED", {"symbol": symbol})
                )
            except queue.Full:
                logger.debug("GUI queue full; symbol restore status was skipped for %s", symbol)
            return True

        future = asyncio.run_coroutine_threadsafe(
            self._add_symbol_async(symbol), self.loop
        )
        future.add_done_callback(
            lambda completed, requested=symbol:
                self._symbol_add_finished(requested, completed)
        )
        return True

    async def _add_symbol_async(self, symbol: str) -> bool:
        return await self.streamer.add_symbol(symbol)

    def _symbol_add_finished(self, symbol, future):
        try:
            added = future.result()
            error = None if added else "Subscription was rejected"
        except Exception as exc:
            logger.exception("Unable to subscribe to manually added symbol %s", symbol)
            added = False
            error = str(exc)

        if not added:
            try:
                self._enqueue_gui_event(
                    SystemEvent("SYMBOL_ADD_FAILED", {"symbol": symbol, "error": error})
                )
            except queue.Full:
                logger.error("GUI queue full; could not report failed symbol add for %s", symbol)
        else:
            try:
                self._enqueue_gui_event(SystemEvent("SYMBOL_ADD_SUCCEEDED", {"symbol": symbol}))
            except queue.Full:
                logger.debug("GUI queue full; symbol add status was skipped for %s", symbol)

    def remove_symbol(self, symbol: str) -> bool:
        """Queue removal of a GUI symbol from the market-data watchlist."""

        symbol = symbol.strip().upper()

        if (
            not symbol
            or not self.running
            or self.loop is None
            or not self.streamer.has_symbol(symbol)
        ):
            return False

        asyncio.run_coroutine_threadsafe(
            self.streamer.remove_symbol(symbol),
            self.loop,
        )
        return True

    def flatten_position(self, symbol: str, ) -> bool:

        if not self.running:
            return False

        if self.loop is None:
            return False

        symbol = symbol.strip().upper()

        if not symbol:
            return False
        request = self.order_factory.create_flatten_request(
            account=self.selected_account_hash,
            symbol=symbol,
            position=self.state_engine.get_position(symbol,self.selected_account_hash),
        )

        event = CommandEvent(command=CommandType.FLATTEN, payload=request)

        asyncio.run_coroutine_threadsafe(
            self.bus.publish_command(event),
            self.loop,
        )

        return True

    def refresh_positions(self) -> bool:
        """Request a low-frequency Schwab position refresh."""

        if (
            not self.running
            or self.loop is None
            or not getattr(self.streamer, "_connected", False)
        ):
            return False

        asyncio.run_coroutine_threadsafe(
            self.streamer.refresh_positions(),
            self.loop,
        )
        return True

    def reload_symbol_files(self) -> bool:
        """Reload ticker files and replace the displayed/subscribed symbols."""

        if (
            not self.running
            or self.loop is None
            or not getattr(self.streamer, "_connected", False)
        ):
            return False

        future = asyncio.run_coroutine_threadsafe(
            self._reload_symbol_files_from_broker(),
            self.loop,
        )

        def apply_symbols(completed):
            try:
                symbols, positions = completed.result()
            except Exception:
                logger.exception("Unable to reload ticker files")
                return

            try:
                self._enqueue_gui_event(
                    SystemEvent(
                        name="SYMBOLS_RELOADED",
                        payload={
                            "symbols": symbols,
                            "positions": positions,
                        },
                    )
                )
            except queue.Full:
                logger.warning("GUI queue full; symbol reload display was skipped")

        future.add_done_callback(apply_symbols)
        return True

    async def _reload_symbol_files_from_broker(self):
        """Query Schwab positions before replacing quote subscriptions."""

        snapshots = await self.streamer.refresh_positions(
            self.selected_account_hash
        )
        if self.selected_account_hash in snapshots:
            positions = {
                position["symbol"]: position["quantity"]
                for position in snapshots[self.selected_account_hash]
            }
        else:
            # A failed broker query must not erase the still-useful cached
            # position display; a later reload/account event can retry it.
            positions = self.state_engine.get_account_position_quantities(
                self.selected_account_hash
            )
        symbols = await self.streamer.reload_symbol_files(positions)
        return symbols, positions

    def set_default_account(self, accounts, acct_list, cfg):
        if cfg.defaults.account in acct_list:
            for acct in accounts:
                if acct.account_number == acct_list[cfg.defaults.account]:
                    logger.debug(
                        "Setting default account to %s (%s)",
                        cfg.defaults.account,
                        acct_list[cfg.defaults.account],
                    )
                    self.set_selected_account(acct.account_hash)
                    self.gui.set_accounts(self.accounts, acct.account_number)
                    break

    def set_selected_account(self, account_hash):
        if (
            account_hash is None
            or self.gui is None
            or account_hash == self.selected_account_hash
        ):
            return

        self.selected_account_hash = account_hash

        self.gui.quote_table.set_positions(
            self.state_engine.get_account_position_quantities(
                account_hash
             )
         )

    # ==========================================================
    # Startup
    # ==========================================================

    def start(self):
        logger.debug("RUNTIME: START")
        if self.running:

            return


        self.running = True

        logger.debug("RUNTIME: thread starting")
        self.thread = threading.Thread(
            target=self._async_thread,
            daemon=True,
        )

        self.thread.start()
        self.hotkeys_enabled = True
        #
        # Begin Tk polling
        #

        self._poll_gui_queue()
        self._poll_realtime_quote_queue()



    def _async_thread(self):

        asyncio.run(
            self._async_main()
        )



    async def _async_main(self):

        active_loop = asyncio.get_running_loop()
        self._chart_history_semaphore = asyncio.Semaphore(2)
        self.loop = active_loop

        with self._chart_history_lock:
            pending_chart_history = tuple(self._chart_history_pending)
            self._chart_history_pending.clear()
        for request_key in pending_chart_history:
            self._submit_chart_history(request_key, self.loop)


        #
        # Start async services
        #

        self.streamer_task = asyncio.create_task(self.streamer.run())
        tasks = [

            self.streamer_task,

            asyncio.create_task(
                self.command_processor.run()
            ),

            asyncio.create_task(
                self.state_engine.run()
            ),

            asyncio.create_task(
                self.scanner_engine.run()
            ),
            
            asyncio.create_task(
                self.market_listener()
            ),

            asyncio.create_task(
                self.level2_listener()
            ),

            asyncio.create_task(
                self.system_listener()
            ),


        ]

        logger.debug("RUNTIME: async services starting")
        try:
        
            await asyncio.gather(
                *tasks
            )


        except asyncio.CancelledError:

            pass

    def ensure_symbol(self, symbol:str) -> bool:
        """
        Ensure a position symbol exists in the GUI watchlist.

        If the symbol is not already subscribed, queue a market-data
        subscription. The GUI row is created immediately so the
        position is visible before the first quote arrives.

        Returns
        -------
        bool
            True if a new row was added.
        """
        symbol = symbol.strip().upper()

        if not symbol:
            return False
        #
        # Already displayed?
        #
        if self.gui.quote_table.find_symbol(symbol):
            return

        #
        # Start market-data subscription if needed.
        #
        if (
            self.running
            and self.loop is not None
            and not self.streamer.has_symbol(symbol)
        ):
            asyncio.run_coroutine_threadsafe(
                self.streamer.add_symbol(symbol),
                self.loop,
            )

        #
        # Create placeholder row immediately.
        #
        self.gui.quote_table.add_symbol(symbol)

        return True

    # ==========================================================
    # EventBus Consumers
    # ==========================================================

    def submit_instruction(
        self,
        instruction,
    ):
        """
        Convert a TradeInstruction into an
        OrderRequest and submit it.
        """

        if self.order_factory is None:

            raise RuntimeError(
                "OrderFactory not attached."
            )


        # A submit can occur between normal (50 ms) GUI redraws.  Refresh the
        # instruction from StateEngine so a limit price is calculated from the
        # newest quote Schwab has delivered, not merely the last painted value.
        #
        # DON't DO THIS!  It overrides the users' expectations
        # Slippage is already factorded into the order, and partial fills
        # are OK.
        #
#        self._refresh_instruction_quote(instruction)

        request = self.order_factory.create(
            self.resolve_instruction_quantity(instruction)
        )


        return self.submit_order(
            request
        )

    def _refresh_instruction_quote(self, instruction):
        quote = self.state_engine.get_quote(instruction.symbol)
        if quote is None:
            return

        instruction.bid = quote.bid
        instruction.ask = quote.ask
        instruction.last = quote.last
        PriceCalculator.apply(instruction)

    def resolve_instruction_quantity(self, instruction):
        """Resolve risk or percentage quantities to fixed share counts.

        Positions remain broker-authoritative: the StateEngine receives their
        updates from Schwab account activity after executions, rather than
        changing the cached quantity when an order is merely accepted.
        """

        if instruction.quantity_type in (
            QuantityType.RISK,
            QuantityType.DOLLARS,
        ):
            if instruction.side is not Side.BUY:
                raise ValueError("Risk-dollar sizing is supported only for BUY orders.")

            try:
                risk_budget = float(instruction.quantity_value)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError("Risk budget must be a positive dollar amount.") from exc

            if not math.isfinite(risk_budget) or risk_budget <= 0:
                raise ValueError("Risk budget must be a positive dollar amount.")

            # Calculate from the instruction's current quote basis and offset.
            # For a market order, use a quote as a sizing estimate when the
            # selected basis is MARKET; the order itself remains a market
            # order, so this estimate cannot cap execution slippage.
            calculated_price = PriceCalculator.calculate(instruction).order_price
            if (
                calculated_price is None
                and instruction.order_type is OrderType.MARKET
                and instruction.price_basis is PriceBasis.MARKET
            ):
                for quote_basis in (
                    PriceBasis.ASK,
                    PriceBasis.LAST,
                    PriceBasis.BID,
                ):
                    candidate = PriceCalculator.calculate(
                        replace(instruction, price_basis=quote_basis)
                    ).order_price
                    if candidate is not None and math.isfinite(candidate) and candidate > 0:
                        calculated_price = candidate
                        break

            if (
                calculated_price is None
                or not math.isfinite(calculated_price)
                or calculated_price <= 0
            ):
                raise ValueError(
                    "A positive quote-based price is required to size a risk-dollar BUY."
                )

            quantity = math.floor(risk_budget / calculated_price)
            if quantity <= 0:
                raise ValueError(
                    "Risk budget is too small to purchase one share at the calculated limit price."
                )

            return replace(
                instruction,
                quantity_type=QuantityType.FIXED,
                quantity_value=quantity,
            )

        if instruction.quantity_type is not QuantityType.PERCENT:
            return instruction

        if instruction.side is not Side.SELL:
            raise ValueError("Percentage quantity is supported only for SELL orders.")

        percentage = instruction.quantity_value
        if not 0 < percentage <= 100:
            raise ValueError("Percentage sell quantity must be between 1 and 100.")

        account_hash = (
            instruction.account_hash
            or self.selected_account_hash
        )

        position = self.state_engine.get_position(
            instruction.symbol,
            account_hash
        )

        available_quantity = int(
            getattr(position, "quantity", 0)
        )

        if available_quantity <= 0:
            account_text = (
                instruction.account
                or account_hash
                or "selected account"
            )

            raise ValueError(
                f"No long position available for "
                f"{instruction.symbol.upper()} "
                f"in {account_text}."
            )

        quantity = math.floor(available_quantity * percentage / 100)
        if quantity <= 0:
            raise ValueError(
                "Percentage sell quantity rounds down to zero shares."
            )

        return replace(
            instruction,
            quantity_type=QuantityType.FIXED,
            quantity_value=quantity,
        )

    # Kept as an internal alias for callers that used the original helper.
    def _resolve_instruction_quantity(self, instruction):
        return self.resolve_instruction_quantity(instruction)

    async def market_listener(
        self,
    ):

        async for event in (
            self.bus.subscribe_market()
        ):

            if not self.running:

                break


            # StateEngine converts quote ticks to PRICE_UPDATED system events.
            # Sending the original quote here as well only consumes GUI queue
            # capacity; the Tk bridge does not render those raw market events.
            if getattr(event, "event", None).name == "QUOTES":
                continue

            try:

                self._enqueue_gui_event(event)

            except queue.Full:

                #
                # Drop stale GUI updates.
                # Latest market data is more
                # valuable than old ticks.
                #

                pass

    async def level2_listener(self):
        """Forward only the currently selected book snapshots to Tk."""
        async for event in self.bus.subscribe_level2():
            if not self.running:
                break
            payload = event.payload or {}
            if payload.get("symbol") != self._level2_symbol:
                continue
            with self._level2_lock:
                self._level2_latest[payload.get("venue")] = payload


    async def system_listener(self):

        logger.debug("system_listener started")
        async for event in self.bus.subscribe_system():
    
            try:
                logger.debug(
                    "system_listener received %s",
                    event.name,
                )
                if (
                    event.name == "PRICE_UPDATED"
                    and self.realtime_trading_quotes
                ):
                    self._queue_realtime_quote(event.payload)

                self._enqueue_gui_event(event)

            except queue.Full:
                logger.debug("GUI queue full, dropping system event: %s", event.name, )


    # ==========================================================
    # Async -> Tk bridge
    # ==========================================================

    def _poll_gui_queue(self,):

        if not self.gui:
            return

        logger.debug(
            "GUI queues: critical=%d normal=%d",
            self.gui_critical_queue.qsize(),
            self.gui_queue.qsize(),
        )

        processed = 0
        with self._level2_lock:
            level2_updates = self._level2_latest
            self._level2_latest = {}
        if level2_updates and self.gui:
            self.gui.apply_level2_updates(level2_updates)
        while processed < self.gui_events_per_poll:
            try:
                event = self.gui_critical_queue.get_nowait()
            except queue.Empty:
                try:
                    event = self.gui_queue.get_nowait()
                except queue.Empty:
                    break
            try:
                self._handle_gui_event(event)
            except Exception:
                logger.exception("Unable to apply GUI event %r", event)
            processed += 1

        if self.running:
            self.gui.root.after(50, self._poll_gui_queue,)

    def _poll_realtime_quote_queue(self):
        """Paint only the active trading symbol at a low-latency cadence."""

        if not self.gui:
            return

        if self.realtime_trading_quotes:
            try:
                payload = self.realtime_quote_queue.get_nowait()
            except queue.Empty:
                pass
            else:
                self.gui.update_trading_panel_quote(
                    payload["symbol"],
                    payload,
                )

        if self.running:
            self.gui.root.after(
                self.realtime_quote_poll_ms,
                self._poll_realtime_quote_queue,
            )


    def _handle_gui_event(self, event):

        """
        Translate backend events
        into GUI updates.
        """

        #
        # Quote updates
        #
        logger.debug(
            "Applying GUI event %s",
            event.name if isinstance(event, SystemEvent) else type(event).__name__,
        )
        if isinstance(event, SystemEvent):
            if event.name == "CHART_HISTORY_READY":
                payload = event.payload or {}
                self.gui.apply_chart_history(
                    payload.get("symbol", ""),
                    payload.get("session_day", ""),
                    payload.get("payload"),
                    payload.get("error"),
                )
                return
            if event.name == "SYMBOL_ADD_FAILED":
                payload = event.payload or {}
                self.gui.symbol_add_failed(
                    payload.get("symbol", ""), payload.get("error")
                )
                return
            elif event.name == "SYMBOL_ADD_SUCCEEDED":
                payload = event.payload or {}
                self.gui.status_bar.set_message(
                    f"{payload.get('symbol', 'Symbol')} added to the watchlist."
                )
                return
            if event.name == "ACCOUNTS_LOADED":
                self.accounts = list(event.payload or [])
            
                if self.accounts:
                    if self.account_list and self.trading_config:
                        #Default to the configured defaults account from the trading.yaml
                        self.set_default_account(self.accounts, self.account_list, self.trading_config)
                    else:
                        #
                        # Default to the first account shown in
                        # the GUI and immediately display only
                        # that account's positions.
                        #
                        self.set_selected_account(self.accounts[0].account_hash)
                        self.gui.set_accounts(self.accounts, self.accounts[0].account_number)

                return
            elif event.name == "PRICE_UPDATED":
                payload = event.payload
                self.gui.update_quote(
                    payload["symbol"],
                    payload,
                )
                return
            elif event.name == "QUOTE_VOLUME_METRIC_UPDATED":
                payload = event.payload or {}
                self.gui.update_quote_volume_metric(
                    payload.get("symbol", ""),
                    payload.get("volume_change_60s", 0),
                )
                return
            elif event.name == "POSITIONS_UPDATED":

                payload = event.payload or {}

                account_hash = payload.get("account_hash")
                quantities = payload.get("quantities", {})

                #
                # Ignore updates for accounts that are not currently selected.
                #
                if (
                    self.selected_account_hash is not None
                    and account_hash != self.selected_account_hash
                ):
                    return

                self.gui.update_positions(quantities)
                return
            elif event.name == "ORDER_ACCEPTED":
                self.refresh_positions()
                return
            elif event.name == "SCANNER_UPDATED":
                logger.debug(
                    "Runtime received scanner update: %d symbols",
                    len(event.payload),
                )
                self.gui.update_scanner(event.payload )
            elif event.name == "SYMBOLS_RELOADED":
                payload = event.payload or {}
                self.gui.replace_symbols(
                    payload.get("symbols", []),
                    payload.get("positions", {}),
                )
                return
            elif event.name == "CONNECTED":
                self.gui.set_connection_status(
                    "Connected"
                )
                if self.gui:
                    self.gui.set_level2_connection("Connected")
                return
            elif event.name == "DISCONNECTED":
                self.gui.set_connection_status(
                    "Disconnected"
                )
                if self.gui:
                    self.gui.set_level2_connection("Disconnected")
                return
            elif event.name == "STREAM_ERROR":
                self.gui.set_connection_status(
                    "Stream Error"
                )
                if self.gui:
                    self.gui.set_level2_connection("Stream Error")
                return


        #
        # Future dataclass payloads
        #

        payload = getattr(event, "payload", None)

        if (
            payload is not None
            and hasattr(payload, "symbol")
            and hasattr(payload, "bid")
            and hasattr(payload, "ask")
            and hasattr(payload, "last")
        ):

            self.gui.update_quote(
                payload.symbol,
                payload,
            )
        return

    def submit_template(
        self,
        template_name: str,
    ):

        if self.order_factory is None:

            raise RuntimeError(
                "OrderFactory not attached."
            )

        request = self.order_factory.build(
            template_name
        )

        self.submit_order(request)


    def submit_order(
    self,
    request,
) -> bool:
        """
        Submit an OrderRequest into the backend.

        This is the single entry point used by every
        frontend component, including:

            • OrderPanel
            • Hotkeys
            • Automation
            • Future strategy engines

        Parameters
        ----------
        request
            Fully-populated OrderRequest.

        Returns
        -------
        bool
            True if the request was accepted for
            asynchronous processing.
        """

        if not self.running:
            return False

        if self.loop is None:
            return False

        event = CommandEvent(
            command=request.command_side,
            payload=request,
        )

        asyncio.run_coroutine_threadsafe(
            self.bus.publish_command(event),
            self.loop,
        )

        return True

    def cancel_all_orders(self) -> bool:

        if not self.running or self.loop is None:
            return False

        event = CommandEvent(
            command=CommandType.CANCEL_ALL,
            payload={
                "account_hash": self.selected_account_hash,
            },
        )

        asyncio.run_coroutine_threadsafe(
            self.bus.publish_command(event),
            self.loop,
        )

        return True

    # ==========================================================
    # Shutdown
    # ==========================================================

    def stop(
        self,
    ):

        if not self.running:

            return


        self.running = False


        #
        # Stop async services
        #

        if self.loop:

            asyncio.run_coroutine_threadsafe(
                self._shutdown_async(),
                self.loop,
            )

    def disconnect(self):
        """Disconnect only the Schwab stream, leaving the runtime restartable."""

        if not self.running or self.loop is None:
            return

        asyncio.run_coroutine_threadsafe(
            self._disconnect_streamer(),
            self.loop,
        )

    async def _disconnect_streamer(self):
        self.streamer.stop()
        await self.streamer.disconnect()

        if self.streamer_task and not self.streamer_task.done():
            await self.streamer_task

    def connect(self):
        """Start a new Schwab stream after a menu disconnect."""

        if not self.running:
            self.start()
            return

        if self.loop is not None:
            asyncio.run_coroutine_threadsafe(
                self._connect_streamer(),
                self.loop,
            )

    async def _connect_streamer(self):
        if self.streamer_task and not self.streamer_task.done():
            return

        self.streamer_task = asyncio.create_task(self.streamer.run())



    async def _shutdown_async(
        self,
    ):

        #
        # Service shutdown hooks
        #

        if hasattr(
            self.streamer,
            "stop",
        ):

            self.streamer.stop()

        if hasattr(self.streamer, "disconnect"):
            await self.streamer.disconnect()


        if hasattr(
            self.command_processor,
            "stop",
        ):

            self.command_processor.stop()


        if hasattr(
            self.state_engine,
            "stop",
        ):

            self.state_engine.stop()

        if hasattr(self.scanner_engine, "stop"):
            self.scanner_engine.stop()
