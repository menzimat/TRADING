import unittest

from types import SimpleNamespace

from trading_app.bus import EventType, MarketEvent, SystemEvent
from trading_app.engine.runtime import Runtime
from trading_app.models.order import OrderRequest, OrderType, Side


class DummyGui:
    def __init__(self):
        self.updated_quotes = []

    def update_quote(self, symbol, payload):
        self.updated_quotes.append((symbol, payload))


class DummyStateEngine:
    scanner_state = object()


class RuntimeGuiEventTests(unittest.TestCase):
    def test_gui_poll_is_bounded_and_prioritizes_critical_events(self):
        runtime = Runtime(
            bus=None,
            streamer=None,
            command_processor=None,
            state_engine=DummyStateEngine(),
        )
        runtime.running = False
        runtime.gui = SimpleNamespace(root=object())
        runtime.gui_events_per_poll = 10
        received = []
        runtime._handle_gui_event = received.append

        for index in range(20):
            runtime._enqueue_gui_event(
                MarketEvent(EventType.POSITION, {"index": index})
            )
        critical = SystemEvent(name="ORDER_REJECTED")
        runtime._enqueue_gui_event(critical)

        runtime._poll_gui_queue()

        self.assertEqual(len(received), 10)
        self.assertIs(received[0], critical)
        self.assertEqual(runtime.gui_queue.qsize(), 11)

    def test_order_submission_event_does_not_trigger_quote_update(self):
        runtime = Runtime(
            bus=None,
            streamer=None,
            command_processor=None,
            state_engine=DummyStateEngine(),
        )
        gui = DummyGui()
        runtime.gui = gui

        request = OrderRequest(
            symbol="OTLK",
            quantity=1,
            side=Side.BUY,
            order_type=OrderType.LIMIT,
            limit_price=1.46,
        )
        event = SystemEvent(name="ORDER_SUBMITTED", payload=request)

        runtime._handle_gui_event(event)

        self.assertEqual(gui.updated_quotes, [])


if __name__ == "__main__":
    unittest.main()
