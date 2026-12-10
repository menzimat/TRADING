import asyncio
import logging
import unittest

import httpx

from trading_app.schwab_streamer import SchwabStreamer


class TimeoutMoversClient:
    class Movers:
        class Index:
            EQUITY_ALL = "EQUITY_ALL"

        class SortOrder:
            PERCENT_CHANGE_UP = "PERCENT_CHANGE_UP"

    async def get_movers(self, *args, **kwargs):
        raise httpx.ConnectTimeout("connection timed out")


class PayloadMoversClient(TimeoutMoversClient):
    def __init__(self, payload):
        self.payload = payload

    async def get_movers(self, *args, **kwargs):
        return httpx.Response(200, json=self.payload, request=httpx.Request("GET", "https://example.test"))


class SchwabMoversTests(unittest.TestCase):
    @staticmethod
    def make_streamer(client):
        streamer = object.__new__(SchwabStreamer)
        streamer.client = client
        streamer._frequency_enum = lambda: 5
        streamer.min_mover_price = 0.7
        streamer.max_mover_price = 20.0
        streamer.max_movers = 10
        streamer.min_volume = 5_000_000
        return streamer

    def test_equity_movers_timeout_keeps_existing_movers(self):
        streamer = self.make_streamer(TimeoutMoversClient())
        with self.assertLogs(level=logging.WARNING) as logs:
            result = asyncio.run(streamer.get_equity_movers())

        self.assertIsNone(result)
        self.assertIn("Timed out while fetching Schwab equity movers", "\n".join(logs.output))

    def test_equity_movers_applies_minimum_volume_and_skips_invalid_fields(self):
        streamer = self.make_streamer(PayloadMoversClient([
            {"symbol": "LOW", "lastPrice": 2.0, "totalVolume": 4_999_999},
            {"symbol": "PASS", "lastPrice": 2.0, "totalVolume": 5_000_000},
            {"symbol": "BAD", "lastPrice": 2.0, "totalVolume": "unknown"},
        ]))

        result = asyncio.run(streamer.get_equity_movers())

        self.assertEqual(result, ["PASS"])

    def test_existing_scanner_symbol_does_not_play_added_sound(self):
        class ScannerState:
            def __init__(self):
                self.watched = []
                self.candidates = []

            def add_watch_symbol(self, symbol):
                self.watched.append(symbol)

            def add_candidate(self, symbol):
                self.candidates.append(symbol)

        class Sound:
            def __init__(self):
                self.added_sounds = 0

            def play_scanner_ticker_added(self):
                self.added_sounds += 1

        scanner_state = ScannerState()
        sound = Sound()
        streamer = object.__new__(SchwabStreamer)
        streamer.scanner_symbols = []
        streamer.scanner_symbol_set = {"AAPL"}
        streamer.base_scanner_symbols = set()
        streamer.merge_scanner_file = False
        streamer.state_engine = type(
            "StateEngine", (), {"scanner_state": scanner_state}
        )()
        streamer.trade_sound = sound

        asyncio.run(streamer.update_mover_symbols(["AAPL"]))

        self.assertEqual(sound.added_sounds, 0)
        self.assertEqual(scanner_state.watched, ["AAPL"])

    def test_new_scanner_symbol_plays_added_sound_once(self):
        class ScannerState:
            def __init__(self):
                self.watched = []
                self.candidates = []

            def add_watch_symbol(self, symbol):
                self.watched.append(symbol)

            def add_candidate(self, symbol):
                self.candidates.append(symbol)

        class Sound:
            def __init__(self):
                self.added_sounds = 0

            def play_scanner_ticker_added(self):
                self.added_sounds += 1

        scanner_state = ScannerState()
        sound = Sound()
        streamer = object.__new__(SchwabStreamer)
        streamer.scanner_symbols = []
        streamer.scanner_symbol_set = set()
        streamer.base_scanner_symbols = set()
        streamer.merge_scanner_file = False
        streamer.state_engine = type(
            "StateEngine", (), {"scanner_state": scanner_state}
        )()
        streamer.trade_sound = sound
        streamer._subscriptions_ready = False

        asyncio.run(streamer.update_mover_symbols(["AAPL"]))

        self.assertEqual(sound.added_sounds, 1)
        self.assertEqual(streamer.scanner_symbols, ["AAPL"])
