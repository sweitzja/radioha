"""SenseCAP T1000 tracker uplinks, laid out as in Seeed's published decoder."""
import unittest

import loader  # noqa: F401 - bootstrap RadioHA without Home Assistant
from radioha.lorawan_profiles import PROFILES
from radioha.lorawan_sensecap import decode_t1000

TIME = 1_700_000_000
HEAD = "000000" + "00" + f"{TIME:08x}"                     # no event, motion 0, time of the fix
LON = (-122_419_400).to_bytes(4, "big", signed=True).hex()   # -122.4194
LAT = (37_774_900).to_bytes(4, "big", signed=True).hex()     # 37.7749


def decode(text: str, port: int = 5) -> dict:
    return decode_t1000(port, bytes.fromhex(text))


class T1000Tests(unittest.TestCase):
    def test_profiles_use_the_decoder(self):
        for key in ("sensecap-t1000-a", "sensecap-t1000-b"):
            self.assertIs(PROFILES[key].decode, decode_t1000)
            self.assertTrue(PROFILES[key].reports_partial)

    def test_gnss_position_and_battery(self):
        self.assertEqual(decode("09" + HEAD + LON + LAT + "49"), {
            "event": "none", "sos": False, "latitude": 37.7749, "longitude": -122.4194, "position_time": TIME,
            "position_source": "GNSS", "positioning": "ok", "battery_pct": 73})

    def test_position_with_sensors(self):
        readings = decode("06" + HEAD + LON + LAT + "ff9c" + "0032" + "64")
        self.assertEqual((readings["temperature"], readings["light_pct"], readings["battery_pct"]), (-10.0, 50, 100))
        self.assertEqual(readings["latitude"], 37.7749)

    def test_sensors_the_model_lacks_are_left_out(self):
        readings = decode("06" + HEAD + LON + LAT + "8000" + "8000" + "50")
        self.assertNotIn("temperature", readings)
        self.assertNotIn("light_pct", readings)

    def test_events_and_sos(self):
        readings = decode("09" + "0000c1" + "00" + f"{TIME:08x}" + LON + LAT + "49")
        self.assertEqual(readings["event"], "started moving, SOS, button pressed")
        self.assertTrue(readings["sos"])

    def test_empty_position_is_not_a_position(self):
        readings = decode("09" + HEAD + "00000000" + "00000000" + "49")
        self.assertNotIn("latitude", readings)
        self.assertEqual(readings["battery_pct"], 73)

    def test_failed_positioning_keeps_no_coordinates(self):
        readings = decode("11" + "01" + "000000" + f"{TIME:08x}" + "8000" + "8000" + "3c")
        self.assertEqual(readings, {"positioning": "GNSS scan timed out", "event": "none", "sos": False, "battery_pct": 60})

    def test_wifi_scan_counts_access_points(self):
        scan = "aabbccddeeff" + "c4" + "112233445566" + "b0" + "ffffffffffff" + "00" + "ffffffffffff" + "00"
        readings = decode("0a" + HEAD + scan + "55")
        self.assertEqual((readings["wifi_seen"], readings["position_source"], readings["battery_pct"]), (2, "Wi-Fi scan", 85))
        self.assertNotIn("latitude", readings)

    def test_accelerometer_report(self):
        readings = decode("1a" + HEAD + LON + LAT + "00fa" + "000a" + "0010" + "fff0" + "03e8" + "32")
        self.assertEqual((readings["accel_x"], readings["accel_y"], readings["accel_z"]), (16, -16, 1000))
        self.assertEqual((readings["temperature"], readings["battery_pct"]), (25.0, 50))

    def test_heartbeat_and_settings(self):
        heartbeat = decode("05" + "50" + "01" + "00" + "00")
        self.assertEqual(heartbeat.pop("_settings"), {"work_mode": "periodic", "sos_mode": 0, "positioning": 0})
        self.assertEqual(heartbeat, {"battery_pct": 80, "work_mode": "periodic", "sos_mode": 0})
        settings = decode("02" + "5a" + "0105" + "0102" + "01" + "00" + "02d0" + "003c" + "0005" + "00" + "01")
        self.assertEqual(settings.pop("_settings"), {"work_mode": "periodic", "sos_mode": 1, "positioning": 0,
                                                     "heartbeat_minutes": 720, "periodic_minutes": 60, "event_minutes": 5})
        self.assertEqual(settings, {"battery_pct": 90, "firmware": "1.5", "hardware": "1.2", "work_mode": "periodic",
                                    "report_interval_s": 3600, "sos_mode": 1})
        self.assertEqual(decode("04" + "00" + "00" + "02d0" + "003c" + "0005" + "00")["report_interval_s"], 43200)

    def test_several_frames_in_one_uplink(self):
        readings = decode("05" + "50010000" + "09" + HEAD + LON + LAT + "49")
        self.assertEqual((readings["work_mode"], readings["latitude"], readings["battery_pct"]), ("periodic", 37.7749, 73))

    def test_raw_satellite_scan_is_skipped(self):
        readings = decode("0e" + "12" + "0001" + "03" + "aabbcc" + "05" + "50010000")
        self.assertEqual(readings["position_source"], "raw satellite scan")
        self.assertEqual(readings["battery_pct"], 80)

    def test_bad_input_decodes_to_nothing(self):
        self.assertEqual(decode(""), {})
        self.assertEqual(decode("09" + HEAD + LON), {})           # cut short
        self.assertEqual(decode("7f0102"), {})                   # unknown frame
        self.assertEqual(decode("0e12"), {})
        self.assertEqual(decode("09" + HEAD + LON + LAT + "49", port=199), {})
        self.assertNotIn("battery_pct", decode("05" + "ff" + "01" + "00" + "00"))


if __name__ == "__main__":
    unittest.main()
