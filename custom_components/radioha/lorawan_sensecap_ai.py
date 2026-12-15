"""Seeed SenseCAP A1101 and A1102 vision sensors and the first-generation wireless sensors.

Layouts follow Seeed's published decoders at revision d0a234205fb9574dd03abd49561b60c243c0d1e3. The A1101 and the
first-generation sensors share one format: seven-byte frames, little-endian. The A1102 has its own: frames that open
with a one-byte ID that sets their length, big-endian. Every decoder returns a flat dict and {} for anything that is
not a data uplink.
"""
from __future__ import annotations

# ---- A1101 and first-generation sensors ---------------------------------------------------------------------------
# An uplink is any number of frames followed by a two-byte trailer. The vendor decoder does not verify the trailer
# (its CRC check always passes), so it is skipped here too. A frame is: channel (1 byte), ID (2), value (4).
# IDs above 4096 are measurements, sent as a signed number of thousandths.
_MEASUREMENTS = {4097: "temperature", 4098: "humidity", 4099: "lux", 4100: "co2_ppm", 4102: "temperature",
                 4103: "soil_moisture_pct", 4106: "soil_ph", 4108: "soil_ec"}
_PRESSURE_PA = 4101                     # barometric pressure arrives in pascals and is reported in kilopascals
_A1101_DETECTIONS = range(4175, 4185)   # "AI detection" result slots 1 to 10


def _is_data(port: int, payload) -> bool:
    """Whether this can be sensor data. Ports 192, 199 and 224 up belong to the radio stack and to LoRaWAN itself."""
    if not isinstance(port, int) or not isinstance(payload, (bytes, bytearray)):
        return False
    return port not in (0, 192, 199) and port < 224


