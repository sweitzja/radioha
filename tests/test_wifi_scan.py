"""Wi-Fi channel survey results from an ESP-NOW gateway."""

import unittest

import loader  # noqa: F401
from radioha import wifi_scan


class WifiScanTests(unittest.TestCase):
    def test_rows_become_rates_and_a_quietest_channel(self):
        rows = "1:450:-40:-62:5,2:90:-70:-80:0,3:0:0:0:0,4:0:0:0:0,5:9:-80:-85:0,6:45:-55:-70:2,7:0:0:0:0,8:0:0:0:0,9:0:0:0:0,10:0:0:0:0,11:90:-50:-60:3"
        result = wifi_scan.parse(rows, 450, 1, 100.0)
        first, third = result["channels"][0], result["channels"][2]
        self.assertEqual(first, {"channel": 1, "frames_per_s": 1000.0, "strongest_dbm": -40, "average_dbm": -62, "access_points": 5})
        self.assertEqual((third["frames_per_s"], third["strongest_dbm"]), (0.0, None))
        self.assertEqual((result["home_channel"], result["quietest"], len(result["channels"])), (1, 6, 11))

    def test_neighbouring_traffic_counts_against_a_channel(self):
        rows = "1:10:-40:-60:1,5:400:-40:-60:1,6:5:-40:-60:1,7:400:-40:-60:1,11:20:-40:-60:1"
        self.assertEqual(wifi_scan.parse(rows, 500, 6, 0)["quietest"], 1)

    def test_malformed_results_are_refused(self):
        for rows in ("", "1:2:3", "1:a:0:0:0", "20:1:0:0:0", "1:1:0:0:0,1:1:0:0:0"):
            self.assertIsNone(wifi_scan.parse(rows, 450, 1, 0))
        self.assertIsNone(wifi_scan.parse("1:1:-50:-50:0", 0, 1, 0))


if __name__ == "__main__":
    unittest.main()
