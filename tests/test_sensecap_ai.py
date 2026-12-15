"""SenseCAP A1101, A1102 and first-generation sensor uplinks, laid out as in Seeed's published decoders."""
import unittest

import loader  # noqa: F401 - bootstrap RadioHA without Home Assistant
from radioha.lorawan_sensecap_ai import decode_a1101, decode_a1102, decode_gen1

TRAILER = "abcd"        # the two bytes the vendor decoder skips without checking


def frame(kind: int, value: int, channel: int = 1) -> str:
    """One seven-byte frame of the A1101 and first-generation format, with a whole-number value."""
    return f"{channel:02x}" + kind.to_bytes(2, "little").hex() + value.to_bytes(4, "little", signed=True).hex()


def measure(kind: int, value: float) -> str:
    return frame(kind, round(value * 1000))


def be(value: int, size: int = 4) -> str:
    return value.to_bytes(size, "big", signed=True).hex()


def gen1(text: str, port: int = 2) -> dict:
    return decode_gen1(port, bytes.fromhex(text))


def a1101(text: str, port: int = 2) -> dict:
    return decode_a1101(port, bytes.fromhex(text))


def a1102(text: str, port: int = 2) -> dict:
    return decode_a1102(port, bytes.fromhex(text))


NOTHING = be(-1000)
PERSON_MODEL = "33" + "0a" + "00" + NOTHING + be(1_060_086_000)
METER_MODEL = "33" + "0a" + "00" + NOTHING + be(1_060_113_000)


class Gen1Tests(unittest.TestCase):
    def test_vendor_samples(self):
        self.assertEqual(gen1("01011098530000010210A87A0000AF51"), {"temperature": 21.4, "humidity": 31.4})
        self.assertEqual(gen1("0000000101000100070064003C00012001000000002890"), {
            "hardware": "1.0", "firmware": "1.1", "battery_pct": 100, "report_interval_s": 3600, "sensor_removed": True})

    def test_probe_id_needs_both_halves(self):
        low, high = "0102006a010015", "01030030f1f72c"
        self.assertEqual(gen1(low + high + TRAILER), {"sensor_id": "2CF7F1301500016A"})
        self.assertEqual(gen1(low + TRAILER), {})
        self.assertEqual(gen1(high + TRAILER), {})

    def test_each_named_measurement(self):
        readings = gen1(measure(4099, 1234.5) + measure(4100, 415) + measure(4103, 23.75) + measure(4106, 6.8)
                        + measure(4108, 1.25) + TRAILER)
        self.assertEqual(readings, {"lux": 1234.5, "co2_ppm": 415.0, "soil_moisture_pct": 23.75, "soil_ph": 6.8,
                                    "soil_ec": 1.25})
        self.assertEqual(gen1(measure(4102, 18.2) + TRAILER), {"temperature": 18.2})

    def test_pressure_is_converted_to_kilopascals(self):
        self.assertEqual(gen1(measure(4101, 101325) + TRAILER), {"air_pressure_kpa": 101.325})

    def test_negative_temperature(self):
        self.assertEqual(gen1(measure(4097, -12.345) + TRAILER), {"temperature": -12.345})
        self.assertEqual(gen1("01" + "0110" + "ffffffff" + TRAILER), {"temperature": -0.001})

    def test_unnamed_measurement(self):
        self.assertEqual(gen1(measure(4200, 7.5) + TRAILER), {"measurement_4200": 7.5})
        # Detection slots mean nothing on these sensors.
        self.assertEqual(gen1(measure(4175, 1.9) + TRAILER), {"measurement_4175": 1.9})

    def test_battery_and_interval(self):
        self.assertEqual(gen1("00" + "0700" + "5500" + "0f00" + TRAILER), {"battery_pct": 85, "report_interval_s": 900})

    def test_impossible_battery_and_interval_are_left_out(self):
        self.assertEqual(gen1("00" + "0700" + "ffff" + "0000" + TRAILER), {})
        self.assertEqual(gen1("00" + "0700" + "6500" + "0100" + TRAILER), {"report_interval_s": 60})

    def test_version_bytes(self):
        self.assertEqual(gen1("00" + "0000" + "05020301" + TRAILER), {"hardware": "1.3", "firmware": "2.5"})

    def test_frames_the_vendor_ignores(self):
        # The probe's version, IDs 4, 5 and 6, 4096 itself and an unknown ID report nothing.
        ignored = "".join(frame(kind, 0x01020304) for kind in (1, 4, 5, 6, 4096, 0x50))
        self.assertEqual(gen1(ignored + TRAILER), {})
        self.assertEqual(gen1(ignored + measure(4098, 40) + TRAILER), {"humidity": 40.0})

    def test_bad_input_decodes_to_nothing(self):
        good = measure(4097, 20) + TRAILER
        self.assertEqual(gen1(""), {})
        self.assertEqual(gen1("01"), {})
        self.assertEqual(gen1(TRAILER), {})                     # a trailer and no frames
        self.assertEqual(gen1(good[:-2]), {})                   # cut short
        self.assertEqual(gen1(good + "00"), {})                 # one byte too many
        self.assertEqual(gen1(measure(4097, 20)), {})           # no trailer
        for port in (0, 192, 199, 224):
            self.assertEqual(gen1(good, port=port), {})
        self.assertEqual(decode_gen1(2, None), {})
        self.assertEqual(gen1("ff" * 9), {"measurement_65535": -0.001})