def _detection(readings: dict, found: list, slot: int, raw: int, bump: bool = False) -> None:
    """Record one detection slot. The whole part of the value is the class and the thousandths are the confidence."""
    prefix = f"detection_{slot}"
    # The A1102 decoder adds 0.01 to every confidence value (one percentage point); the A1101 decoder adds nothing.
    readings[f"{prefix}_value"] = round(raw / 1000 + (0.01 if bump else 0), 3)
    if raw < 0:                         # a class cannot be negative, so there is nothing to split
        return
    confidence = round(raw % 1000 / 10 + (1 if bump else 0), 1)
    readings[f"{prefix}_class"] = raw // 1000
    readings[f"{prefix}_confidence_pct"] = confidence
    found.append((confidence, raw // 1000))


def _summarise(readings: dict, found: list) -> None:
    """Add the number of detections in this uplink and the most confident one."""
    readings["detections"] = len(found)
    if found:
        confidence, top = max(found, key=lambda item: item[0])
        readings["top_class"] = top
        readings["top_confidence_pct"] = confidence


def _decode_frames(port: int, payload: bytes, vision: bool) -> dict:
    if not _is_data(port, payload) or len(payload) < 2 or (len(payload) - 2) % 7:
        return {}
    readings: dict = {}
    found: list = []
    slots_seen = False
    probe_low = probe_high = None
    for at in range(0, len(payload) - 2, 7):
        kind = int.from_bytes(payload[at + 1:at + 3], "little")
        value = payload[at + 3:at + 7]
        if kind > 4096:
            raw = int.from_bytes(value, "little", signed=True)
            if vision and kind in _A1101_DETECTIONS:
                slots_seen = True
                _detection(readings, found, kind - _A1101_DETECTIONS.start + 1, raw)
            elif kind == _PRESSURE_PA:
                readings["air_pressure_kpa"] = raw / 1_000_000      # thousandths of a pascal to kilopascals
            else:
                readings[_MEASUREMENTS.get(kind, f"measurement_{kind}")] = raw / 1000
        elif kind == 0:                 # versions of the node itself
            readings["hardware"] = f"{value[3]}.{value[2]}"
            readings["firmware"] = f"{value[1]}.{value[0]}"
        elif kind == 2:                 # the probe's ID arrives as two halves
            probe_low = value[::-1].hex().upper()
        elif kind == 3:
            probe_high = value[::-1].hex().upper()
        elif kind == 7:                 # battery, then the reporting interval in minutes
            battery = int.from_bytes(value[:2], "little")
            interval = int.from_bytes(value[2:], "little")
            if battery <= 100:
                readings["battery_pct"] = battery
            if interval:
                readings["report_interval_s"] = interval * 60
        elif kind == 9:                 # which recognition model is loaded
            readings.update(detection_type=value[3], model_id=value[2], model_version=value[1])
        elif kind == 0x120:
            readings["sensor_removed"] = True
        # Every other ID (the probe's version, 4, 5, 6 and unknown ones) carries nothing the vendor decoder reports.
    if probe_low and probe_high:
        readings["sensor_id"] = probe_high + probe_low
    if slots_seen:
        _summarise(readings, found)
    return readings


def decode_a1101(port: int, payload: bytes) -> dict:
    """Decode an A1101 Vision AI uplink: detections, loaded model, battery, interval and versions."""
    return _decode_frames(port, payload, vision=True)


def decode_gen1(port: int, payload: bytes) -> dict:
    """Decode a first-generation SenseCAP wireless sensor uplink: measurements, battery, interval and versions."""
    return _decode_frames(port, payload, vision=False)


# ---- A1102 ---------------------------------------------------------------------------------------------------------
# Bytes that follow each frame ID. An unknown ID ends the uplink, because its length cannot be known.
_A1102_LENGTHS = {
    **dict.fromkeys((0x01, 0x20, 0x21, 0x30, 0x31, 0x33, 0x40, 0x41, 0x42, 0x43, 0x44, 0x45), 10),
    0x02: 8, 0x03: 1, 0x06: 1, 0x05: 4, 0x34: 4,
    **dict.fromkeys((0x04, 0x10, 0x32, 0x35, 0x36, 0x37, 0x38, 0x39), 9)}
_A1102_NOTHING = -1000                  # marks an empty detection slot
_A1102_METER = "Digital Meter Electricity"
_A1102_DIGITS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")
# Model number: (name, class labels).
_A1102_MODELS = {60086: ("Person Detection--Swift YOLO", ("person",)), 60113: (_A1102_METER, _A1102_DIGITS),
                 60242: ("Person Detection", ("Person",))}
_A1102_ERRORS = (
    "CCL_SENSOR_ERROR_NONE", "CCL_SENSOR_NOT_FOUND", "CCL_SENSOR_WAKEUP_ERROR", "CCL_SENSOR_NOT_RESPONSE",
    "CCL_SENSOR_DATA_EMPTY", "CCL_SENSOR_DATA_HEAD_ERROR", "CCL_SENSOR_DATA_CRC_ERROR", "CCL_SENSOR_DATA_B1_NO_VALID",
    "CCL_SENSOR_DATA_B2_NO_VALID", "CCL_SENSOR_RANDOM_NOT_MATCH", "CCL_SENSOR_PUBKEY_SIGN_VERIFY_FAILED",
    "CCL_SENSOR_DATA_SIGN_VERIFY_FAILED", "CCL_SENSOR_DATA_VALUE_HI", "CCL_SENSOR_DATA_VALUE_LOW",
    "CCL_SENSOR_DATA_VALUE_MISSED", "CCL_SENSOR_ARG_INVAILD", "CCL_SENSOR_RS485_MASTER_BUSY",
    "CCL_SENSOR_RS485_REV_DATA_ERROR", "CCL_SENSOR_RS485_REG_MISSED", "CCL_SENSOR_RS485_FUN_EXE_ERROR",
    "CCL_SENSOR_RS485_WRITE_STRATEGY_ERROR", "CCL_SENSOR_CONFIG_ERROR")     # names as the vendor decoder spells them


def _signed(data: bytes) -> int:
    return int.from_bytes(data, "big", signed=True)


def _a1102_model(data: bytes) -> int:
    """The model number carried in the second value of a 0x33 frame."""
    return int(_signed(data[6:10]) / 1000) - 1_000_000


def decode_a1102(port: int, payload: bytes) -> dict:
    """Decode an A1102 Vision AI V2 uplink: detections, loaded model, sensor errors, battery and versions."""
    if not _is_data(port, payload):
        return {}
    frames = []
    at = 0
    while at < len(payload):
        length = _A1102_LENGTHS.get(payload[at])
        if length is None or at + 1 + length > len(payload):
            break
        frames.append((payload[at], payload[at + 1:at + 1 + length]))
        at += 1 + length

    # The loaded model decides what the detection values mean, so find it before reading them.
    model_name, labels = "unknown model", ()
    for kind, data in frames:
        if kind == 0x33 and _a1102_model(data) in _A1102_MODELS:
            model_name, labels = _A1102_MODELS[_a1102_model(data)]
    meter = model_name == _A1102_METER

    readings: dict = {}
    found: list = []
    slots_seen = False

    def slot(number: int, raw: int) -> None:
        nonlocal slots_seen
        slots_seen = True
        if raw == _A1102_NOTHING:
            return
        if meter:                       # a meter digit: the value is reported as it is, with no confidence
            readings[f"detection_{number}_value"] = raw / 1000
            if raw >= 0:
                readings[f"detection_{number}_class"] = raw // 1000
            found.append((0, raw // 1000))
        else:
            _detection(readings, found, number, raw, bump=True)
        if 0 <= raw // 1000 < len(labels):
            readings[f"detection_{number}_label"] = labels[raw // 1000]

    for kind, data in frames:
        if kind == 0x06:
            readings["sensor_error_code"] = data[0]
            readings["sensor_error"] = (_A1102_ERRORS[data[0]] if data[0] < len(_A1102_ERRORS) else
                                        "CCL_SENSOR_DATA_ERROR_UNKONW" if data[0] == 0xFF else "CC_OTHER_FAILED")
        elif kind == 0x10:              # the attached sensor: status bit, type and ID
            readings.update(sensor_status=data[0] >> 3 & 1, sensor_channel_type=data[0] & 7,
                            sensor_id=data[1:9].hex().upper())
        elif kind in (0x30, 0x31):      # slots 1 and 2
            slot(1, _signed(data[2:6]))
            slot(2, _signed(data[6:10]))
        elif kind == 0x32:              # two slots, numbered by the two halves of the first byte
            slot(data[0] >> 4, _signed(data[1:5]))
            slot(data[0] & 15, _signed(data[5:9]))
        elif kind == 0x33:              # one slot, then the model when the second number is 10
            slot(data[0] >> 4, _signed(data[2:6]))
            if data[0] & 15 == 10 and _signed(data[6:10]) != _A1102_NOTHING:
                readings["model"] = model_name
                readings["model_id"] = _a1102_model(data)
        elif kind == 0x39:              # status: battery, versions and intervals
            if data[0] <= 100:
                readings["battery_pct"] = data[0]
            readings["hardware"] = f"{data[1]}.{data[2]}"
            readings["firmware"] = f"{data[3]}.{data[4]}"
            if _signed(data[5:7]) > 0:
                readings["report_interval_s"] = _signed(data[5:7]) * 60
            readings["threshold_measure_interval_raw"] = _signed(data[7:9])
        # The vendor decoder reads past every other frame without reporting anything from it.
    if slots_seen:
        readings["detections"] = len(found)
        if found and not meter:
            _summarise(readings, found)
    return readings
