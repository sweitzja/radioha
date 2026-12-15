"""Seeed SenseCAP T2000-A, T2000-B and T2000-C industrial asset trackers."""
from __future__ import annotations

from .lorawan_sensecap import (_T1000_ERRORS, _T1000_EVENTS, _T1000_MODES, _T1000_POSITIONING, _T1000_SOS_BIT,
                               _t1000_battery, _t1000_intervals, _t1000_scan, _t1000_signed)

# Frame layouts follow Seeed's T2000 decoder at lorawan_sensecap.DECODER_REVISION. An uplink holds one or more
# frames, each a one-byte ID followed by this many bytes. Multi-byte values are big-endian.
_LENGTHS = {0x0C: 0, 0x0D: 4, 0x27: 45, 0x28: 29, 0x29: 11, 0x2A: 5, 0x2B: 22, 0x2E: 16, 0x31: 14, 0x32: 8}
# Scan frames grow with the number of access points or beacons found: (offset of that count, key to report, source).
_SCANS = {0x2C: (14, "wifi_seen", "Wi-Fi scan"), 0x2D: (14, "bluetooth_seen", "Bluetooth scan"),
          0x2F: (8, "wifi_seen", "Wi-Fi scan"), 0x30: (8, "bluetooth_seen", "Bluetooth scan")}
# Frames that open with event flags (2 bytes), a motion ID and the time of the fix, then these fields:
# (offset of acceleration, of position, of battery).
_REPORTS = {0x2B: (7, 13, 21), 0x2C: (7, None, 13), 0x2D: (7, None, 13),
            0x2E: (None, 7, 15), 0x2F: (None, None, 7), 0x30: (None, None, 7)}
# The same flags as the T1000, plus one for the tracker being taken off its mount.
_EVENTS = _T1000_EVENTS + ("tamper",)
_TAMPER_BIT = 8
_POSITIONING = {**_T1000_POSITIONING, 15: "GNSS and Bluetooth scans timed out"}


def _events(flags: bytes, readings: dict) -> None:
    bits = int.from_bytes(flags, "big")
    readings["event"] = ", ".join(name for bit, name in enumerate(_EVENTS) if bits >> bit & 1) or "none"
    readings["sos"] = bool(bits >> _T1000_SOS_BIT & 1)
    readings["tamper"] = bool(bits >> _TAMPER_BIT & 1)


def _acceleration(data: bytes, readings: dict) -> None:
    for axis, name in enumerate(("accel_x", "accel_y", "accel_z")):
        value = data[2 * axis:2 * axis + 2]
        if value != b"\x80\x00":        # marks an axis with no reading
            readings[name] = _t1000_signed(value)


def _minutes(data: bytes, at: int) -> int:
    return int.from_bytes(data[at:at + 2], "big")


def _mode(data: bytes, readings: dict) -> None:
    """Work mode, positioning strategy, the three report intervals and two switches (10 bytes, or 4 without intervals)."""
    readings["positioning_strategy"] = data[1]
    if len(data) == 4:
        readings["work_mode"] = _T1000_MODES.get(data[0], str(data[0]))
        switches = data[2:4]
    else:
        _t1000_intervals(data[0], (_minutes(data, 2), _minutes(data, 4), _minutes(data, 6)), readings)
        switches = data[8:10]
    readings["accelerometer_enabled"] = bool(switches[0])
    readings["anti_theft_enabled"] = bool(switches[1])


def _motion_settings(data: bytes, readings: dict) -> None:
    """Motion, motionless and shock detection settings (11 bytes); the two times are in minutes on the wire."""
    readings["motion_detection_enabled"] = bool(data[0])
    readings["motion_start_interval_s"] = _minutes(data, 3) * 60
    readings["motionless_detection_enabled"] = bool(data[5])
    readings["motionless_timeout_s"] = _minutes(data, 6) * 60
    readings["shock_detection_enabled"] = bool(data[8])


def decode_t2000(port: int, payload: bytes) -> dict:
    """Decode the stock uplinks of a T2000-A, T2000-B or T2000-C: position, battery, events and settings."""
    if port in (192, 199):      # the radio stack's own messages, not tracker data
        return {}
    payload = bytes(payload)
    readings: dict = {}
    at = 0
    while at < len(payload):
        kind = payload[at]
        if kind in _SCANS:
            count_at, seen, source = _SCANS[kind]
            if at + 1 + count_at >= len(payload):
                break
            length = count_at + 1 + 7 * payload[at + 1 + count_at]
        else:
            length = _LENGTHS.get(kind)
        if length is None or at + 1 + length > len(payload):
            break
        data = payload[at + 1:at + 1 + length]
        at += 1 + length
        if kind in _REPORTS:
            motion, position, battery_at = _REPORTS[kind]
            _events(data[:2], readings)
            if motion is not None:
                _acceleration(data[motion:motion + 6], readings)
            if position is not None:
                longitude = _t1000_signed(data[position:position + 4]) / 1e6
                latitude = _t1000_signed(data[position + 4:position + 8]) / 1e6
                if abs(latitude) <= 90 and abs(longitude) <= 180 and (latitude or longitude):
                    readings.update(latitude=latitude, longitude=longitude,
                                    position_time=int.from_bytes(data[3:7], "big"),
                                    position_source="GNSS", positioning="ok")
            if kind in _SCANS:
                readings[seen] = _t1000_scan(data[count_at + 1:])
                readings["position_source"] = source
            _t1000_battery(data[battery_at], readings)
        elif kind in (0x31, 0x32):      # no position this time, and why
            readings["positioning"] = _POSITIONING.get(data[0], f"failed ({data[0]})")
            _events(data[1:3], readings)
            if kind == 0x31:
                _acceleration(data[7:13], readings)
            _t1000_battery(data[-1], readings)
        elif kind == 0x27:              # sent after joining: versions and settings
            _t1000_battery(data[0], readings)
            readings["firmware"] = f"{data[1]}.{data[2]}"
            readings["hardware"] = f"{data[3]}.{data[4]}"
            _mode(data[5:15], readings)
            _motion_settings(data[16:27], readings)
        elif kind == 0x28:
            _mode(data[:10], readings)
        elif kind == 0x29:
            _motion_settings(data, readings)
        elif kind == 0x2A:              # heartbeat
            _t1000_battery(data[0], readings)
            _mode(data[1:], readings)
        elif kind == 0x0D:
            code = int.from_bytes(data, "big")
            readings["positioning"] = _T1000_ERRORS.get(code, f"failed ({code})")
        # 0x0C asks the network for the time and carries nothing to report.
    return readings
