"""SenseCAP T1000-E and Wio Tracker 1110 uplinks, laid out as in Seeed's published decoders."""
import unittest

import loader  # noqa: F401 - bootstrap RadioHA without Home Assistant
from radioha.lorawan_sensecap_trackers import decode_t1000e, decode_wm1110

TIME = 1_700_000_000
LON = (-122_419_400).to_bytes(4, "big", signed=True).hex()   # -122.4194
LAT = (37_774_900).to_bytes(4, "big", signed=True).hex()     # 37.7749
SOUTH = (-33_500_000).to_bytes(4, "big", signed=True).hex()  # -33.5
EAST = (151_250_000).to_bytes(4, "big", signed=True).hex()   # 151.25
AP1, AP2, NONE = "aabbccddeeff" + "c4", "112233445566" + "b0", "ffffffffffff" + "00"

# T1000-E: event flags, battery, temperature, light, then (in some frames) three acceleration axes.
E_HEAD = "00" + "49" + "00fa" + "0032"                        # no event, 73 %, 25.0 °C, 50 %
E_AXES = "0010" + "fff0" + "03e8"                             # 16, -16, 1000
# WM1110: event flags (3 bytes), motion ID, time.
W_HEAD = "000000" + "00" + f"{TIME:08x}"


def t1000e(text: str, port: int = 5) -> dict:
    return decode_t1000e(port, bytes.fromhex(text))


def wm1110(text: str, port: int = 5) -> dict:
    return decode_wm1110(port, bytes.fromhex(text))


def flat(test: unittest.TestCase, readings: dict) -> None:
    for key, value in readings.items():
        test.assertIsInstance(key, str)
        test.assertIsInstance(value, (int, float, str, bool))


