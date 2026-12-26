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
        self.assertEqual(result["counts"], {"running": 1, "ready": 0, "capture": 0, "no_decoder": 0, "no_radio": 10})   # single-channel LoRaWAN needs an SX127x, so no_radio on this SX1302 gateway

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


SENSOR_433 = {"key": "radioha-lilygo-433", "name": "RadioHA LilyGO 433", "supported_protocols": ["lutron_caseta", "ook"],
              "config": {"protocol": "ook", "configurable": True, "options": ["ook", "lutron_caseta"], "entities": {},
                         "frequency_bounds": [433.05, 434.79]}, "lorawan": None, "radios": {}, "capture_supported": False}
CC1101_SET = {**CC1101, "config": {**CC1101["config"], "configurable": True, "options": ["lutron_caseta", "wirelesstag"]}}


def rows(gateways, counts=None):
    found = protocols.catalog(gateways, LIBRARY, 280, counts)
    return {p["id"]: p for p in found["protocols"]}, found


class ListeningTests(unittest.TestCase):
    def test_sensor_gateway_is_an_sx127x_even_though_it_offers_caseta(self):
        self.assertEqual(protocols.radio_types(SENSOR_433), ["SX127x"])
        self.assertEqual(protocols.radio_types(CC1101), ["CC1101"])

    def test_acurite_runs_on_the_shared_433_setting(self):
        found, _ = rows([SENSOR_433])
        self.assertEqual(found["acurite"]["state"], "running")
        self.assertEqual(found["acurite"]["choices"],
                         [{"gateway": "radioha-lilygo-433", "name": "RadioHA LilyGO 433", "active": True, "setting": "ook",
                           "frequency": 433.92, "stops": [], "open": False, "manual": False}])
        self.assertEqual(found["lutron_caseta"]["state"], "ready")

    def test_switching_the_only_gateway_says_what_stops(self):
        found, _ = rows([SENSOR_433], {"acurite": 1})
        choice = found["lutron_caseta"]["choices"][0]
        self.assertEqual((choice["active"], choice["setting"], choice["frequency"]), (False, "lutron_caseta", 433.6028))
        self.assertEqual(choice["stops"], [{"name": "AcuRite 5-in-1 weather station (Iris)", "covered": False, "by": [],
                                            "devices": 1}])
        self.assertFalse(choice["open"])

    def test_gateway_with_no_devices_on_its_setting_is_open(self):
        found, _ = rows([SENSOR_433])                                   # no AcuRite device known: nothing to lose
        choice = found["lutron_caseta"]["choices"][0]
        self.assertEqual((choice["stops"], choice["open"]), ([], True))

    def test_generic_gateway_offers_fsk_families_through_listen_options(self):
        generic = {**SENSOR_433, "config": {**SENSOR_433["config"], "options": ["ook", "fsk"],
                                            "listen_options": ["ook", "lutron_caseta"]}}
        found, _ = rows([generic])
        self.assertEqual([c["setting"] for c in found["lutron_caseta"]["choices"]], ["lutron_caseta"])
        listening = {**generic, "config": {**generic["config"], "protocol": "lutron_caseta"}}
        found, _ = rows([listening], {"lutron_caseta": 5})
        self.assertEqual(found["lutron_caseta"]["state"], "running")
        self.assertEqual(found["acurite"]["choices"][0]["stops"][0]["name"], "Lutron Caseta / Clear Connect Type A")

    def test_second_gateway_keeps_caseta_covered(self):
        found, _ = rows([CC1101_SET, {**SENSOR_433, "config": {**SENSOR_433["config"], "protocol": "lutron_caseta"}}],
                        {"lutron_caseta": 26})
        self.assertEqual(found["lutron_caseta"]["state"], "running")
        choice = found["acurite"]["choices"][0]
        self.assertEqual(choice["stops"], [{"name": "Lutron Caseta / Clear Connect Type A", "covered": True,
                                            "by": ["RadioHA Gateway"], "devices": 26}])
        wirelesstag = found["wirelesstag"]["choices"][0]
        self.assertEqual((wirelesstag["gateway"], wirelesstag["manual"]), ("radioha-gateway", True))
        self.assertEqual(wirelesstag["stops"][0]["covered"], True)       # the LilyGO is on Caseta too

    def test_gateway_without_settings_offers_no_switch(self):
        found, _ = rows([CC1101])                                       # no configuration entities reported
        self.assertEqual(found["wirelesstag"]["choices"], [])

    def test_devices_nothing_listens_for(self):
        _, found = rows([SENSOR_433], {"lutron_caseta": 26, "acurite": 1, "wirelesstag": 3})
        self.assertEqual(found["unheard"], [{"id": "lutron_caseta", "name": "Lutron Caseta / Clear Connect Type A",
                                             "devices": 26, "state": "ready"},
                                            {"id": "wirelesstag", "name": "WirelessTag sensor tags", "devices": 3,
                                             "state": "no_radio"}])
        _, found = rows([CC1101_SET, SENSOR_433], {"lutron_caseta": 26, "acurite": 1})
        self.assertEqual(found["unheard"], [])


if __name__ == "__main__":
    unittest.main()
