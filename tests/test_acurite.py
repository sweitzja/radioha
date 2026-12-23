"""AcuRite 5-in-1 (Iris) messages through the decoder and the RadioHA tracker.

The rows are from an RTL-SDR capture of 2026-12-22 (station 0dae on channel A, indoors, vane and cups still), taken
with rtl_433's generic pulse-width slicer next to its own AcuRite decoder. That slicer reports a short pulse as 1, so
the rows are inverted before decoding. The expected readings are what rtl_433 printed for the same transmissions.
"""
import unittest

import loader  # noqa: F401 - bootstrap the RadioHA modules without Home Assistant
from radioha import acurite, ook
from radioha.tracker import Tracker

# (captured row, repeat counter, expected readings)
CLIMATE_756 = [("325187fff67b50d0", 0), ("225187fff67b50c0", 1), ("125187fff67b50b0", 2)]      # 75.6 °F, 47 %
CLIMATE_757 = [("325187fff6fa504f", 0), ("225187fff6fa503f", 1), ("125187fff6fa502f", 2)]      # 75.7 °F, 47 %
WIND_RAIN = [("32518efffcfff90a", 0), ("22518efffcfff9fa", 1), ("12518efffcfff9ea", 2)]        # 270°, 0.06 in


def message(row: str) -> bytes:
    return acurite.invert(bytes.fromhex(row))


def build(message_type: int, wind_raw: int = 0, low4: int = 0, b5: int = 0, b6: int = 0, battery_ok: bool = True) -> bytes:
    """A valid message for station 0dae, channel A, with parity and checksum filled in."""
    def parity(value: int) -> int:
        return value | (0x80 if bin(value).count("1") % 2 else 0)
    body = [0xCD, 0xAE, parity(message_type | (0x40 if battery_ok else 0)), parity(wind_raw >> 3),
            parity((wind_raw & 0x07) << 4 | low4), parity(b5), parity(b6)]
    return bytes(body + [sum(body) & 0xFF])


class AcuriteDecoderTest(unittest.TestCase):
    def test_captured_climate_messages(self):
        for rows, celsius in ((CLIMATE_756, 24.22), (CLIMATE_757, 24.28)):
            for row, sequence in rows:
                with self.subTest(row=row):
                    info = acurite.decode(message(row))
                    self.assertEqual((info["kind"], info["device"], info["channel"], info["sequence"]),
                                     ("weather", "0dae", "A", sequence))
                    self.assertEqual(info["message_type"], 0x38)
                    self.assertEqual(info["values"], {"battery_low": False, "wind_speed_ms": 0.0,
                                                      "temperature": celsius, "humidity": 47})

    def test_captured_wind_and_rain_messages(self):
        for row, sequence in WIND_RAIN:
            with self.subTest(row=row):
                info = acurite.decode(message(row))
                self.assertEqual((info["device"], info["channel"], info["sequence"], info["message_type"]),
                                 ("0dae", "A", sequence, 0x31))
                self.assertEqual(info["values"], {"battery_low": False, "wind_speed_ms": 0.0,
                                                  "wind_direction_deg": 270.0, "rain_accumulation_mm": 1.524})

    def test_built_message_matches_a_captured_one(self):
        self.assertEqual(build(0x38, low4=9, b5=4, b6=47), message(CLIMATE_756[0][0]))
        self.assertEqual(build(0x31, low4=3, b6=6), message(WIND_RAIN[0][0]))

    def test_wind_speed_matches_values_rtl_433_reported(self):
        # Earlier the same evening rtl_433 printed 1.828, 4.311 and 5.139 km/h: counts 1, 4 and 5.
        for raw, kmh in ((1, 1.828), (4, 4.311), (5, 5.139), (0, 0.0)):
            info = acurite.decode(build(0x31, wind_raw=raw, low4=3))
            self.assertAlmostEqual(info["values"]["wind_speed_ms"] * 3.6, kmh, delta=0.02)

    def test_low_battery_and_cold(self):
        info = acurite.decode(build(0x38, low4=2, b5=0x10, b6=90, battery_ok=False))     # raw 272: -12.8 °F
        self.assertTrue(info["values"]["battery_low"])
        self.assertEqual(info["values"]["temperature"], -24.89)

    def test_damaged_or_foreign_messages_are_not_decoded(self):
        good = message(CLIMATE_756[0][0])
        self.assertEqual(acurite.decode(good[:7])["kind"], "raw")
        self.assertEqual(acurite.decode(good[:6] + bytes([good[6] ^ 1, good[7]]))["kind"], "acurite_bad")
        flipped = bytearray(good)
        flipped[5] ^= 0x01                                # a bit error with the checksum made to agree
        flipped[7] = sum(flipped[:7]) & 0xFF
        self.assertEqual(acurite.decode(bytes(flipped))["kind"], "acurite_bad")
        self.assertEqual(acurite.decode(bytes(8))["kind"], "acurite_bad")
        self.assertEqual(acurite.decode(bytes.fromhex(CLIMATE_756[0][0]))["kind"], "acurite_bad")   # not inverted
        self.assertEqual(acurite.decode(build(0x20))["kind"], "unknown")                           # another message type