class T1000ETests(unittest.TestCase):
    def test_gnss_position_with_acceleration(self):
        readings = t1000e("1f" + E_HEAD + E_AXES + LON + LAT)
        self.assertEqual(readings, {
            "event": "none", "sos": False, "battery_pct": 73, "temperature": 25.0, "light_pct": 50,
            "accel_x": 16, "accel_y": -16, "accel_z": 1000, "latitude": 37.7749, "longitude": -122.4194,
            "position_source": "GNSS", "positioning": "ok"})
        flat(self, readings)

    def test_gnss_position_without_acceleration(self):
        readings = t1000e("22" + "00" + "64" + "ff9c" + "0000" + EAST + SOUTH)
        self.assertEqual(readings, {
            "event": "none", "sos": False, "battery_pct": 100, "temperature": -10.0, "light_pct": 0,
            "latitude": -33.5, "longitude": 151.25, "position_source": "GNSS", "positioning": "ok"})

    def test_the_frames_carry_no_time(self):
        self.assertNotIn("position_time", t1000e("1f" + E_HEAD + E_AXES + LON + LAT))

    def test_empty_or_impossible_position_is_not_a_position(self):
        for position in ("00000000" + "00000000", LON + "7fffffff", "7fffffff" + LAT):
            readings = t1000e("22" + E_HEAD + position)
            for key in ("latitude", "longitude", "position_source", "positioning"):
                self.assertNotIn(key, readings)
            self.assertEqual(readings["battery_pct"], 73)

    def test_events_and_sos(self):
        readings = t1000e("26" + "c1" + "49" + "00fa" + "0032")
        self.assertEqual(readings["event"], "started moving, SOS, button pressed")
        self.assertTrue(readings["sos"])
        self.assertEqual(t1000e("26" + "08" + "49" + "00fa" + "0032")["event"], "shock")

    def test_values_the_tracker_lacks_are_left_out(self):
        readings = t1000e("25" + "00" + "49" + "8000" + "8000" + "8000" + "0001" + "8000")
        self.assertEqual(readings, {"event": "none", "sos": False, "battery_pct": 73, "accel_y": 1})
        self.assertNotIn("battery_pct", t1000e("26" + "00" + "ff" + "00fa" + "0032"))

    def test_sensor_only_reports(self):
        self.assertEqual(t1000e("25" + E_HEAD + E_AXES), {
            "event": "none", "sos": False, "battery_pct": 73, "temperature": 25.0, "light_pct": 50,
            "accel_x": 16, "accel_y": -16, "accel_z": 1000})
        self.assertEqual(t1000e("26" + E_HEAD), {
            "event": "none", "sos": False, "battery_pct": 73, "temperature": 25.0, "light_pct": 50})

    def test_wifi_scan_counts_access_points(self):
        readings = t1000e("20" + E_HEAD + E_AXES + "03" + AP1 + NONE + AP2)
        self.assertEqual((readings["wifi_seen"], readings["position_source"]), (2, "Wi-Fi scan"))
        self.assertEqual((readings["accel_z"], readings["battery_pct"]), (1000, 73))
        self.assertNotIn("latitude", readings)
        readings = t1000e("23" + E_HEAD + "01" + AP1)
        self.assertEqual((readings["wifi_seen"], readings["position_source"]), (1, "Wi-Fi scan"))
        self.assertNotIn("accel_x", readings)

    def test_bluetooth_scan_counts_beacons(self):
        readings = t1000e("21" + E_HEAD + E_AXES + "02" + AP1 + AP2)
        self.assertEqual((readings["bluetooth_seen"], readings["position_source"]), (2, "Bluetooth scan"))
        readings = t1000e("24" + E_HEAD + "03" + AP1 + AP2 + AP1)
        self.assertEqual((readings["bluetooth_seen"], readings["temperature"]), (3, 25.0))

    def test_scan_that_found_nothing(self):
        readings = t1000e("20" + E_HEAD + E_AXES + "00")
        self.assertEqual((readings["wifi_seen"], readings["battery_pct"]), (0, 73))
        self.assertEqual(t1000e("24" + E_HEAD + "00")["bluetooth_seen"], 0)

    def test_settings(self):
        readings = t1000e("1e" + "5a" + "0105" + "0102" + "03" + "003c" + "01" + "01" + "03" + "05")
        self.assertEqual(readings, {
            "battery_pct": 90, "firmware": "1.5", "hardware": "1.2", "positioning_strategy": 3,
            "report_interval_s": 3600, "accelerometer_enabled": True, "sos_mode": 1,
            "wifi_scan_limit": 3, "bluetooth_scan_limit": 5})
        flat(self, readings)
        readings = t1000e("1e" + "5a" + "0105" + "0102" + "00" + "0000" + "00" + "00" + "03" + "05")
        self.assertNotIn("report_interval_s", readings)
        self.assertIs(readings["accelerometer_enabled"], False)

    def test_several_frames_in_one_uplink(self):
        settings = "1e" + "5a" + "0105" + "0102" + "03" + "003c" + "01" + "01" + "03" + "05"
        readings = t1000e(settings + "23" + E_HEAD + "02" + AP1 + AP2 + "22" + E_HEAD + LON + LAT)
        self.assertEqual((readings["firmware"], readings["wifi_seen"], readings["latitude"], readings["battery_pct"]),
                         ("1.5", 2, 37.7749, 73))
        self.assertEqual(readings["position_source"], "GNSS")

    def test_frames_before_a_bad_one_are_kept(self):
        self.assertEqual(t1000e("26" + E_HEAD + "22" + E_HEAD + LON), t1000e("26" + E_HEAD))
        self.assertEqual(t1000e("26" + E_HEAD + "7f01"), t1000e("26" + E_HEAD))

    def test_bad_input_decodes_to_nothing(self):
        self.assertEqual(t1000e(""), {})
        self.assertEqual(t1000e("1f" + E_HEAD + E_AXES + LON), {})         # cut short
        self.assertEqual(t1000e("1e5a0105"), {})
        self.assertEqual(t1000e("20" + E_HEAD + E_AXES), {})               # no scan count
        self.assertEqual(t1000e("20" + E_HEAD + E_AXES + "02" + AP1), {})  # one entry short
        self.assertEqual(t1000e("23" + E_HEAD + "ff" + AP1), {})
        self.assertEqual(t1000e("7f0102"), {})                             # unknown frame
        self.assertEqual(t1000e("09" + "00" * 17), {})                     # a T1000-A/B frame
        for port in (192, 199):
            self.assertEqual(t1000e("26" + E_HEAD, port=port), {})

    def test_never_raises(self):
        frame = bytes.fromhex("1f" + E_HEAD + E_AXES + LON + LAT)
        for kind in range(256):
            for size in range(0, 40, 3):
                flat(self, decode_t1000e(5, bytes([kind]) + bytes([kind]) * size))
                flat(self, decode_t1000e(5, bytes([kind]) + b"\xff" * size))
        for cut in range(len(frame)):
            self.assertEqual(decode_t1000e(5, frame[:cut]), {})


