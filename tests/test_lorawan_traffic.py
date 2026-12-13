import unittest

import loader  # noqa: F401
from radioha import lorawan_traffic as traffic
from radioha import tracker

UPLINK = bytes.fromhex("40" "7c1a0001" "82" "0a00" "0206" "02" "aabbcc" "11223344")
JOIN = bytes.fromhex("00" "0102030405060708" "785b46feffda3bd8" "3412" "deadbeef")


class AirtimeTest(unittest.TestCase):
    def test_known_times_on_air(self):
        # From the SX127x data sheet's formula: 23 bytes at SF7 125 kHz is 61.7 ms; at SF10 125 kHz, 370.7 ms.
        self.assertAlmostEqual(traffic.airtime_ms(23, "SF7BW125"), 61.7, delta=0.1)
        self.assertAlmostEqual(traffic.airtime_ms(23, "SF10BW125"), 370.7, delta=0.1)
        self.assertLess(traffic.airtime_ms(20, "SF7BW500", crc=False), traffic.airtime_ms(20, "SF7BW500"))
        self.assertEqual(traffic.airtime_ms(23, None), 0.0)
        self.assertLess(traffic.airtime_ms(23, "ESPNOW"), 1)


class ParseTest(unittest.TestCase):
    def test_data_uplink(self):
        frame = traffic.parse(UPLINK)
        self.assertEqual(frame["type"], "Unconfirmed uplink")
        self.assertEqual((frame["dev_addr"], frame["fcnt"], frame["fport"]), ("01001A7C", 10, 2))
        self.assertTrue(frame["adr"])
        self.assertEqual(frame["mac"], [{"name": "LinkCheckReq", "data": ""}, {"name": "DevStatusAns", "data": ""}])
        self.assertEqual((frame["frm_payload"], frame["mic"]), ("aabbcc", "11223344"))

    def test_join_request(self):
        frame = traffic.parse(JOIN)
        self.assertEqual((frame["type"], frame["dev_eui"], frame["join_eui"], frame["dev_nonce"]),
                         ("Join request", "D83BDAFFFE465B78", "0807060504030201", 0x1234))

    def test_network_commands_have_their_own_lengths(self):
        self.assertEqual(traffic.mac_commands(bytes.fromhex("020a03" "0d0102030405"), False),
                         [{"name": "LinkCheckAns", "data": "0a03"}, {"name": "DeviceTimeAns", "data": "0102030405"}])
        self.assertEqual(traffic.mac_commands(bytes.fromhex("0350ff0001"), False), [{"name": "LinkADRReq", "data": "50ff0001"}])
        self.assertEqual(traffic.mac_commands(bytes.fromhex("7f01"), True), [{"name": "Unknown 0x7F", "data": "01"}])


class MarginTest(unittest.TestCase):
    def test_margin_is_snr_above_the_floor_for_the_data_rate(self):
        self.assertEqual(tracker.snr_floor("SF7BW125"), -7.5)
        self.assertEqual(tracker.snr_floor("SF10BW125"), -15.0)
        self.assertEqual(tracker.snr_floor("SF12BW500"), -20.0)
        self.assertIsNone(tracker.snr_floor("ESPNOW"))
        self.assertEqual(tracker.link_margin(-100, -5.0, "SF7BW125"), 2.5)
        self.assertEqual(tracker.link_margin(-100, -5.0, "SF10BW125"), 10.0)
        self.assertEqual(tracker.link_margin(-60, None, "ESPNOW"), 35.0)
        self.assertIsNone(tracker.link_margin(-60, None, "SF7BW125"))

    def test_best_margin_picks_the_gateway_with_most_to_spare(self):
        dev = {"kind": "lorawan", "signal": {
            "near": {"rssi": -50, "last": 9990.0, "snr": -4.0, "data_rate": "SF7BW125"},
            "far": {"rssi": -110, "last": 9995.0, "snr": 6.0, "data_rate": "SF7BW125"},
            "link": {"rssi": -80, "last": 9999.0, "data_rate": "ESPNOW"},
            "stale": {"rssi": -20, "last": 1.0, "snr": 14.0, "data_rate": "SF7BW125"},
            "relay": {"rssi": None, "last": None, "relay_rssi": -40}}}
        best = tracker.Tracker.best_margin(dev, 10000.0, 3600)
        self.assertEqual((best["gateway"], best["margin"]), ("link", 15.0))
        del dev["signal"]["link"]
        best = tracker.Tracker.best_margin(dev, 10000.0, 3600)
        self.assertEqual((best["gateway"], best["margin"], best["floor"]), ("far", 13.5, -7.5))
        self.assertIsNone(tracker.Tracker.best_margin({"kind": "pico", "signal": {"g": {"rssi": -50, "last": 999.0}}}, 1000.0))


