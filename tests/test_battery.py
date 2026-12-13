"""Check power classification and battery estimates against existing device state."""

import unittest

import loader  # noqa: F401
from radioha import battery


class BatteryTests(unittest.TestCase):
    def test_automatically_estimates_from_saved_voltages(self):
        cases = (
            ("makerfabs", "makerfabs_soil", None, 2.90, 90),
            ("wirelesstag", "wt_leak", None, 2.70, 50),
            ("lorawan", "lorawan_device", "makerfabs_agrosense_soil", 2.70, 70),
            ("lorawan", "lorawan_device", "makerfabs_agrosense_pipe_pressure", 4.0, 80),
            ("lorawan", "lorawan_device", "dragino-lht65n", 2.5, 0),
        )
        for protocol, kind, profile, voltage, estimate in cases:
            with self.subTest(protocol=protocol, profile=profile):
                device = {"protocol": protocol, "kind": kind, "state": {"battery_v": voltage}}
                self.assertTrue(battery.update_estimate(device, profile))
                self.assertEqual(device["state"], {"battery_v": voltage, "battery_estimate_pct": estimate})
                self.assertFalse(battery.update_estimate(device, profile))

    def test_power_override_and_reported_percentage(self):
        device = {"protocol": "lorawan", "kind": "lorawan_device", "state": {"battery_v": 2.7}}
        self.assertEqual(battery.power_type(device), "battery")
        self.assertFalse(battery.update_estimate(device))
        device["power_source"] = "aaa_2"
        self.assertTrue(battery.update_estimate(device))
        self.assertEqual(device["state"]["battery_estimate_pct"], 70)
        device["state"]["battery_pct"] = 0
        self.assertFalse(battery.update_estimate(device))
        self.assertEqual(device["state"], {"battery_pct": 0, "battery_v": 2.7})
        device["state"].pop("battery_pct")
        device["power_source"] = "external"
        self.assertFalse(battery.update_estimate(device, "makerfabs_agrosense_soil"))
        self.assertEqual(battery.power_type(device), "external")

    def test_devices_without_battery_readings(self):
        pico = {"protocol": "lutron_caseta", "kind": "pico", "state": {}}
        self.assertEqual(battery.power_type(pico), "battery")
        self.assertFalse(battery.update_estimate(pico))
        self.assertEqual(pico["state"], {})
        self.assertEqual(battery.power_type({**pico, "kind": "light"}), "external")
        self.assertEqual(battery.power_type({**pico, "protocol": "wirelesstag", "kind": "wt_hub"}), "external")

    def test_imported_units_stay_distinct(self):
        self.assertEqual(battery.formatter_readings({"batteryPercentage": 0, "battery_mv": 2910}, None),
                         {"battery_pct": 0, "battery_v": 2.91})
        self.assertEqual(battery.formatter_readings({"battery": 85}, "milesight-em300-th"), {"battery_pct": 85})
        self.assertEqual(battery.formatter_readings({"battery": 3.0, "battery_v": True, "battery_pct": 255}, None), {})
