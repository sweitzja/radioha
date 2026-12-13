"""Keep the existing CC1101 sweep and the 915 MHz sweep on their own bands."""
import unittest

import loader  # noqa: F401
from radioha import spectrum


class SpectrumTest(unittest.TestCase):
    def test_profile_bounds(self):
        self.assertEqual(spectrum.scan_range(430, 438), (430000, 438000))
        self.assertEqual(spectrum.scan_range(908, 916, spectrum.SX127X), (908000, 916000))
        for start, end, profile in (
            (908, 916, spectrum.CC1101),
            (430, 438, spectrum.SX127X),
            (901.95, 902, spectrum.SX127X),
            (927.95, 928.05, spectrum.SX127X),
            (908.01, 916, spectrum.SX127X),
            (908, 916.05, spectrum.SX127X),
        ):
            with self.subTest(start=start, end=end, profile=profile):
                with self.assertRaises(ValueError):
                    spectrum.scan_range(start, end, profile)

    def test_sx127x_history_merges_weak_readings_and_deduplicates_batches(self):
        history = {}
        scan = {"first": 915000, "last": 915050, "seen": set(), "rssi_floor": -314}
        rows = "915000,8,-2456,-300,0;915050,8,-1424,-160,2;"
        spectrum.record(history, rows, scan, 1)
        spectrum.record(history, rows + "433600,8,-1500,-160,1;", scan, 2)
        weak, busy = spectrum.channel_views(history)
        self.assertEqual((weak["mean"], weak["peak"], weak["scans"], weak["last"]), (-153.5, -150, 1, 1))
        self.assertEqual((busy["busy"], busy["samples"]), (25, 8))
        self.assertEqual(scan["seen"], {915000, 915050})

    def test_cc1101_keeps_existing_rssi_limits(self):
        history = {}
        scan = {"first": 433600, "last": 433650, "seen": set()}
        spectrum.record(history, "433600,8,-2456,-300,0;433650,8,-1424,-160,2;", scan, 1)
        self.assertEqual(scan["seen"], {433650})
