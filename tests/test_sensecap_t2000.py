"""SenseCAP T2000 tracker uplinks, laid out as in Seeed's published decoder."""
import unittest

import loader  # noqa: F401 - bootstrap RadioHA without Home Assistant
from radioha.lorawan_sensecap_t2000 import decode_t2000

TIME = 1_700_000_000
HEAD = "0000" + "00" + f"{TIME:08x}"                         # no event, motion 0, time of the fix
LON = (-122_419_400).to_bytes(4, "big", signed=True).hex()   # -122.4194
LAT = (37_774_900).to_bytes(4, "big", signed=True).hex()     # 37.7749
ACCEL = "0010" + "fff0" + "03e8"                             # 16, -16, 1000
QUIET = {"event": "none", "sos": False, "tamper": False}
# mode periodic, strategy 3, heartbeat 720 min, periodic 60 min, event 5 min, accelerometer on, anti-theft off
MODE = "01" + "03" + "02d0" + "003c" + "0005" + "01" + "00"
# motion on, threshold 30, start interval 5 min; motionless on, 360 min; shock off, threshold 300
MOTION = "01" + "001e" + "0005" + "01" + "0168" + "00" + "012c"
MODE_READINGS = {"work_mode": "periodic", "report_interval_s": 3600, "positioning_strategy": 3,
                 "accelerometer_enabled": True, "anti_theft_enabled": False}
MOTION_READINGS = {"motion_detection_enabled": True, "motion_start_interval_s": 300,
                   "motionless_detection_enabled": True, "motionless_timeout_s": 21600,
                   "shock_detection_enabled": False}
AP1, AP2, EMPTY = "aabbccddeeff" + "c4", "112233445566" + "b0", "ffffffffffff" + "00"


def decode(text: str, port: int = 5) -> dict:
    return decode_t2000(port, bytes.fromhex(text))