class AcuriteTrackerTest(unittest.TestCase):
    def setUp(self):
        self.tracker = Tracker()
        self.new = []
        self.tracker.on_new_device = lambda dev: self.new.append(sorted(dev["state"]))

    def feed(self, t: float, row: str, gateway: str = "gw1", rssi: int = -60):
        return self.tracker.handle(t, gateway, message(row).hex(), rssi, protocol="acurite", frequency=433920000)

    def test_three_copies_on_two_gateways_are_one_report(self):
        for i, (row, _) in enumerate(CLIMATE_756):
            self.feed(100.0 + i * 0.07, row)
            rec = self.feed(100.01 + i * 0.07, row, gateway="gw2", rssi=-75)
        dev = self.tracker.devices["acurite:0dae"]
        self.assertEqual((dev["kind"], dev["protocol"], dev["packets"], dev["events"]), ("acurite_5n1", "acurite", 3, 1))
        self.assertEqual(rec["heard"], {"gw1": -60, "gw2": -75})
        self.assertEqual({gw: sig["rssi"] for gw, sig in dev["signal"].items()}, {"gw1": -60, "gw2": -75})
        self.assertEqual(dev["state"], {"battery_low": False, "wind_speed_ms": 0.0, "temperature": 24.22,
                                        "humidity": 47, "channel": "A", "at": 100.0})

        for i, (row, _) in enumerate(WIND_RAIN):
            self.feed(118.5 + i * 0.07, row)
        self.assertEqual((dev["packets"], dev["events"]), (6, 2))
        self.assertEqual(dev["state"]["wind_direction_deg"], 270.0)
        self.assertEqual(dev["state"]["rain_accumulation_mm"], 1.524)
        self.assertEqual(dev["state"]["temperature"], 24.22)             # kept from the other message type
        self.assertEqual(len(self.new), 3)                               # new device, then each set of readings

        for row, _ in CLIMATE_756:                                        # the same readings 37 s later: a new report
            self.feed(137.0, row)
        self.assertEqual(dev["events"], 3)

    def test_bad_message_makes_no_device(self):
        rec = self.tracker.handle(100.0, "gw1", CLIMATE_756[0][0], -60, protocol="acurite")
        self.assertEqual((rec["kind"], rec["device"], rec["decode"]["ok"]), ("acurite_bad", None, False))
        self.assertEqual(self.tracker.devices, {})


def pulses(data: bytes, stretch: int = 0) -> list[int]:
    """The pulse train of one message: four sync pulses, then a long pulse for 1 and a short one for 0.
    stretch lengthens every pulse and shortens every space, as a receiver's filter does."""
    train = [620 + stretch, -(600 - stretch)] * 4
    for byte in data:
        for bit in range(7, -1, -1):
            on = 408 if byte >> bit & 1 else 220
            train += [on + stretch, -(628 - on - stretch)]
    return train


class OokSlicerTest(unittest.TestCase):
    def test_edge_format_round_trip(self):
        train = [620, -600, 220, -408, 408, -220, 100, -40000]
        self.assertEqual(ook.format_edges(train), "826c0258" "80dc0198" "819800dc" "80647fff")
        self.assertEqual(ook.parse_edges(ook.format_edges(train)), train[:-1] + [-0x7FFF])
        with self.assertRaises(ValueError):
            ook.parse_edges("826c02")

    def test_three_copies_in_one_train_with_receiver_distortion(self):
        copies = [message(row) for row, _ in CLIMATE_756]
        for stretch in (-60, 0, 60):
            with self.subTest(stretch=stretch):
                train = [150, -90, 60, -2000]                               # noise before the burst
                for data in copies:
                    train += pulses(data, stretch)[:-1] + [-2300]           # the last space runs into the pause
                found = ook.messages(ook.parse_edges(ook.format_edges(train)))
                self.assertEqual(found, [("acurite", data) for data in copies])

    def test_noise_and_cut_messages_give_nothing(self):
        good = pulses(message(CLIMATE_756[0][0]))
        self.assertEqual(ook.messages([300, -300] * 200), [])                # steady pulses, no sync
        self.assertEqual(ook.messages(good[:-20]), [])                       # message cut short
        self.assertEqual(ook.messages(good[6:]), [])                         # only one sync pulse left
        self.assertEqual(ook.messages(good[:40] + [-5000] + good[40:]), [])  # a long silence inside a message
        self.assertEqual(len(ook.messages(good)), 1)

    def test_unmatched_train_is_described_as_raw(self):
        tracker = Tracker()
        rec = tracker.handle(100.0, "gw1", ook.format_edges([300, -300] * 30), -70, protocol="ook")
        self.assertEqual((rec["kind"], rec["device"]), ("raw", None))
        self.assertIn("60 edges", rec["summary"])


if __name__ == "__main__":
    unittest.main()
