"""Seeed SenseCAP S2100 data logger, S2107 temperature logger and S2120 weather station uplinks.

Layouts follow Seeed's TTN decoders at revision d0a234205fb9574dd03abd49561b60c243c0d1e3. An uplink holds one or
more frames, each a one-byte ID followed by a fixed number of bytes. Multi-byte values are big-endian and signed.
The vendor decoders ignore the port, so these do too.
"""
from __future__ import annotations

from functools import partial

# Bytes that follow each frame ID. The vendor files share one table that also lists frames of other products
# (Vision AI, development kits); those are walked past without being decoded.
_LENGTHS = {0x01: 10, 0x02: 8, 0x03: 1, 0x04: 9, 0x05: 4, 0x06: 1, 0x10: 9, 0x20: 10, 0x21: 10, 0x30: 10, 0x31: 10,
            0x32: 9, 0x33: 10, 0x34: 4, 0x35: 9, 0x36: 9, 0x37: 9, 0x38: 9, 0x39: 9, 0x40: 10, 0x41: 10, 0x42: 10,
            0x43: 10, 0x44: 10, 0x45: 10}
_S2107_LENGTHS = {**_LENGTHS, 0x46: 10, 0x47: 6, 0x48: 10, 0x49: 7, 0x7F: 1}
_S2120_LENGTHS = {**_LENGTHS, 0x4A: 10, 0x4B: 8, 0x4C: 6}

_ERRORS = {
    0x00: "none", 0x01: "sensor not found", 0x02: "sensor did not wake up", 0x03: "sensor did not respond",
    0x04: "sensor sent no data", 0x05: "bad data header", 0x06: "bad data checksum", 0x07: "first value not valid",
    0x08: "second value not valid", 0x09: "random number mismatch", 0x0A: "public key signature check failed",
    0x0B: "data signature check failed", 0x0C: "value too high", 0x0D: "value too low", 0x0E: "value missing",
    0x0F: "invalid argument", 0x10: "RS-485 bus busy", 0x11: "RS-485 receive error", 0x12: "RS-485 register missing",
    0x13: "RS-485 function failed", 0x14: "RS-485 write strategy error", 0x15: "configuration error", 0xFF: "unknown"}
_NO_PROBE = b"\x80\x00"     # the S2107 sends this in place of a temperature when no probe is connected
_CHANNEL_STATES = {0: "idle", 2: "abnormal"}


def _signed(data: bytes) -> int:
    return int.from_bytes(data, "big", signed=True)


def _unsigned(data: bytes) -> int:
    return int.from_bytes(data, "big")


def _put(readings: dict, key: str, value: float, low: float, high: float) -> None:
    """Keep a value only when it is physically possible."""
    if low <= value <= high:
        readings[key] = value


# ---- frames every model sends -------------------------------------------------------------------------------------
def _battery(data: bytes, readings: dict) -> None:
    _put(readings, "battery_pct", data[0], 0, 100)


def _interval(data: bytes, readings: dict) -> None:
    minutes = _unsigned(data[:2])
    if minutes:
        readings["report_interval_s"] = minutes * 60


def _device_info(data: bytes, readings: dict) -> None:
    # Battery, hardware and firmware versions, measurement interval in minutes. Frames 0x04 and 0x39 carry a
    # second interval after these, which is not decoded.
    _battery(data, readings)
    readings["hardware"] = f"{data[1]}.{data[2]}"
    readings["firmware"] = f"{data[3]}.{data[4]}"
    _interval(data[5:7], readings)


def _error(data: bytes, readings: dict) -> None:
    readings["sensor_error"] = _ERRORS.get(data[0], f"error {data[0]}")


def _sensor_id(data: bytes, readings: dict) -> None:
    readings["sensor_eui"] = data[1:9].hex().upper()


_COMMON = {0x03: _battery, 0x04: _device_info, 0x05: _interval, 0x06: _error, 0x10: _sensor_id}


def _decode(payload: bytes, lengths: dict, handlers: dict) -> dict:
    readings: dict = {}
    at = 0
    while at < len(payload):
        kind = payload[at]
        length = lengths.get(kind)
        if length is None or at + 1 + length > len(payload):    # unknown or cut short: keep what came before
            break
        handler = handlers.get(kind)
        if handler:
            handler(payload[at + 1:at + 1 + length], readings)
        at += 1 + length
    return readings


