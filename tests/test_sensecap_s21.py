"""SenseCAP S2100, S2107 and S2120 uplinks, laid out as in Seeed's published decoders."""
import unittest

import loader  # noqa: F401 - bootstrap RadioHA without Home Assistant
from radioha.lorawan_sensecap_s21 import decode_s2100, decode_s2107, decode_s2120


def s16(value: int) -> str:
    return value.to_bytes(2, "big", signed=True).hex()


def s32(value: int) -> str:
    return value.to_bytes(4, "big", signed=True).hex()


INFO = "5a" + "0102" + "0304" + "003c"                      # battery 90, hardware 1.2, firmware 3.4, 60 minutes
AIR = s16(215) + "37" + s32(54321) + "2d" + s16(34)         # 21.5 C, 55 %, 54321 lux, UV 4.5, 3.4 m/s
WIND = s16(270) + s32(1500) + s16(10132)                    # 270 deg, 1.5 mm/h, 101.32 kPa


class S2120Tests(unittest.TestCase):
    def decode(self, text: str, port: int = 3) -> dict:
        return decode_s2120(port, bytes.fromhex(text))

    def test_air_frame(self):
        expected = {"temperature": 21.5, "humidity": 55, "lux": 54321, "uv_index": 4.5, "wind_speed_ms": 3.4}
        self.assertEqual(self.decode("01" + AIR), expected)
        self.assertEqual(self.decode("4a" + AIR), expected)

    def test_wind_and_rain_frame(self):
        expected = {"wind_direction_deg": 270, "rain_mm_h": 1.5, "air_pressure_kpa": 101.32}
        self.assertEqual(self.decode("02" + WIND), expected)
        self.assertEqual(self.decode("4b" + WIND), expected)

    def test_gust_and_accumulation_frame(self):
        self.assertEqual(self.decode("4c" + s16(127) + s32(23456)), {"wind_gust_ms": 12.7, "rain_accumulation_mm": 23.456})

    def test_full_measurement_uplink(self):
        readings = self.decode("4a" + AIR + "4b" + WIND + "4c" + s16(127) + s32(23456))
        self.assertEqual(len(readings), 10)
        self.assertEqual((readings["temperature"], readings["air_pressure_kpa"], readings["wind_gust_ms"]), (21.5, 101.32, 12.7))

    def test_negative_temperature(self):
        self.assertEqual(self.decode("01" + s16(-123) + "37" + s32(0) + "00" + s16(0))["temperature"], -12.3)

    def test_high_uv_index_stays_positive(self):
        self.assertEqual(self.decode("01" + s16(300) + "14" + s32(120000) + "87" + s16(0))["uv_index"], 13.5)

    def test_impossible_values_are_left_out(self):
        readings = self.decode("01" + "8000" + "ff" + "ffffffff" + "00" + "ffff" + "02" + "ffff" + "ffffffff" + "0000")
        self.assertEqual(readings, {"uv_index": 0.0})

    def test_battery_and_settings(self):
        self.assertEqual(self.decode("03" + "4b"), {"battery_pct": 75})
        self.assertEqual(self.decode("04" + INFO + "0000"),
                         {"battery_pct": 90, "hardware": "1.2", "firmware": "3.4", "report_interval_s": 3600})
        self.assertEqual(self.decode("05" + "000f" + "0000"), {"report_interval_s": 900})
        self.assertNotIn("battery_pct", self.decode("03" + "ff"))

    def test_error_and_sensor_frames(self):
        self.assertEqual(self.decode("06" + "01"), {"sensor_error": "sensor not found"})
        self.assertEqual(self.decode("06" + "77"), {"sensor_error": "error 119"})
        self.assertEqual(self.decode("10" + "19" + "2cf7f1c0443000ab"), {"sensor_eui": "2CF7F1C0443000AB"})

    def test_port_is_not_checked(self):
        self.assertEqual(self.decode("03" + "4b", port=2), self.decode("03" + "4b", port=77))

    def test_frames_of_other_products_are_passed_over(self):
        self.assertEqual(self.decode("40" + "00" * 10 + "03" + "4b"), {"battery_pct": 75})

    def test_bad_input_decodes_to_nothing(self):
        self.assertEqual(self.decode(""), {})
        self.assertEqual(self.decode("4a" + AIR[:-2]), {})          # cut short
        self.assertEqual(self.decode("4a"), {})
        self.assertEqual(self.decode("99" + AIR), {})               # unknown frame
        self.assertEqual(self.decode("47" + "00" * 6), {})          # another model's frame

    def test_frames_before_a_bad_one_are_kept(self):
        self.assertEqual(self.decode("03" + "4b" + "4b" + WIND[:6]), {"battery_pct": 75})
        self.assertEqual(self.decode("03" + "4b" + "ee" + "0102"), {"battery_pct": 75})


