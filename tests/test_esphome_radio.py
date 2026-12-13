"""Exercise the on-air ESPHome catalog and snapshot path without Home Assistant."""
from hashlib import sha256
from hmac import digest
from struct import pack
import unittest

import loader  # noqa: F401
from radioha import esphome_radio as radio
from radioha.tracker import Tracker

NODE = bytes.fromhex("102030405060")
KEY = bytes(range(32))
DEVICE = f"{radio.PROTOCOL}:{NODE.hex()}"


def string(value):
    data = value.encode()
    return bytes([len(data)]) + data


def descriptor(kind, channel, name, unit="", device_class=""):
    return (pack(">BIIBBB", kind, 0, channel, 1, 0, 0)
            + string(name) + string(unit) + string(device_class))


CATALOG = (pack(">I", 10) + string("Test node") + b"\x03"
           + descriptor(radio.NUMERIC, 7, "Outdoor temperature", "°C", "temperature")
           + descriptor(radio.BINARY, 7, "Door", device_class="door")
           + descriptor(radio.TEXT, 9, "Mode"))
SCHEMA = sha256(CATALOG).digest()[:4]


def packets(kind, boot, sequence, body, schema=SCHEMA):
    fragments = [body[i:i + radio.CHUNK_SIZE] for i in range(0, len(body), radio.CHUNK_SIZE)]
    for i, fragment in enumerate(fragments):
        data = radio.HEADER.pack(b"RH", kind, NODE, boot, sequence, schema, i, len(fragments)) + fragment
        yield data + digest(KEY, data, "sha256")[:radio.TAG_SIZE]


class ESPHomeRadioTests(unittest.TestCase):
    def setUp(self):
        self.tracker = Tracker()
        self.tracker.esphome_radio.keys[NODE.hex()] = KEY

    def feed(self, frame, now, gateway="esp32", protocol=radio.PROTOCOL):
        return self.tracker.handle(now, gateway, frame.hex(), -50, radio="test-radio", protocol=protocol)

    def test_catalog_then_snapshot_and_gateway_deduplication(self):
        first, second = packets(radio.SETUP, 1, 1, CATALOG)
        self.assertIsNone(self.feed(second, 10)["decode"]["ok"])
        self.assertFalse(self.tracker.devices)
        self.assertTrue(self.feed(first, 11)["decode"]["ok"])
        device = self.tracker.devices[DEVICE]
        self.assertEqual(len(device["esphome_sensors"]), 3)
        self.assertEqual(device["state"]["report_interval_s"], 10)
        self.assertNotIn("readings", device["state"])
        reading, = packets(radio.REPORT, 1, 2, b"\x07" + pack(">fB", 23.125, 0) + string("Éco"))
        self.assertTrue(self.feed(reading, 20)["decode"]["ok"])
        copy = self.feed(reading, 20.1, "lora", "makerfabs")
        self.assertEqual(set(copy["heard"]), {"esp32", "lora"})
        self.assertEqual(set(device["signal"]), {"esp32", "lora"})
        self.assertEqual(device["events"], 2)
        self.assertEqual(list(device["state"]["readings"].values()), [23.125, False, "Éco"])
        self.assertFalse(self.feed(reading, 21)["decode"]["ok"])

    def test_authentication_and_schema_mismatch(self):
        first, second = packets(radio.SETUP, 1, 1, CATALOG)
        self.assertFalse(self.feed(first[:-1] + bytes([first[-1] ^ 1]), 2)["decode"]["ok"])
        self.assertIsNone(self.feed(second, 3)["decode"]["ok"])
        missing_catalog, = packets(radio.REPORT, 1, 2, b"\x00")
        self.assertIsNone(self.feed(missing_catalog, 4)["decode"]["ok"])
        self.assertFalse(self.tracker.devices)
        self.assertTrue(self.feed(first, 5)["decode"]["ok"])
        wrong_schema, = packets(radio.REPORT, 1, 3, b"\x00", b"\0" * 4)
        self.assertIsNone(self.feed(wrong_schema, 6)["decode"]["ok"])
        self.assertEqual(self.tracker.devices[DEVICE]["esphome_counter"], [1, 1])

    def test_restart_accepts_new_boot_and_reports_invalid_samples(self):
        for frame in packets(radio.SETUP, 1, 12, CATALOG):
            self.feed(frame, 10)
        saved = self.tracker.devices
        self.setUp()
        self.tracker.devices = saved
        old_report, = packets(radio.REPORT, 1, 11, b"\x00")
        self.assertFalse(self.feed(old_report, 20)["decode"]["ok"])
        for frame in packets(radio.SETUP, 2, 1, CATALOG):
            self.feed(frame, 21)
        new_report, = packets(radio.REPORT, 2, 2, b"\x00")
        self.assertTrue(self.feed(new_report, 22)["decode"]["ok"])
        self.assertEqual(list(saved[DEVICE]["state"]["readings"].values()), [None, None, None])