class A1101Tests(unittest.TestCase):
    def test_one_detection(self):
        self.assertEqual(a1101(measure(4175, 1.87) + TRAILER), {
            "detection_1_value": 1.87, "detection_1_class": 1, "detection_1_confidence_pct": 87.0,
            "detections": 1, "top_class": 1, "top_confidence_pct": 87.0})

    def test_several_detections_pick_the_most_confident(self):
        readings = a1101(measure(4175, 0.5) + measure(4176, 3.92) + measure(4184, 2.615) + TRAILER)
        self.assertEqual((readings["detections"], readings["top_class"], readings["top_confidence_pct"]), (3, 3, 92.0))
        self.assertEqual((readings["detection_2_class"], readings["detection_2_confidence_pct"]), (3, 92.0))
        self.assertEqual((readings["detection_10_class"], readings["detection_10_confidence_pct"]), (2, 61.5))
        self.assertEqual(readings["detection_1_value"], 0.5)

    def test_negative_slot_is_not_a_detection(self):
        self.assertEqual(a1101(measure(4175, -1) + TRAILER), {"detection_1_value": -1.0, "detections": 0})

    def test_model_info(self):
        self.assertEqual(a1101("00" + "0900" + "00020301" + TRAILER),
                         {"detection_type": 1, "model_id": 3, "model_version": 2})

    def test_status_frames_and_other_measurements(self):
        readings = a1101("00" + "0000" + "01010001" + "00" + "0700" + "6400" + "3c00" + measure(4097, 25.5) + TRAILER)
        self.assertEqual(readings, {"hardware": "1.0", "firmware": "1.1", "battery_pct": 100, "report_interval_s": 3600,
                                    "temperature": 25.5})

    def test_no_detection_frames_means_no_count(self):
        self.assertNotIn("detections", a1101(measure(4185, 1.5) + TRAILER))
        self.assertEqual(a1101(measure(4174, 1.5) + TRAILER), {"measurement_4174": 1.5})

    def test_bad_input_decodes_to_nothing(self):
        good = measure(4175, 1.87) + TRAILER
        self.assertEqual(a1101(""), {})
        self.assertEqual(a1101(good[:-2]), {})
        self.assertEqual(a1101(frame(0x50, 1) + TRAILER), {})   # unknown frame
        self.assertEqual(a1101(good, port=199), {})