class WM1110Tests(unittest.TestCase):
    def test_wifi_scan_counts_access_points(self):
        readings = wm1110("14" + W_HEAD + AP1 + AP2 + NONE + NONE)
        self.assertEqual(readings, {"event": "none", "sos": False, "wifi_seen": 2, "position_source": "Wi-Fi scan"})
        flat(self, readings)

    def test_bluetooth_scan_counts_beacons(self):
        readings = wm1110("15" + W_HEAD + AP1 + NONE + NONE)
        self.assertEqual(readings, {"event": "none", "sos": False, "bluetooth_seen": 1,
                                    "position_source": "Bluetooth scan"})

    def test_events_and_sos(self):
        readings = wm1110("14" + "0000c1" + "00" + f"{TIME:08x}" + NONE * 4)
        self.assertEqual(readings["event"], "started moving, SOS, button pressed")
        self.assertTrue(readings["sos"])
        self.assertEqual(readings["wifi_seen"], 0)

    def test_failed_positioning(self):
        self.assertEqual(wm1110("16" + "01" + "000004" + f"{TIME:08x}"),
                         {"positioning": "GNSS scan timed out", "event": "motionless", "sos": False})
        self.assertEqual(wm1110("16" + "0d" + "000000" + f"{TIME:08x}")["positioning"], "time synchronisation failed")
        self.assertEqual(wm1110("16" + "63" + "000000" + f"{TIME:08x}")["positioning"], "failed (99)")
        self.assertEqual(wm1110("16" + "00" + "000000" + f"{TIME:08x}")["positioning"], "ok")

    def test_raw_satellite_scan(self):
        self.assertEqual(wm1110("13" + W_HEAD + "21" + "0007"),
                         {"event": "none", "sos": False, "position_source": "raw satellite scan"})
        self.assertEqual(wm1110("12" + "21" + "0007" + "03" + "aabbcc"), {"position_source": "raw satellite scan"})
        self.assertEqual(wm1110("12" + "21" + "0007" + "00"), {"position_source": "raw satellite scan"})

    def test_sensors(self):
        readings = wm1110("18" + "000010" + f"{TIME:08x}" + "00fa" + "37" + "018bcd" + "007b" + "012c" + "0064"
                          + "002d" + "0064" + "ff9c" + "03e8")
        self.assertEqual(readings, {
            "event": "temperature", "sos": False, "temperature": 25.0, "humidity": 55, "pressure_pa": 101325,
            "distance_cm": 123, "uv_index": 3.0, "voc_index": 100, "noise_db": 45,
            "accel_x": 1.0, "accel_y": -1.0, "accel_z": 10.0})
        flat(self, readings)

    def test_negative_temperature(self):
        readings = wm1110("18" + "000000" + f"{TIME:08x}" + "ff9c" + "37" + "800000" + "8000" * 7)
        self.assertEqual(readings, {"event": "none", "sos": False, "temperature": -10.0, "humidity": 55})

    def test_sensors_that_are_not_fitted_are_left_out(self):
        readings = wm1110("18" + "000000" + f"{TIME:08x}" + "8000" + "80" + "800000" + "8000" * 7)
        self.assertEqual(readings, {"event": "none", "sos": False})
        readings = wm1110("18" + "000000" + f"{TIME:08x}" + "8000" + "80" + "800000" + "8000" * 4 + "8000"
                          + "8001" + "8000")
        self.assertEqual(readings, {"event": "none", "sos": False, "accel_y": -327.67})

    def test_custom_values(self):
        readings = wm1110("17" + "15" + "000005" + f"{TIME:08x}" + "0000002a" + "80000000" + "ffffffff")
        self.assertEqual(readings, {"custom_event_status": 5, "custom_measurement_1": 42,
                                    "custom_measurement_3": 4294967295})
        flat(self, readings)
        self.assertEqual(wm1110("17" + "0d" + "800000" + f"{TIME:08x}" + "00000007"), {"custom_measurement_1": 7})

    def test_custom_frame_of_an_impossible_size_is_stepped_over(self):
        after = "16" + "01" + "000000" + f"{TIME:08x}"
        self.assertEqual(wm1110("17" + "04" + "0000" + after), wm1110(after))            # too short to hold a value
        self.assertEqual(wm1110("17" + "0e" + "00" * 12 + after), wm1110(after))         # not a whole number of values
        self.assertEqual(wm1110("17" + "35" + "00" * 51 + after), wm1110(after))         # more than ten values
        self.assertEqual(wm1110("17" + "00" + after), {})
        self.assertEqual(wm1110("17" + "01" + after), {})

    def test_several_frames_in_one_uplink(self):
        readings = wm1110("13" + "000001" + "00" + f"{TIME:08x}" + "21" + "0007"
                          + "12" + "21" + "0007" + "02" + "aabb"
                          + "18" + "000000" + f"{TIME:08x}" + "00fa" + "37" + "800000" + "8000" * 7
                          + "15" + W_HEAD + AP1 + AP2 + NONE)
        self.assertEqual(readings, {"event": "none", "sos": False, "position_source": "Bluetooth scan",
                                    "temperature": 25.0, "humidity": 55, "bluetooth_seen": 2})

    def test_frames_before_a_bad_one_are_kept(self):
        good = "16" + "01" + "000000" + f"{TIME:08x}"
        self.assertEqual(wm1110(good + "14" + W_HEAD + AP1), wm1110(good))
        self.assertEqual(wm1110(good + "7f01"), wm1110(good))
        self.assertEqual(wm1110(good + "12" + "21" + "0007" + "05" + "aabb"), wm1110(good))

    def test_bad_input_decodes_to_nothing(self):
        self.assertEqual(wm1110(""), {})
        self.assertEqual(wm1110("14" + W_HEAD + AP1 + AP2), {})                # cut short
        self.assertEqual(wm1110("16" + "01" + "0000"), {})
        self.assertEqual(wm1110("12" + "21" + "00"), {})
        self.assertEqual(wm1110("12" + "21" + "0007" + "03" + "aabb"), {})
        self.assertEqual(wm1110("17"), {})
        self.assertEqual(wm1110("17" + "15" + "000005"), {})
        self.assertEqual(wm1110("7f0102"), {})                                 # unknown frame
        self.assertEqual(wm1110("1f" + "00" * 20), {})                         # a T1000-E frame
        for port in (0, 1, 2, 192, 199):
            self.assertEqual(wm1110("16" + "01" + "000000" + f"{TIME:08x}", port=port), {})

    def test_never_raises(self):
        frame = bytes.fromhex("18" + "000010" + f"{TIME:08x}" + "00fa" + "37" + "018bcd" + "8000" * 7)
        for kind in range(256):
            for size in range(0, 60, 3):
                flat(self, decode_wm1110(5, bytes([kind]) + bytes([kind]) * size))
                flat(self, decode_wm1110(5, bytes([kind]) + b"\xff" * size))
                flat(self, decode_wm1110(5, bytes([kind]) + b"\x00" * size))
        for cut in range(len(frame)):
            self.assertEqual(decode_wm1110(5, frame[:cut]), {})


if __name__ == "__main__":
    unittest.main()
