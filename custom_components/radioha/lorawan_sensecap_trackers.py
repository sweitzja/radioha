"""Seeed SenseCAP T1000-E and Wio Tracker 1110 (WM1110) uplinks.

Frame layouts follow Seeed's decoders at lorawan_sensecap.DECODER_REVISION. Like the T1000-A/B, an uplink holds one
or more frames, each a one-byte ID followed by its fields, and multi-byte values are big-endian. The reading names,
event names and positioning reasons are the T1000-A/B ones, so every tracker looks alike.
"""
from __future__ import annotations

from .lorawan_sensecap import (_T1000_POSITIONING, _t1000_battery, _t1000_events, _t1000_scan, _t1000_sensors,
                               _t1000_signed)

_STACK_PORTS = (192, 199)       # the radio stack's own messages, not tracker data
_AXES = ("accel_x", "accel_y", "accel_z")


def _absent(data: bytes) -> bool:
    """A value the device did not measure: the top bit alone (0x80, 0x8000, 0x800000, 0x80000000)."""
    return data[:1] == b"\x80" and not any(data[1:])


def _position(data: bytes, readings: dict) -> None:
    longitude = _t1000_signed(data[:4]) / 1e6
    latitude = _t1000_signed(data[4:8]) / 1e6
    if abs(latitude) <= 90 and abs(longitude) <= 180 and (latitude or longitude):
        readings.update(latitude=latitude, longitude=longitude, position_source="GNSS", positioning="ok")


# ---- T1000-E -----------------------------------------------------------------------------------------------------
# Every report opens with one byte of event flags, the battery, temperature and light. Some then carry three
# acceleration axes. What follows is a position, a scan (a count, then that many MAC and signal pairs) or nothing.
# The frames carry no time.
_T1000E_SETTINGS = 0x1E
_T1000E_REPORTS = {0x1F: (True, "position"), 0x20: (True, "wifi"), 0x21: (True, "bluetooth"),
                   0x22: (False, "position"), 0x23: (False, "wifi"), 0x24: (False, "bluetooth"),
                   0x25: (True, None), 0x26: (False, None)}      # ID: (has acceleration, what follows)


def decode_t1000e(port: int, payload: bytes) -> dict:
    """Decode the stock uplinks of a T1000-E: position, scans, battery, sensors, events and settings."""
    if port in _STACK_PORTS:
        return {}
    readings: dict = {}
    at = 0
    while at < len(payload):
        kind = payload[at]
        if kind == _T1000E_SETTINGS:
            length = 12
        elif kind in _T1000E_REPORTS:
            motion, tail = _T1000E_REPORTS[kind]
            head = 12 if motion else 6
            if tail == "position":
                length = head + 8
            elif tail is None:
                length = head
            else:
                if at + 1 + head >= len(payload):
                    break
                length = head + 1 + 7 * payload[at + 1 + head]
        else:
            break
        if at + 1 + length > len(payload):
            break
        data = payload[at + 1:at + 1 + length]
        at += 1 + length
        if kind == _T1000E_SETTINGS:        # sent after joining: versions and settings
            _t1000_battery(data[0], readings)
            readings["firmware"] = f"{data[1]}.{data[2]}"
            readings["hardware"] = f"{data[3]}.{data[4]}"
            readings["positioning_strategy"] = data[5]
            minutes = int.from_bytes(data[6:8], "big")
            if minutes:
                readings["report_interval_s"] = minutes * 60
            readings["accelerometer_enabled"] = bool(data[8])
            readings["sos_mode"] = data[9]
            readings["wifi_scan_limit"] = data[10]
            readings["bluetooth_scan_limit"] = data[11]
            continue
        _t1000_events(data[:1], readings)
        _t1000_battery(data[1], readings)
        _t1000_sensors(data[2:6], readings)
        if motion:
            for axis, name in enumerate(_AXES):
                value = data[6 + 2 * axis:8 + 2 * axis]
                if not _absent(value):
                    readings[name] = _t1000_signed(value)
        if tail == "position":
            _position(data[head:head + 8], readings)
        elif tail == "wifi":
            readings.update(wifi_seen=_t1000_scan(data[head + 1:]), position_source="Wi-Fi scan")
        elif tail == "bluetooth":
            readings.update(bluetooth_seen=_t1000_scan(data[head + 1:]), position_source="Bluetooth scan")
    return readings