# ---- S2100 data logger --------------------------------------------------------------------------------------------
def _s2100_pair(at: int, data: bytes, readings: dict) -> None:
    # The first byte names two measurement numbers, one per half; zero means that half is unused.
    for number, start in ((data[0] >> 4, at), (data[0] & 0x0F, at + 4)):
        if number:
            readings[f"measurement_{number}"] = _signed(data[start:start + 4]) / 1000


def _s2100_numbered(data: bytes, readings: dict) -> None:
    # A pair of values whose measurement IDs start at 3920 and go up by two per channel.
    channel = data[0] >> 4
    if channel:
        first = 3920 + (channel - 1) * 2
        readings[f"measurement_{first}"] = _signed(data[1:5]) / 1000
        readings[f"measurement_{first + 1}"] = _signed(data[5:9]) / 1000


def _s2100_inputs(data: bytes, readings: dict) -> None:
    readings.update(datalogger_protocol=data[0], datalogger_gpio_input=data[1],
                    datalogger_analog_type=data[2], datalogger_analog_interface=data[3])


_S2100 = {**_COMMON, 0x30: partial(_s2100_pair, 2), 0x31: partial(_s2100_pair, 2), 0x32: partial(_s2100_pair, 1),
          0x33: partial(_s2100_pair, 2), 0x34: _s2100_inputs, 0x35: _s2100_numbered, 0x36: _s2100_numbered,
          0x37: _s2100_numbered, 0x38: _s2100_numbered, 0x39: _device_info}


def decode_s2100(port: int, payload: bytes) -> dict:
    """Decode an S2100 uplink. What each measurement means depends on the sensor wired to the logger."""
    return _decode(payload, _LENGTHS, _S2100)


# ---- S2107 temperature logger -------------------------------------------------------------------------------------
def _s2107_temperatures(data: bytes, readings: dict) -> None:
    for at, key in ((0, "temperature"), (2, "temperature_2"), (4, "temperature_3")):
        if data[at:at + 2] != _NO_PROBE:
            readings[key] = _signed(data[at:at + 2]) / 100


def _s2107_channels(data: bytes, readings: dict) -> None:
    for index, state in enumerate(data, 1):
        if state != 0xFF:       # FF: the logger has no such channel
            readings[f"channel_{index}_status"] = _CHANNEL_STATES.get(state, "normal")


# Frame 0x46 holds stored readings with the time they were taken; they are not current, so it is skipped.
_S2107 = {**_COMMON, 0x47: _s2107_temperatures, 0x48: _s2107_channels, 0x49: _device_info}


def decode_s2107(port: int, payload: bytes) -> dict:
    """Decode an S2107 uplink: up to three probe temperatures, channel states, battery and settings."""
    return _decode(payload, _S2107_LENGTHS, _S2107)


# ---- S2120 weather station ----------------------------------------------------------------------------------------
def _s2120_air(data: bytes, readings: dict) -> None:
    _put(readings, "temperature", _signed(data[0:2]) / 10, -100, 100)
    _put(readings, "humidity", data[2], 0, 100)
    _put(readings, "lux", _signed(data[3:7]), 0, 2 ** 31)
    readings["uv_index"] = data[7] / 10
    _put(readings, "wind_speed_ms", _signed(data[8:10]) / 10, 0, 3276.7)


def _s2120_wind_rain(data: bytes, readings: dict) -> None:
    _put(readings, "wind_direction_deg", _signed(data[0:2]), 0, 360)
    _put(readings, "rain_mm_h", _signed(data[2:6]) / 1000, 0, 2 ** 31)
    _put(readings, "air_pressure_kpa", _signed(data[6:8]) / 100, 0.01, 327.67)     # sent in units of 10 Pa


def _s2120_gust(data: bytes, readings: dict) -> None:
    _put(readings, "wind_gust_ms", _signed(data[0:2]) / 10, 0, 3276.7)
    _put(readings, "rain_accumulation_mm", _signed(data[2:6]) / 1000, 0, 2 ** 31)


_S2120 = {**_COMMON, 0x01: _s2120_air, 0x4A: _s2120_air, 0x02: _s2120_wind_rain, 0x4B: _s2120_wind_rain,
          0x4C: _s2120_gust}


def decode_s2120(port: int, payload: bytes) -> dict:
    """Decode an S2120 uplink: air, light, wind, rain and pressure readings, battery and settings."""
    return _decode(payload, _S2120_LENGTHS, _S2120)
