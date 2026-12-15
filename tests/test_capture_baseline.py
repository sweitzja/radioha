"""A gateway's capture rate counts only the packets a device sent after that gateway first heard it."""
import unittest

import loader  # noqa: F401
from radioha.tracker import Tracker


def _device(packets):
    return {"packets": packets, "signal": {}}


class CaptureBaseline(unittest.TestCase):
    def test_new_gateway_starts_at_the_current_packet(self):
        dev = _device(500)                       # the 500th packet is the first this gateway hears
        Tracker._signal(dev, "gw", -60, 1.0, False)
        sig = dev["signal"]["gw"]
        self.assertEqual((sig["base_packets"], sig["base_count"], sig["count"]), (499, 0, 1))
        self.assertEqual(sig["count"] - sig["base_count"], dev["packets"] - sig["base_packets"])

    def test_record_from_before_the_baseline_keeps_its_old_count_out(self):
        dev = _device(1000)
        dev["signal"]["gw"] = {"rssi": -70, "avg": -70.0, "last": 0.5, "count": 400}
        Tracker._signal(dev, "gw", -70, 1.0, False)
        sig = dev["signal"]["gw"]
        self.assertEqual((sig["base_packets"], sig["base_count"], sig["count"]), (999, 400, 401))

    def test_missed_packets_lower_the_rate(self):
        dev = _device(10)
        Tracker._signal(dev, "gw", -60, 1.0, False)
        dev["packets"] = 14                      # four more packets, this gateway hears only the last
        Tracker._signal(dev, "gw", -60, 2.0, False)
        sig = dev["signal"]["gw"]
        self.assertEqual((sig["count"] - sig["base_count"], dev["packets"] - sig["base_packets"]), (2, 5))

    def test_relayed_copy_sets_no_baseline(self):
        dev = _device(3)
        Tracker._signal(dev, "gw", -60, 1.0, True)
        self.assertNotIn("base_packets", dev["signal"]["gw"])


if __name__ == "__main__":
    unittest.main()