# ---- Wio Tracker 1110 (WM1110) -----------------------------------------------------------------------------------
# Fixed frames, as this many bytes after the ID. 0x12 and 0x17 carry their own length.
_WM1110_LENGTHS = {0x13: 11, 0x14: 36, 0x15: 29, 0x16: 8, 0x18: 27}
# Sensor frame 0x18: (name, offset, size, signed, divisor). Sensors that are not fitted send the absent marker.
_WM1110_SENSORS = (("temperature", 7, 2, True, 10), ("humidity", 9, 1, False, 1), ("pressure_pa", 10, 3, False, 1),
                   ("distance_cm", 13, 2, False, 1), ("uv_index", 15, 2, False, 100), ("voc_index", 17, 2, False, 1),
                   ("noise_db", 19, 2, False, 1), ("accel_x", 21, 2, True, 100), ("accel_y", 23, 2, True, 100),
                   ("accel_z", 25, 2, True, 100))


def decode_wm1110(port: int, payload: bytes) -> dict:
    """Decode the uplinks of Seeed's tracker firmware on a Wio Tracker 1110: scans, events and sensors."""
    if port != 5:
        return {}
    readings: dict = {}
    at = 0
    while at < len(payload):
        kind = payload[at]
        if kind == 0x12:        # a piece of a raw satellite scan that only a location server can turn into a position
            if at + 5 > len(payload) or at + 5 + payload[at + 4] > len(payload):
                break
            at += 5 + payload[at + 4]
            readings["position_source"] = "raw satellite scan"
            continue
        if kind == 0x17:        # custom values; the second byte is the size of the whole frame
            if at + 2 > len(payload):
                break
            size = payload[at + 1]
            if size < 2 or at + size > len(payload):
                break
            data = payload[at + 2:at + size]
            at += size
            if size < 13 or size > 49 or (size - 9) % 4:
                continue        # the vendor decoder steps over a frame of an impossible size
            if not _absent(data[:3]):
                readings["custom_event_status"] = int.from_bytes(data[:3], "big")
            for index, start in enumerate(range(7, len(data), 4), 1):
                if not _absent(data[start:start + 4]):
                    readings[f"custom_measurement_{index}"] = int.from_bytes(data[start:start + 4], "big")
            continue
        length = _WM1110_LENGTHS.get(kind)
        if length is None or at + 1 + length > len(payload):
            break
        data = payload[at + 1:at + 1 + length]
        at += 1 + length
        if kind == 0x16:        # no position this time, and why
            readings["positioning"] = _T1000_POSITIONING.get(data[0], f"failed ({data[0]})")
            _t1000_events(data[1:4], readings)
            continue
        _t1000_events(data[:3], readings)
        if kind == 0x13:        # announces the raw satellite scan that follows in 0x12 frames
            readings["position_source"] = "raw satellite scan"
        elif kind == 0x14:
            readings.update(wifi_seen=_t1000_scan(data[8:36]), position_source="Wi-Fi scan")
        elif kind == 0x15:
            readings.update(bluetooth_seen=_t1000_scan(data[8:29]), position_source="Bluetooth scan")
        elif kind == 0x18:
            for name, start, size, signed, divisor in _WM1110_SENSORS:
                value = data[start:start + size]
                if not _absent(value):
                    number = int.from_bytes(value, "big", signed=signed)
                    readings[name] = number / divisor if divisor > 1 else number
    return readings