class S2107Tests(unittest.TestCase):
    def decode(self, text: str, port: int = 3) -> dict:
        return decode_s2107(port, bytes.fromhex(text))

    def test_three_probes(self):
        self.assertEqual(self.decode("47" + s16(2345) + s16(-1875) + s16(10050)),
                         {"temperature": 23.45, "temperature_2": -18.75, "temperature_3": 100.5})

    def test_missing_probes_are_left_out(self):
        self.assertEqual(self.decode("47" + "8000" + s16(-50) + "8000"), {"temperature_2": -0.5})
        self.assertEqual(self.decode("47" + "8000" * 3), {})

    def test_zero_degrees_is_a_reading(self):
        self.assertEqual(self.decode("47" + s16(0) + "8000" + "8000"), {"temperature": 0.0})

    def test_channel_states(self):
        self.assertEqual(self.decode("48" + "01" + "00" + "02" + "ff" * 7),
                         {"channel_1_status": "normal", "channel_2_status": "idle", "channel_3_status": "abnormal"})

    def test_device_information(self):
        expected = {"battery_pct": 90, "hardware": "1.2", "firmware": "3.4", "report_interval_s": 3600}
        self.assertEqual(self.decode("49" + INFO), expected)
        self.assertEqual(self.decode("04" + INFO + "0000"), expected)

    def test_stored_readings_are_not_reported_as_current(self):
        stored = "46" + f"{1_700_000_000:08x}" + s16(2000) + s16(2100) + s16(2200)
        self.assertEqual(self.decode(stored), {})
        self.assertEqual(self.decode(stored + "47" + s16(2345) + "8000" + "8000"), {"temperature": 23.45})

    def test_several_frames_and_the_filler_frame(self):
        readings = self.decode("49" + INFO + "7f" + "00" + "48" + "01" * 3 + "ff" * 7 + "47" + s16(-4000) + "8000" + s16(1))
        self.assertEqual(readings, {"battery_pct": 90, "hardware": "1.2", "firmware": "3.4", "report_interval_s": 3600,
                                    "channel_1_status": "normal", "channel_2_status": "normal",
                                    "channel_3_status": "normal", "temperature": -40.0, "temperature_3": 0.01})

    def test_bad_input_decodes_to_nothing(self):
        self.assertEqual(self.decode(""), {})
        self.assertEqual(self.decode("47" + s16(2345) + s16(2345)), {})     # cut short
        self.assertEqual(self.decode("7f"), {})
        self.assertEqual(self.decode("4c" + "00" * 6), {})                  # the weather station's frame
        self.assertEqual(self.decode("ff" * 12), {})
        self.assertEqual(self.decode("01" + AIR), {})                       # weather frame from the shared table


class S2100Tests(unittest.TestCase):
    def decode(self, text: str, port: int = 3) -> dict:
        return decode_s2100(port, bytes.fromhex(text))

    def test_first_measurement_frames(self):
        for frame in ("30", "31", "33"):
            self.assertEqual(self.decode(frame + "12" + "00" + s32(23456) + s32(-1500)),
                             {"measurement_1": 23.456, "measurement_2": -1.5})

    def test_following_measurement_frame(self):
        self.assertEqual(self.decode("32" + "34" + s32(4000) + s32(20000)), {"measurement_3": 4.0, "measurement_4": 20.0})

    def test_unused_half_is_left_out(self):
        self.assertEqual(self.decode("30" + "10" + "00" + s32(1000) + s32(999)), {"measurement_1": 1.0})
        self.assertEqual(self.decode("32" + "0a" + s32(999) + s32(-1)), {"measurement_10": -0.001})
        self.assertEqual(self.decode("32" + "00" + s32(1) + s32(2)), {})

    def test_numbered_measurement_frames(self):
        for frame in ("35", "36", "37", "38"):
            self.assertEqual(self.decode(frame + "10" + s32(1250) + s32(-250)),
                             {"measurement_3920": 1.25, "measurement_3921": -0.25})
        self.assertEqual(self.decode("35" + "30" + s32(1000) + s32(2000)), {"measurement_3924": 1.0, "measurement_3925": 2.0})
        self.assertEqual(self.decode("35" + "00" + s32(1000) + s32(2000)), {})

    def test_input_settings(self):
        self.assertEqual(self.decode("34" + "01" + "00" + "02" + "03"),
                         {"datalogger_protocol": 1, "datalogger_gpio_input": 0, "datalogger_analog_type": 2,
                          "datalogger_analog_interface": 3})

    def test_device_information(self):
        expected = {"battery_pct": 90, "hardware": "1.2", "firmware": "3.4", "report_interval_s": 3600}
        self.assertEqual(self.decode("39" + INFO + "0005"), expected)
        self.assertEqual(self.decode("04" + INFO + "0000"), expected)
        self.assertEqual(self.decode("03" + "64"), {"battery_pct": 100})
        self.assertEqual(self.decode("05" + "0000" + "0000"), {})

    def test_several_frames_in_one_uplink(self):
        readings = self.decode("30" + "12" + "00" + s32(1000) + s32(2000) + "32" + "34" + s32(3000) + s32(4000)
                               + "06" + "03" + "03" + "32")
        self.assertEqual(readings, {"measurement_1": 1.0, "measurement_2": 2.0, "measurement_3": 3.0,
                                    "measurement_4": 4.0, "sensor_error": "sensor did not respond", "battery_pct": 50})

    def test_bad_input_decodes_to_nothing(self):
        self.assertEqual(self.decode(""), {})
        self.assertEqual(self.decode("30" + "12" + "00" + s32(23456)), {})      # cut short
        self.assertEqual(self.decode("4a" + AIR), {})                           # unknown here
        self.assertEqual(self.decode("00"), {})
        self.assertEqual(self.decode("01" + AIR), {})                           # weather frame from the shared table

    def test_no_input_raises(self):
        for decoder in (decode_s2100, decode_s2107, decode_s2120):
            for first in range(256):
                for size in range(13):
                    for fill in (0x00, 0x80, 0xFF):
                        readings = decoder(2, bytes([first]) + bytes([fill]) * size)
                        self.assertTrue(all(isinstance(value, (int, float, str, bool)) for value in readings.values()))


if __name__ == "__main__":
    unittest.main()
