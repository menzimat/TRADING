"""
engine/state_engine.py

Authoritative application state engine.

Responsibilities:

    - Consume market events
    - Maintain current application state
    - Provide state queries
    - Publish derived system events

Non-responsibilities:

    - Broker communication
    - Order execution
    - GUI updates
"""

from __future__ import annotations
import time
import logging

from dataclasses import dataclass, field
from typing import Dict, Any, Optional


from trading_app.bus import (
    EventBus,
    MarketEvent,
    EventType,
    SystemEvent,
)
from trading_app.config import AppConfig
from trading_app.scanner.scanner_state import ScannerState

logger = logging.getLogger(__name__)


@dataclass
class QuoteState:
    """
    Current quote for one symbol.

    Represents the latest known values,
    not an update from Schwab.
    """

    symbol: str

    bid: float | None = None

    ask: float | None = None

    last: float | None = None

    volume: int | None = None

    last_size: int | None = None

    trade_time: int | float | str | None = None

    last_exchange: str | None = None

@dataclass
class AccountState:
    """
    Account snapshot.
    """

    cash: float = 0.0

    buying_power: float = 0.0



@dataclass
class PositionState:
    """
    Single position.
    """

    symbol: str

    quantity: int = 0

    average_price: float = 0.0



@dataclass
class ApplicationState:
    """
    Complete application state.
    """

    quotes: Dict[str, QuoteState] = field(
        default_factory=dict
    )

    positions: Dict[str, PositionState] = field(
        default_factory=dict
    )

    positions_by_account: Dict[str, Dict[str, PositionState]] = field(
        default_factory=dict
    )

    orders: Dict[str, Any] = field(
        default_factory=dict
    )

    account: AccountState = field(
        default_factory=AccountState
    )



