import asyncio
import unittest

from trading_app.bus import EventBus, EventType, MarketEvent


class EventBusOverflowTests(unittest.TestCase):
    def test_full_market_queue_coalesces_latest_quote_for_same_symbol(self):
        async def scenario():
            bus = EventBus()
            bus.MARKET_QUEUE_SIZE = 1
            events = bus.subscribe_market()
            await bus.publish_market(
                MarketEvent(EventType.QUOTES, {"symbol": "AAPL", "last": 10.0})
            )
            await bus.publish_market(
                MarketEvent(EventType.QUOTES, {"symbol": "AAPL", "last": 10.5})
            )

            latest = await anext(events)
            self.assertEqual(latest.payload["last"], 10.5)
            self.assertEqual(bus.market_quotes_coalesced, 1)
            self.assertEqual(bus.market_quotes_dropped, 0)
            await events.aclose()

        asyncio.run(scenario())

    def test_full_market_queue_counts_quote_drops_for_new_symbols(self):
        async def scenario():
            bus = EventBus()
            bus.MARKET_QUEUE_SIZE = 1
            events = bus.subscribe_market()
            await bus.publish_market(
                MarketEvent(EventType.QUOTES, {"symbol": "AAPL", "last": 10.0})
            )
            await bus.publish_market(
                MarketEvent(EventType.QUOTES, {"symbol": "MSFT", "last": 20.0})
            )

            self.assertEqual(bus.market_quotes_dropped, 1)
            latest = await anext(events)
            self.assertEqual(latest.payload["symbol"], "AAPL")
            await events.aclose()

        asyncio.run(scenario())
