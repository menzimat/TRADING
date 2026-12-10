import unittest
from time import monotonic
from types import SimpleNamespace

from trading_app.models.scanner_symbol import ScannerTick
from trading_app.scanner.scanner_state import ScannerState


class ScannerVolumeSnapshotTests(unittest.TestCase):
    def test_display_and_dirty_snapshots_use_raw_60_second_volume_change(self):
        state = ScannerState(SimpleNamespace(history_update_frequency=500))
        symbol = state.ensure_symbol("AAPL")
        symbol.history.append(
            ScannerTick(monotonic() - 61, price=1.25, cumulative_volume=1_000)
        )
        symbol.total_volume = 1_250
        symbol.dirty = True

        display = state.get_display_snapshot()["AAPL"]
        dirty = state.dirty_snapshot()["AAPL"]

        self.assertEqual(display["volume_change_60s"], 250)
        self.assertEqual(dirty["volume_change_60s"], 250)
        self.assertNotIn("volume_pct", display)
        self.assertNotIn("volume_pct", dirty)