class A1102Tests(unittest.TestCase):
    def test_two_slot_frame(self):
        for kind in ("30", "31"):
            self.assertEqual(a1102(kind + "00" + "00" + be(870) + be(2450)), {
                "detection_1_value": 0.88, "detection_1_class": 0, "detection_1_confidence_pct": 88.0,
                "detection_2_value": 2.46, "detection_2_class": 2, "detection_2_confidence_pct": 46.0,
                "detections": 2, "top_class": 0, "top_confidence_pct": 88.0})

    def test_empty_slots_are_left_out(self):
        self.assertEqual(a1102("30" + "0000" + NOTHING + NOTHING), {"detections": 0})
        readings = a1102("30" + "0000" + NOTHING + be(1500))
        self.assertNotIn("detection_1_value", readings)
        self.assertEqual((readings["detections"], readings["top_class"], readings["top_confidence_pct"]), (1, 1, 51.0))

    def test_numbered_slots(self):
        readings = a1102("32" + "34" + be(4100) + be(5999))
        self.assertEqual((readings["detection_3_class"], readings["detection_3_confidence_pct"]), (4, 11.0))
        self.assertEqual((readings["detection_4_class"], readings["detection_4_value"]), (5, 6.009))
        self.assertEqual((readings["detections"], readings["top_class"]), (2, 5))

    def test_model_frame_names_the_classes(self):
        readings = a1102("33" + "1a" + "00" + be(870) + be(1_060_086_000))
        self.assertEqual(readings, {
            "detection_1_value": 0.88, "detection_1_class": 0, "detection_1_confidence_pct": 88.0,
            "detection_1_label": "person", "model": "Person Detection--Swift YOLO", "model_id": 60086,
            "detections": 1, "top_class": 0, "top_confidence_pct": 88.0})

    def test_model_frame_later_in_the_uplink_still_applies(self):
        readings = a1102("30" + "0000" + be(900) + NOTHING + PERSON_MODEL)
        self.assertEqual(readings["detection_1_label"], "person")
        self.assertEqual((readings["model"], readings["detections"]), ("Person Detection--Swift YOLO", 1))

    def test_unknown_model(self):
        readings = a1102("33" + "1a" + "00" + be(3200) + be(1_000_007_000))
        self.assertEqual((readings["model"], readings["model_id"]), ("unknown model", 7))
        self.assertNotIn("detection_1_label", readings)
        # The model is reported only when the second half of the first byte is 10.
        self.assertNotIn("model", a1102("33" + "12" + "00" + be(3200) + be(1_060_086_000)))

    def test_meter_digits(self):
        readings = a1102("32" + "12" + be(3000) + be(7000) + METER_MODEL)
        self.assertEqual(readings, {
            "detection_1_value": 3.0, "detection_1_class": 3, "detection_1_label": "three",
            "detection_2_value": 7.0, "detection_2_class": 7, "detection_2_label": "seven",
            "model": "Digital Meter Electricity", "model_id": 60113, "detections": 2})

    def test_negative_value(self):
        readings = a1102("30" + "0000" + be(-2500) + NOTHING)
        self.assertEqual(readings, {"detection_1_value": -2.49, "detections": 0})

    def test_status_frame(self):
        self.assertEqual(a1102("39" + "5a" + "0102" + "0305" + "003c" + "000a"), {
            "battery_pct": 90, "hardware": "1.2", "firmware": "3.5", "report_interval_s": 3600,
            "threshold_measure_interval_raw": 10})
        self.assertNotIn("battery_pct", a1102("39" + "ff" + "0102" + "0305" + "003c" + "000a"))
        self.assertNotIn("report_interval_s", a1102("39" + "5a" + "0102" + "0305" + "0000" + "000a"))

    def test_sensor_error(self):
        self.assertEqual(a1102("0603"), {"sensor_error_code": 3, "sensor_error": "CCL_SENSOR_NOT_RESPONSE"})
        self.assertEqual(a1102("0615")["sensor_error"], "CCL_SENSOR_CONFIG_ERROR")
        self.assertEqual(a1102("06ff")["sensor_error"], "CCL_SENSOR_DATA_ERROR_UNKONW")
        self.assertEqual(a1102("0640")["sensor_error"], "CC_OTHER_FAILED")

    def test_attached_sensor(self):
        self.assertEqual(a1102("10" + "1b" + "2cf7f1c0443000aa"),
                         {"sensor_status": 1, "sensor_channel_type": 3, "sensor_id": "2CF7F1C0443000AA"})

    def test_several_frames_and_skipped_ones(self):
        skipped = "01" + "00" * 10 + "02" + "00" * 8 + "03" + "00" + "05" + "00" * 4 + "04" + "00" * 9
        readings = a1102(skipped + "39" + "5a" + "0102" + "0305" + "003c" + "000a" + "30" + "0000" + be(870) + NOTHING)
        self.assertEqual((readings["battery_pct"], readings["detections"], readings["top_confidence_pct"]), (90, 1, 88.0))
        self.assertEqual(a1102(skipped), {})

    def test_bad_input_decodes_to_nothing(self):
        good = "30" + "0000" + be(870) + NOTHING
        self.assertEqual(a1102(""), {})
        self.assertEqual(a1102(good[:-2]), {})                  # cut short
        self.assertEqual(a1102("30"), {})
        self.assertEqual(a1102("7f0102"), {})                   # unknown frame
        self.assertEqual(a1102(good, port=192), {})
        self.assertEqual(decode_a1102(2, None), {})
        # What came before an unknown or cut-short frame is kept.
        self.assertEqual(a1102("0603" + "7f" + good), {"sensor_error_code": 3, "sensor_error": "CCL_SENSOR_NOT_RESPONSE"})
        self.assertEqual(a1102("0603" + good[:-2]), {"sensor_error_code": 3, "sensor_error": "CCL_SENSOR_NOT_RESPONSE"})


if __name__ == "__main__":
    unittest.main()
