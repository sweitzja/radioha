"""The protocol library: what each protocol's state is for a given set of deployed gateways."""
import unittest

import loader  # noqa: F401
from radioha import protocols

CC1101 = {"key": "radioha-gateway", "name": "RadioHA Gateway", "supported_protocols": ["lutron_caseta", "wirelesstag"],
          "config": {"protocol": "lutron_caseta", "entities": {"sync": "text.sync"}, "frequency_bounds": [387, 464]}, "lorawan": None, "radios": {},
          "capture_supported": True}
MAKERFABS = {"key": "radioha-makerfabs", "name": "RadioHA Makerfabs", "supported_protocols": ["esphome_radio", "makerfabs"],
             "config": {"protocol": "makerfabs", "entities": {}}, "lorawan": None, "radios": {}, "capture_supported": False}
LILYGO = {"key": "lorawan-3c84", "name": "LilyGO", "supported_protocols": ["lorawan"], "config": {"protocol": "lorawan", "entities": {}},
          "lorawan": {"eui": "3c84", "channel_plan": "US915 sub-band 2"}, "radios": {}, "capture_supported": False}
LIBRARY = [
    {"name": "Acurite 609TXC", "category": "weather and climate", "keying": "OOK", "coding": "gap length",
     "frequencies_mhz": [433.92], "fields": ["temperature_C"], "source": "rtl_433 src/devices/acurite.c"},
    {"name": "Fine Offset WH51", "category": "weather and climate", "keying": "FSK", "coding": "plain bits (NRZ)",
     "frequencies_mhz": [433.92, 868.3, 915.0], "fields": ["moisture"], "source": "rtl_433"},
    {"name": "Remote with no stated frequency", "category": "remotes and switches", "keying": "OOK", "coding": "pulse length",
     "fields": ["button"], "source": "rtl_433"},
    {"name": "Japan-only sensor", "category": "other", "keying": "FSK", "coding": "plain bits (NRZ)", "frequencies_mhz": [345.0],
     "source": "rtl_433"},
]


def states(gateways):
    return {p["id"]: p["state"] for p in protocols.catalog(gateways, LIBRARY, 280)["protocols"]}


class CatalogTests(unittest.TestCase):
    def test_radio_types_follow_the_firmware(self):
        self.assertEqual([protocols.radio_types(g) for g in (CC1101, MAKERFABS, LILYGO)], [["CC1101"], ["SX127x"], ["SX1302"]])

    def test_all_three_gateways(self):
        found = states([CC1101, MAKERFABS, LILYGO])
        self.assertEqual(found["lutron_caseta"], "running")
        self.assertEqual(found["wirelesstag"], "ready")              # same radio, set to Caseta
        self.assertEqual((found["makerfabs"], found["lorawan"]), ("running", "running"))
        self.assertEqual(found["rtl433-acurite-609txc"], "capture")
        self.assertEqual(found["rtl433-fine-offset-wh51"], "no_decoder")
        self.assertEqual(found["rtl433-remote-with-no-stated-frequency"], "capture")
        self.assertEqual(found["rtl433-japan-only-sensor"], "no_radio")     # the chip tunes 345 MHz, this gateway does not

    def test_only_the_lorawan_gateway(self):
        result = protocols.catalog([LILYGO], LIBRARY, 280)
        found = {p["id"]: p for p in result["protocols"]}
        self.assertEqual(found["lorawan"]["profiles"], 280)
        self.assertEqual(found["lutron_caseta"]["state"], "no_radio")
        self.assertIn("CC1101", found["lutron_caseta"]["reason"])
        self.assertEqual(found["rtl433-acurite-609txc"]["state"], "no_radio")
        self.assertEqual(found["rtl433-acurite-609txc"]["radios"], ["CC1101"])
        self.assertEqual(result["counts"], {"running": 1, "ready": 0, "capture": 0, "no_decoder": 0, "no_radio": 8})

    def test_makerfabs_alone_reaches_only_its_band(self):
        found = states([MAKERFABS])
        self.assertEqual(found["rtl433-fine-offset-wh51"], "no_decoder")     # one of its frequencies is 915
        self.assertEqual(found["rtl433-acurite-609txc"], "no_radio")
        self.assertEqual(found["rtl433-remote-with-no-stated-frequency"], "no_decoder")  # keying fits, no pulse capture

    def test_the_shipped_library_loads(self):
        library = protocols.load_library()
        self.assertGreater(len(library), 250)
        result = protocols.catalog([CC1101, MAKERFABS, LILYGO], library, 280)
        self.assertEqual(sum(result["counts"].values()), len(result["protocols"]))
        self.assertEqual(len({p["id"] for p in result["protocols"]}), len(result["protocols"]))


if __name__ == "__main__":
    unittest.main()