class T2000Tests(unittest.TestCase):
    def test_gnss_position_and_battery(self):
        self.assertEqual(decode("2e" + HEAD + LON + LAT + "49"), {
            **QUIET, "latitude": 37.7749, "longitude": -122.4194, "position_time": TIME,
            "position_source": "GNSS", "positioning": "ok", "battery_pct": 73})

    def test_gnss_position_with_acceleration(self):
        self.assertEqual(decode("2b" + HEAD + ACCEL + LON + LAT + "32"), {
            **QUIET, "accel_x": 16, "accel_y": -16, "accel_z": 1000, "latitude": 37.7749, "longitude": -122.4194,
            "position_time": TIME, "position_source": "GNSS", "positioning": "ok", "battery_pct": 50})

    def test_southern_and_eastern_coordinates(self):
        lon = (151_209_300).to_bytes(4, "big", signed=True).hex()
        lat = (-33_868_800).to_bytes(4, "big", signed=True).hex()
        readings = decode("2e" + HEAD + lon + lat + "49")
        self.assertEqual((readings["latitude"], readings["longitude"]), (-33.8688, 151.2093))

    def test_empty_or_impossible_position_is_not_a_position(self):
        for lon, lat in (("00000000", "00000000"), ("7fffffff", LAT), (LON, "7fffffff")):
            readings = decode("2e" + HEAD + lon + lat + "49")
            self.assertEqual(readings, {**QUIET, "battery_pct": 73})

    def test_events_sos_and_tamper(self):
        readings = decode("2e" + "0141" + "07" + f"{TIME:08x}" + LON + LAT + "49")
        self.assertEqual(readings["event"], "started moving, SOS, tamper")
        self.assertTrue(readings["sos"])
        self.assertTrue(readings["tamper"])
        readings = decode("2e" + "008a" + "00" + f"{TIME:08x}" + LON + LAT + "49")
        self.assertEqual(readings["event"], "stopped moving, shock, button pressed")
        self.assertFalse(readings["sos"])
        self.assertFalse(readings["tamper"])

    def test_missing_acceleration_axis_is_left_out(self):
        readings = decode("2b" + HEAD + "8000" + "fff0" + "8000" + LON + LAT + "32")
        self.assertEqual(readings["accel_y"], -16)
        self.assertNotIn("accel_x", readings)
        self.assertNotIn("accel_z", readings)

    def test_battery_out_of_range_is_left_out(self):
        self.assertNotIn("battery_pct", decode("2e" + HEAD + LON + LAT + "ff"))
        self.assertEqual(decode("2e" + HEAD + LON + LAT + "64")["battery_pct"], 100)

    def test_wifi_scan_counts_access_points(self):
        self.assertEqual(decode("2f" + HEAD + "55" + "03" + AP1 + AP2 + EMPTY), {
            **QUIET, "wifi_seen": 2, "position_source": "Wi-Fi scan", "battery_pct": 85})

    def test_wifi_scan_with_acceleration(self):
        self.assertEqual(decode("2c" + HEAD + ACCEL + "55" + "02" + AP1 + AP2), {
            **QUIET, "accel_x": 16, "accel_y": -16, "accel_z": 1000, "wifi_seen": 2,
            "position_source": "Wi-Fi scan", "battery_pct": 85})

    def test_bluetooth_scans(self):
        self.assertEqual(decode("30" + HEAD + "40" + "01" + AP1), {
            **QUIET, "bluetooth_seen": 1, "position_source": "Bluetooth scan", "battery_pct": 64})
        readings = decode("2d" + HEAD + ACCEL + "40" + "03" + AP1 + AP2 + AP1)
        self.assertEqual((readings["bluetooth_seen"], readings["accel_z"], readings["battery_pct"]), (3, 1000, 64))
        self.assertNotIn("wifi_seen", readings)
        self.assertNotIn("latitude", readings)

    def test_scan_that_found_nothing(self):
        self.assertEqual(decode("2f" + HEAD + "55" + "00"), {
            **QUIET, "wifi_seen": 0, "position_source": "Wi-Fi scan", "battery_pct": 85})
        self.assertEqual(decode("2d" + HEAD + ACCEL + "55" + "00")["bluetooth_seen"], 0)

    def test_scan_length_follows_its_count(self):
        readings = decode("2f" + HEAD + "55" + "02" + AP1 + AP2 + "2a" + "50" + "00" + "00" + "00" + "00")
        self.assertEqual((readings["wifi_seen"], readings["battery_pct"], readings["work_mode"]), (2, 80, "standby"))

    def test_failed_positioning_keeps_no_coordinates(self):
        self.assertEqual(decode("32" + "01" + "0000" + f"{TIME:08x}" + "3c"), {
            "positioning": "GNSS scan timed out", **QUIET, "battery_pct": 60})
        self.assertEqual(decode("31" + "0f" + "0100" + f"{TIME:08x}" + ACCEL + "3c"), {
            "positioning": "GNSS and Bluetooth scans timed out", "event": "tamper", "sos": False, "tamper": True,
            "accel_x": 16, "accel_y": -16, "accel_z": 1000, "battery_pct": 60})
        self.assertEqual(decode("32" + "63" + "0000" + f"{TIME:08x}" + "3c")["positioning"], "failed (99)")
        self.assertEqual(decode("32" + "00" + "0000" + f"{TIME:08x}" + "3c")["positioning"], "ok")

    def test_positioning_error(self):
        self.assertEqual(decode("0d" + "00000002"), {"positioning": "satellite almanac too old"})
        self.assertEqual(decode("0d" + "00000009"), {"positioning": "failed (9)"})

    def test_heartbeat(self):
        self.assertEqual(decode("2a" + "50" + "02" + "01" + "01" + "01"), {
            "battery_pct": 80, "work_mode": "event", "positioning_strategy": 1,
            "accelerometer_enabled": True, "anti_theft_enabled": True})

    def test_device_status_after_joining(self):
        frame = ("27" + "5a" + "0105" + "0102" + MODE + "1e" + MOTION + "0a" + "02" + "feaa" + "00" * 14)
        self.assertEqual(len(frame), 92)
        self.assertEqual(decode(frame), {"battery_pct": 90, "firmware": "1.5", "hardware": "1.2",
                                         **MODE_READINGS, **MOTION_READINGS})

    def test_settings_frames(self):
        frame = "28" + MODE + "1e" + "0a" + "00" + "00" * 16
        self.assertEqual(len(frame), 60)
        self.assertEqual(decode(frame), MODE_READINGS)
        self.assertEqual(decode("29" + MOTION), MOTION_READINGS)

    def test_report_interval_follows_the_work_mode(self):
        tail = "02d0" + "003c" + "0005" + "00" + "00" + "1e" + "0a" + "00" + "00" * 16
        self.assertEqual(decode("28" + "00" + "00" + tail)["report_interval_s"], 43200)
        self.assertEqual(decode("28" + "02" + "00" + tail)["report_interval_s"], 300)
        unknown = decode("28" + "07" + "00" + tail)
        self.assertEqual(unknown["work_mode"], "7")
        self.assertNotIn("report_interval_s", unknown)
        zero = decode("28" + "01" + "00" + "02d0" + "0000" + "0005" + "00" + "00" + "1e" + "0a" + "00" + "00" * 16)
        self.assertNotIn("report_interval_s", zero)

    def test_several_frames_in_one_uplink(self):
        readings = decode("2a" + "5002010101" + "0c" + "2e" + HEAD + LON + LAT + "49" + "29" + MOTION)
        self.assertEqual((readings["work_mode"], readings["latitude"], readings["battery_pct"]), ("event", 37.7749, 73))
        self.assertEqual(readings["motionless_timeout_s"], 21600)

    def test_frames_before_a_bad_one_are_kept(self):
        self.assertEqual(decode("2a" + "5002010101" + "2e" + HEAD + LON)["battery_pct"], 80)
        self.assertEqual(decode("2a" + "5002010101" + "7f01")["work_mode"], "event")

    def test_values_are_plain(self):
        frames = ("27" + "5a" + "0105" + "0102" + MODE + "1e" + MOTION + "0a" + "00" + "00" * 16
                  + "2b" + "01ff" + "00" + f"{TIME:08x}" + ACCEL + LON + LAT + "32" + "2f" + HEAD + "55" + "01" + AP1)
        for key, value in decode(frames).items():
            self.assertIn(type(value), (int, float, str, bool), key)

    def test_bad_input_decodes_to_nothing(self):
        self.assertEqual(decode(""), {})
        self.assertEqual(decode("0c"), {})                          # time request only
        self.assertEqual(decode("2e" + HEAD + LON), {})             # cut short
        self.assertEqual(decode("2f" + HEAD + "55"), {})            # cut before the scan count
        self.assertEqual(decode("2f" + HEAD + "55" + "03" + AP1), {})   # fewer entries than counted
        self.assertEqual(decode("2c" + HEAD + ACCEL + "55" + "ff" + AP1), {})
        self.assertEqual(decode("0d" + "0000"), {})
        self.assertEqual(decode("7f0102"), {})                      # unknown frame
        self.assertEqual(decode("09" + "000000" + "00" + f"{TIME:08x}" + LON + LAT + "49"), {})   # a T1000 frame
        for port in (192, 199):
            self.assertEqual(decode("2e" + HEAD + LON + LAT + "49", port=port), {})

    def test_never_raises(self):
        frames = ["27" + "ff" * 45, "28" + "ff" * 29, "29" + "ff" * 11, "2a" + "ff" * 5, "2b" + "ff" * 22,
                  "2e" + "ff" * 16, "31" + "ff" * 14, "32" + "ff" * 8, "0d" + "ff" * 4,
                  "2c" + "80" * 14 + "01" + "ff" * 7, "30" + "00" * 8 + "02" + "00" * 14]
        for frame in frames:
            raw = bytes.fromhex(frame)
            for cut in range(len(raw) + 1):
                self.assertIsInstance(decode_t2000(5, raw[:cut]), dict)
            self.assertIsInstance(decode_t2000(5, bytearray(raw)), dict)
        for first in range(256):
            self.assertIsInstance(decode_t2000(1, bytes([first]) * 40), dict)


if __name__ == "__main__":
    unittest.main()