class StateEngine:
    """
    Central application state manager.
    """


    def __init__(
        self,
        bus: EventBus,
        config: AppConfig,
    ):

        self.bus = bus

        self.config = config

        self.state = ApplicationState()

        self.scanner_state = ScannerState(self.config)

        self.running = True



    # ==========================================================
    # Runtime entry point
    # ==========================================================

    async def run(self):

        logger.debug(
            "StateEngine started"
        )


        async for event in (
            self.bus.subscribe_market()
        ):

            if not self.running:

                break


            await self.process_market_event(
                event
            )



    # ==========================================================
    # Market processing
    # ==========================================================

    async def process_market_event(
        self,
        event: MarketEvent,
    ):

        logger.debug("Processing market event %s", event.event.name)

        if event.event == EventType.QUOTES:
            await self.update_quote(event.payload)

        elif event.event == EventType.POSITION:
            self.update_position(event.payload)

        elif event.event == EventType.POSITION_SNAPSHOT:

            await self.replace_account_positions(
                event.payload["account_hash"],
                event.payload["positions"],
            )

        elif event.event == EventType.ORDER:
            self.update_order(event.payload)

        elif event.event == EventType.ACCOUNT:
            self.update_account(event.payload)


    # ==========================================================
    # State updates
    # ==========================================================

    async def update_quote(
        self,
        quote,
    ):

        symbol = quote.get("symbol")

        if not symbol:
            return

        symbol = symbol.upper()

        #
        # Get existing quote or create one.
        #
        current = self.state.quotes.get(symbol)

        if current is None:
            current = QuoteState(symbol=symbol)
            self.state.quotes[symbol] = current

        #
        # Save previous last price before merge.
        #

        changed = False

        if "bid" in quote and quote["bid"] != current.bid:
            current.bid = quote["bid"]
            changed = True

        if "ask" in quote and quote["ask"] != current.ask:
            current.ask = quote["ask"]
            changed = True

        if "last" in quote and quote["last"] != current.last:
            current.last = quote["last"]
            changed = True

        if "volume" in quote and quote["volume"] != current.volume:
            current.volume = quote["volume"]
            changed = True

        for key in ("last_size", "trade_time", "last_exchange"):
            if key in quote and quote[key] is not None and quote[key] != getattr(current, key):
                setattr(current, key, quote[key])
                changed = True


        #
        # Determine whether last price changed.
        #

        if changed:

            await self.bus.publish_system(
                SystemEvent(
                    name="PRICE_UPDATED",
                    payload={
                        "symbol": symbol,
                        "bid": current.bid,
                        "ask": current.ask,
                        "last": current.last,
                        "volume": current.volume,
                        "last_size": current.last_size,
                        "trade_time": current.trade_time,
                        "last_exchange": current.last_exchange,
                        "timestamp": time.time(),
                    },
                )
            )
        current.updated = time.time()

        return current
    
       
    def update_position(
        self,
        position,
    ):

        symbol = (position["symbol"].upper())

        self.state.positions[
            symbol
        ] = PositionState(
            symbol=symbol,
            quantity=
                position.get(
                    "quantity",
                    0,
                ),
            average_price=
                position.get(
                    "average_price",
                    0.0,
                ),
        )

    async def replace_account_positions(
        self,
        account_hash,
        positions,
    ):
        """
        Replace the complete position snapshot for one account.

        The positions supplied by Schwab represent the complete current
        position set for this account.

        Symbols that existed in the previous snapshot but are absent from
        the new snapshot are explicitly reported with quantity zero so
        consumers such as QuoteTable can clear stale positions.
        """

        account_hash = str(account_hash)

        #
        # Previous position snapshot for THIS account only.
        #
        previous = self.state.positions_by_account.get(
            account_hash,
            {},
        )

        #
        # Build the new position snapshot for THIS account.
        #
        current = {}

        for position in positions:

            symbol = position["symbol"].upper()

            current[symbol] = PositionState(
                symbol=symbol,
                quantity=int(
                    position.get(
                        "quantity",
                        0,
                    )
                ),
                average_price=float(
                    position.get(
                        "average_price",
                        0.0,
                    )
                ),
            )

        #
        # Replace the account's complete position snapshot.
        #
        self.state.positions_by_account[account_hash] = current
        self._refresh_aggregate_positions()

        #
        # Determine every symbol whose displayed position may have
        # changed for THIS account.
        #
        affected_symbols = set(previous) | set(current)

        quantities = {}

        for symbol in affected_symbols:

            if symbol in current:

                quantity = current[symbol].quantity

            else:

                #
                # Symbol was present previously but is no longer
                # present in the complete Schwab account snapshot.
                #
                # Therefore its position for THIS ACCOUNT is now zero.
                #
                quantity = 0

            quantities[symbol] = quantity

        #
        # Publish the account-specific position changes.
        #
        if quantities:

            await self.bus.publish_system(
                SystemEvent(
                    name="POSITIONS_UPDATED",
                    payload={
                        "account_hash": account_hash,
                        "quantities": quantities,
                    },
                )
            )

    def _refresh_aggregate_positions(self):
        """Maintain the legacy aggregate position lookup across accounts."""

        aggregate = {}
        for account_positions in self.state.positions_by_account.values():
            for symbol, position in account_positions.items():
                existing = aggregate.get(symbol)
                if existing is None:
                    aggregate[symbol] = PositionState(
                        symbol=symbol,
                        quantity=position.quantity,
                        average_price=position.average_price,
                    )
                else:
                    existing.quantity += position.quantity

        # Retain zero-quantity records for symbols removed from the most
        # recent account snapshot so legacy callers can clear their display.
        for symbol in self.state.positions:
            aggregate.setdefault(symbol, PositionState(symbol=symbol))

        self.state.positions = aggregate


    def update_order(
        self,
        order,
    ):

        order_id = (
            order["id"]
        )


        self.state.orders[
            order_id
        ] = order



    def update_account(
        self,
        account,
    ):

        self.state.account = (
            AccountState(
                cash=
                    account.get(
                        "cash",
                        0.0,
                    ),

                buying_power=
                    account.get(
                        "buying_power",
                        0.0,
                    ),
            )
        )



    # ==========================================================
    # Query API
    # ==========================================================

    def get_quote(
        self,
        symbol: str,
    ) -> Optional[QuoteState]:

        return self.state.quotes.get(symbol.upper())



    def get_position(
        self,
        symbol: str,
        account_hash: str | None = None,
    ) -> Optional[PositionState]:

        symbol = symbol.upper()

        #
        # Explicit account lookup.
        #
        if account_hash:

            account_positions = (
                self.state.positions_by_account.get(
                    account_hash,
                    {},
                )
            )

            position = account_positions.get(symbol)

            logger.debug(
                f"get_position: {symbol}; "
                f"ACCT: {account_hash}; "
                f"Position: {position}"
            )

            return position

        #
        # Legacy/global lookup.
        #
        position = self.state.positions.get(symbol)

        logger.debug(
            f"get_position: {symbol}; "
            f"ACCT: GLOBAL; "
            f"Position: {position}"
        )

        return position

    def get_position_quantity(
        self,
        symbol: str,
        account_hash: str | None = None,
    ) -> int:

        position = self.get_position(
            symbol=symbol,
            account_hash=account_hash,
        )

        if position is None:
            return 0

        return abs(position.quantity)

    def get_account_position_quantities(self, account_hash: str) -> Dict[str, int]:
        """Return the current quantities for one Schwab account."""

        return {
            symbol: position.quantity
            for symbol, position in self.state.positions_by_account.get(
                account_hash,
                {},
            ).items()
        }



    def get_all_positions(
        self,
    ):

        return self.state.positions



    def get_account(
        self,
    ):

        return self.state.account



    def has_position(
        self,
        symbol: str,
    ) -> bool:

        position = (
            self.get_position(
                symbol
            )
        )

        return (
            position is not None
            and position.quantity != 0
        )



    # ==========================================================
    # Shutdown
    # ==========================================================

    def stop(
        self,
    ):

        self.running = False
