from types import SimpleNamespace
import unittest
from unittest.mock import patch

from trading_app.schwab_streamer import SchwabStreamer


def make_state_engine(momentum):
    return SimpleNamespace(
        config=SimpleNamespace(momentum=momentum),
        scanner_state=SimpleNamespace(add_watch_symbol=lambda symbol: None),
    )


class SchwabMomentumConfigTests(unittest.TestCase):
    def test_streamer_initializes_movers_defaults_when_scanner_is_disabled(self):
        with (
            patch.object(SchwabStreamer, "load_symbols", return_value=[]),
            patch.object(SchwabStreamer, "load_scanner_symbols", return_value=[]),
        ):
            streamer = SchwabStreamer(
                client=object(), bus=None,
                state_engine=make_state_engine({"enabled": False}),
            )

        self.assertFalse(streamer.momentum_enabled)
        self.assertFalse(streamer.use_schwab_movers)
        self.assertEqual(streamer.movers_poll_interval, 6)
        self.assertEqual(streamer.min_volume, 5_000_000)

    def test_streamer_rejects_unknown_momentum_configuration_keys(self):
        with (
            patch.object(SchwabStreamer, "load_symbols", return_value=[]),
            patch.object(SchwabStreamer, "load_scanner_symbols", return_value=[]),
            self.assertRaisesRegex(ValueError, "Unknown momentum configuration keys"),
        ):
            SchwabStreamer(
                client=object(), bus=None,
                state_engine=make_state_engine({"enabled": False, "mystery": True}),
            )