class TrafficTest(unittest.TestCase):
    def test_copies_merge_and_totals_add_up(self):
        log = traffic.Traffic()
        log.uplink("gw-a", UPLINK, rssi=-90, snr=5.0, data_rate="SF7BW125", frequency_hz=904_300_000, at=1000.0)
        log.uplink("gw-b", UPLINK, rssi=-60, snr=9.0, data_rate="SF7BW125", frequency_hz=904_300_000, at=1000.2)
        log.uplink("gw-a", UPLINK, rssi=-90, snr=5.0, data_rate="SF7BW125", frequency_hz=904_300_000, at=1010.0)
        log.uplink("gw-a", JOIN, rssi=-80, snr=4.0, data_rate="SF10BW125", frequency_hz=903_900_000, at=1070.0)
        log.downlink("gw-b", bytes.fromhex("60" "7c1a0001" "20" "0100" "aabbccdd"), data_rate="SF7BW500",
                     frequency_hz=923_300_000, result="NONE", power=14, at=1001.0)
        view = log.view(3600, 10, now=1100.0)
        self.assertEqual([p["dir"] for p in view["packets"]], ["down", "up", "up", "up"])      # newest arrival first
        first = view["packets"][-1]
        self.assertEqual([seen["gateway"] for seen in first["gateways"]], ["gw-b", "gw-a"])      # strongest first
        self.assertEqual(view["packets"][0]["result"], "NONE")
        minutes = {start: (up, down) for start, up, down in view["series"]}
        self.assertEqual(minutes[960][0]["SF7BW125"][0], 2)
        self.assertEqual(minutes[960][1]["SF7BW500"][0], 1)
        self.assertEqual(minutes[1020][0]["SF10BW125"][0], 1)
        self.assertEqual(view["channels"]["904300000"][0], 2)
        self.assertEqual(view["devices"]["01001A7C"][0], 2)
        self.assertEqual(view["devices"]["D83BDAFFFE465B78"][0], 1)
        self.assertEqual(log.view(300, 0, now=1400.0)["series"], [])

    def test_signal_histograms_count_each_lora_reception(self):
        log = traffic.Traffic()
        log.uplink("gw-a", UPLINK, rssi=-90, snr=5.4, data_rate="SF7BW125", frequency_hz=904_300_000, at=1000.0)
        log.uplink("gw-b", UPLINK, rssi=-61, snr=9.6, data_rate="SF7BW125", frequency_hz=904_300_000, at=1000.2)
        log.uplink("gw-a", UPLINK, rssi=-90, snr=5.4, data_rate="SF7BW125", frequency_hz=904_300_000, at=1000.3)   # repeat
        log.uplink("gw-c", JOIN, rssi=-30, snr=None, data_rate="ESPNOW", frequency_hz=0, at=1001.0)
        view = log.view(3600, 0, now=1100.0)
        self.assertEqual(view["snr"], {"5": 1, "10": 1})
        self.assertEqual(view["rssi"], {"-90": 1, "-61": 1})

    def test_old_minutes_are_dropped(self):
        log = traffic.Traffic()
        log.uplink("gw", UPLINK, rssi=-90, snr=1.0, data_rate="SF7BW125", frequency_hz=904_300_000, at=0.0)
        log.uplink("gw", JOIN, rssi=-90, snr=1.0, data_rate="SF7BW125", frequency_hz=904_300_000, at=traffic.MINUTES * 60.0)
        self.assertEqual(len(log.view(86400, 0, now=traffic.MINUTES * 60.0)["series"]), 1)


if __name__ == "__main__":
    unittest.main()
