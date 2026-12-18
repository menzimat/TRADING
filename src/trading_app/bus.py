"""
bus.py

Central application publish/subscribe event bus.

Traffic channels:

    market
        Market data events

    commands
        Trading commands

    system
        Application lifecycle events


Unlike asyncio.Queue, published events are
broadcast to all subscribers.
"""

from __future__ import annotations


import asyncio

from dataclasses import dataclass
from enum import Enum, auto
from typing import Any, AsyncIterator
import logging

logger = logging.getLogger(__name__)

# ==========================================================
# Event Types
# ==========================================================


class EventType(Enum):

    QUOTES = auto()

    POSITION = auto()

    POSITION_SNAPSHOT = auto()

    ORDER = auto()

    ACCOUNT = auto()

    WATCHLIST = auto()

    SYSTEM = auto()

    LEVEL2 = auto()



class CommandType(Enum):

    BUY = auto()

    SELL = auto()

    LIMIT_BUY = auto()

    LIMIT_SELL = auto()

    STOP = auto()

    STOP_LIMIT = auto()

    CANCEL = auto()

    CANCEL_ALL = auto()

    FLATTEN = auto()

    PANIC = auto()



# ==========================================================
# Events
# ==========================================================


@dataclass(slots=True)
class MarketEvent:

    event: EventType

    payload: Any



@dataclass(slots=True)
class CommandEvent:

    command: CommandType

    payload: Any



@dataclass(slots=True)
class SystemEvent:

    name: str

    payload: Any = None



# ==========================================================
# Event Bus
# ==========================================================


class EventBus:


    MARKET_QUEUE_SIZE = 1000
    LEVEL2_QUEUE_SIZE = 4

    COMMAND_QUEUE_SIZE = 200

    SYSTEM_QUEUE_SIZE = 100



    def __init__(self):

        #
        # Subscriber registries
        #

        self.market_subscribers = []
        self.level2_subscribers = []

        self.command_subscribers = []

        self.system_subscribers = []

        # Queue overload diagnostics.  When a market queue fills, quote
        # updates are coalesced by symbol where possible; these counters make
        # any unavoidable loss visible to the runtime and logs.
        self.market_quotes_coalesced = 0
        self.market_quotes_dropped = 0



    # ======================================================
    # Internal subscriber creation
    # ======================================================

    def _create_subscription(
        self,
        subscribers,
        size,
    ):

        queue = asyncio.Queue(
            maxsize=size
        )

        subscribers.append(
            queue
        )

        return queue



    # ======================================================
    # Market subscriptions
    # ======================================================


    def subscribe_market(
        self,
    ) -> AsyncIterator[MarketEvent]:

        queue = (
            self._create_subscription(
                self.market_subscribers,
                self.MARKET_QUEUE_SIZE,
            )
        )


        async def iterator():

            try:

                while True:

                    yield await queue.get()


            finally:

                self.market_subscribers.remove(
                    queue
                )


        return iterator()

    def subscribe_level2(self):
        """Dedicated bounded stream for presentation-only book snapshots."""
        queue = self._create_subscription(self.level2_subscribers, self.LEVEL2_QUEUE_SIZE)

        async def iterator():
            try:
                while True:
                    yield await queue.get()
            finally:
                self.level2_subscribers.remove(queue)

        return iterator()

    async def publish_level2(self, event: MarketEvent):
        """Keep the newest book update per symbol and venue for each reader."""
        for queue in list(self.level2_subscribers):
            try:
                queue.put_nowait(event)
                continue
            except asyncio.QueueFull:
                pass
            payload = event.payload or {}
            key = (payload.get("symbol"), payload.get("venue"))
            retained = []
            replaced = False
            while True:
                try:
                    old = queue.get_nowait()
                except asyncio.QueueEmpty:
                    break
                old_payload = old.payload or {}
                if not replaced and (old_payload.get("symbol"), old_payload.get("venue")) == key:
                    retained.append(event)
                    replaced = True
                else:
                    retained.append(old)
            for item in retained:
                queue.put_nowait(item)
            if not replaced:
                # A single active symbol has at most two venues; discard the
                # oldest snapshot if a stale symbol transition fills the queue.
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
                queue.put_nowait(event)



    async def publish_market(
        self,
        event: MarketEvent,
    ):
        logger.debug("Publishing market event %s", event.event)
        for queue in list(self.market_subscribers):
            try:
                queue.put_nowait(event)
                continue
            except asyncio.QueueFull:
                pass

            if event.event is not EventType.QUOTES:
                self.market_quotes_dropped += 1
                if self.market_quotes_dropped == 1 or self.market_quotes_dropped % 100 == 0:
                    logger.warning(
                        "Market subscriber queue full; dropped %s events "
                        "(total dropped=%d)",
                        event.event.name,
                        self.market_quotes_dropped,
                    )
                continue

            symbol = (event.payload or {}).get("symbol")
            queued = []
            replaced = False
            while True:
                try:
                    old_event = queue.get_nowait()
                except asyncio.QueueEmpty:
                    break
                old_symbol = (
                    (old_event.payload or {}).get("symbol")
                    if old_event.event is EventType.QUOTES
                    else None
                )
                if not replaced and symbol and old_symbol == symbol:
                    queued.append(event)
                    replaced = True
                else:
                    queued.append(old_event)

            for queued_event in queued:
                queue.put_nowait(queued_event)

            if replaced:
                self.market_quotes_coalesced += 1
            else:
                self.market_quotes_dropped += 1
                if self.market_quotes_dropped == 1 or self.market_quotes_dropped % 100 == 0:
                    logger.warning(
                        "Market subscriber queue full; dropped quote for %s "
                        "(coalesced=%d, dropped=%d)",
                        symbol or "<unknown>",
                        self.market_quotes_coalesced,
                        self.market_quotes_dropped,
                    )

    @property
    def market_queue_stats(self):
        return {
            "quotes_coalesced": self.market_quotes_coalesced,
            "events_dropped": self.market_quotes_dropped,
        }


    # ======================================================
    # Command subscriptions
    # ======================================================


    def subscribe_commands(
        self,
    ) -> AsyncIterator[CommandEvent]:


        queue = (
            self._create_subscription(
                self.command_subscribers,
                self.COMMAND_QUEUE_SIZE,
            )
        )


        async def iterator():

            try:
                while True:
                    yield await queue.get()
            finally:
                self.command_subscribers.remove(queue)

        return iterator()



    async def publish_command(
        self,
        event: CommandEvent,
    ):


        for queue in list(self.command_subscribers):
            if not queue.full():
                await queue.put(event)


    # ======================================================
    # System subscriptions
    # ======================================================


    def subscribe_system(
        self,
    ) -> AsyncIterator[SystemEvent]:


        queue = (
            self._create_subscription(
                self.system_subscribers,
                self.SYSTEM_QUEUE_SIZE,
            )
        )


        async def iterator():

            try:
                while True:
                    yield await queue.get()
            finally:
                self.system_subscribers.remove(queue)

        return iterator()



    async def publish_system(
        self,
        event: SystemEvent,
    ):


        for queue in list(self.system_subscribers):
            logger.debug(
                "Publishing system event: %s; queue size: %d; max size: %d", 
                event.name,
                queue.qsize(),
                queue.maxsize,
            )
#           if not queue.full():
#               logger.debug("Publishing system event:NOT FULL")
            logger.debug("SYSTEM SUBSCRIBERS: %d", len(self.system_subscribers))

            for q in self.system_subscribers:
                logger.debug("QUEUE:%d / %d",q.qsize(),q.maxsize)
            await queue.put(event)
