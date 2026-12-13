"""Stock Makerfabs packets through the decoder and the RadioHA tracker."""
import unittest

import loader  # noqa: F401 - bootstrap the RadioHA modules without Home Assistant
from radioha import makerfabs
from radioha.tracker import Tracker

STOCK = b"ID010003 REPLY : SOIL INEDX:0 H:48.85 T:30.50 ADC:896 BAT:1016"


class MakerfabsTest(unittest.TestCase):
    def test_stock_packet_and_voltage(self):
        report = makerfabs.decode(STOCK)
        self.assertEqual(report["device"], "010003")
        self.assertEqual(report["counter"], 0)
        self.assertEqual(report["values"], {"soil_adc": 896, "humidity": 48.85, "temperature": 30.50,
                                           "battery_adc": 1016, "battery_v": 3.274})

    def test_fallback_for_unknown_and_invalid_packets(self):
        cases = (b"unrelated LoRa payload", STOCK + b" trailing text", STOCK.replace(b"1016", b"9000"))
        for payload in cases:
            with self.subTest(payload=payload):
                self.assertEqual(makerfabs.decode(payload)["kind"], "raw")

    def test_soil_and_battery_survive_missing_air_readings(self):
        report = makerfabs.decode(STOCK.replace(b"INEDX:0", b"INDEX:-32768").replace(b"48.85", b"nan"))
        self.assertEqual(report["counter"], -32768)
        self.assertNotIn("humidity", report["values"])
        self.assertEqual(report["values"]["battery_adc"], 1016)

    def test_two_gateways_one_device_and_hourly_reporting(self):
        tracker = Tracker()
        args = {"protocol": "makerfabs", "frequency": 915000000}
        first = tracker.handle(1000, "west", STOCK.hex(), -72, snr=7.5, **args)
        second = tracker.handle(1000.1, "east", STOCK.hex(), -64, snr=9.25, **args)
        self.assertIs(first, second)
        self.assertTrue(first["decode"]["ok"])
        device = tracker.devices["makerfabs:010003"]
        self.assertEqual(device["events"], 1)
        self.assertEqual(device["signal"]["east"]["snr"], 9.25)
        self.assertEqual(device["last_frequency_hz"], 915000000)
        self.assertEqual(Tracker.best_signal(device, 5500), ("east", -64))
        tracker.handle(5600, "west", STOCK.replace(b"INEDX:0", b"INEDX:1").hex(), -70, **args)
        self.assertEqual(device["events"], 2)
        self.assertEqual(device["state"]["counter"], 1)
        self.assertEqual(device["state"]["soil_moisture_pct"], 0)

    def test_live_packet_reports_decode_failure_for_unknown_bytes(self):
        packet = Tracker().handle(1000, "west", b"unrelated LoRa payload".hex(), -72, protocol="makerfabs")
        self.assertFalse(packet["decode"]["ok"])
        self.assertEqual(bytes.fromhex(packet["hex"]), b"unrelated LoRa payload")

    def test_soil_adc_calibration(self):
        self.assertEqual(makerfabs.moisture_percentage(722, makerfabs.V3_REFERENCE), 50)
        self.assertEqual(makerfabs.moisture_percentage(500, makerfabs.V3_REFERENCE), 100)
        self.assertEqual(makerfabs.moisture_percentage(900, makerfabs.V3_REFERENCE), 0)
        self.assertEqual(makerfabs.moisture_percentage(600, makerfabs.check_moisture_calibration(300, 900)), 50)
        with self.assertRaises(ValueError):
            makerfabs.check_moisture_calibration(500, 500)

    def test_last_frequency_follows_retuned_reception(self):
        tracker = Tracker()
        packet = STOCK.hex()
        tracker.handle(1000, "west", packet, -72, protocol="makerfabs", frequency=915000000)
        tracker.handle(5500, "east", packet, -64, protocol="makerfabs", frequency=916000000)
        tracker.handle(5501, "east", packet, -63, protocol="makerfabs")
        self.assertEqual(tracker.devices["makerfabs:010003"]["last_frequency_hz"], 916000000)


if __name__ == "__main__":
    unittest.main()
