"""Seeed SenseCAP catalog and stock S210x periodic measurements."""
from __future__ import annotations

from itertools import chain
from urllib.parse import quote

MANUFACTURER = "Seeed SenseCAP"
DECODER_REVISION = "d0a234205fb9574dd03abd49561b60c243c0d1e3"

# Models and orderable SKUs in Seeed's S210x catalog.
S210X = (
    ("S2101", "Air Temperature and Humidity Sensor", "Measures ambient temperature and relative humidity.", "114992867", (0x1001, 0x1002)),
    ("S2102", "Light Intensity Sensor", "Measures illuminance in lux.", "114992868", (0x1003,)),
    ("S2103", "CO₂, Temperature and Humidity Sensor", "Measures ambient CO₂, temperature and relative humidity.", "114992869", (0x1001, 0x1002, 0x1004)),
    ("S2104", "Soil Moisture and Temperature Sensor", "Measures volumetric water content and soil temperature.", "114992870", (0x1006, 0x1007)),
    ("S2105", "Soil Moisture, Temperature and EC Sensor", "Measures volumetric water content, soil temperature and bulk electrical conductivity.", "114992871", (0x1006, 0x1007, 0x100C)),
    ("S2106", "pH Sensor", "Reports pH and temperature from a connected probe.", "101070001", (0x1001, 0x100A)),
    ("S2108", "Soil Moisture, Temperature and Pore EC Sensor", "Measures volumetric water content, soil temperature, bulk and pore water conductivity, and permittivity.", "101070021", (0x1006, 0x1007, 0x100C, 0x106C, 0x106D)),
)

# Additional devices from Seeed's decoder repository and The Things Stack.
_OTHER = (
    ("S2100", "LoRaWAN Data Logger", "Reports measurements from connected Modbus RS-485, analog and other supported wired sensors.", "114992872", "S2100/TTN/SenseCAP_S2100_TTN_Decoder.js"),
    ("S2107", "Multi-Channel Temperature Sensor", "Reports temperatures from up to three wired resistance probes.", "114993078", "S2107/TTN/SenseCAP_S2107_TTN_Decoder.js"),
    ("S2120", "8-in-1 Weather Station", "Measures temperature, humidity, pressure, wind speed and direction, rainfall intensity, illuminance and UV index.", "", "S2120/TTN/SenseCAP_S2120_TTN_Decoder.js"),
    ("A1101", "Vision AI Sensor", "Runs image recognition at the device and uploads inference results over LoRaWAN.", "", "A1101/TTN/SenseCAP_A1101_TTN_Decoder.js"),
    ("A1102", "Vision AI V2 Sensor", "Runs visual detection at the device and uploads structured inference results over LoRaWAN.", "", "A1102/TTN/SenseCAP_A1102_TTN_Decoder.js"),
    ("T1000-A", "Card Asset Tracker", "Reports location and events from a card tracker with temperature, light and motion sensing.", "", "T1000/TTN/SenseCAP_T1000_TTN_Decoder.js"),
    ("T1000-B", "Card Asset Tracker", "Reports location and button events from a slim card tracker.", "", "T1000/TTN/SenseCAP_T1000_TTN_Decoder.js"),
    ("T1000-E", "LoRaWAN Tracker", "LoRaWAN edition with stock tracker firmware and its own payload format.", "", "T1000/TTN/SenseCAP_T1000E_TTN_Decoder.js"),
    ("T2000-A", "Industrial Asset Tracker", "Battery-powered GNSS and Bluetooth tracker with motion and tamper reports.", "", "T2000/TTN/SenseCAP_T2000_TTN_Decoder.js"),
    ("T2000-B", "Industrial Asset Tracker with Wi-Fi Scanning", "Battery-powered tracker with GNSS, Bluetooth and Wi-Fi scan reports.", "", "T2000/TTN/SenseCAP_T2000_TTN_Decoder.js"),
    ("T2000-C", "Solar Asset Tracker", "Solar-recharged GNSS and Bluetooth tracker for outdoor assets.", "", "T2000/TTN/SenseCAP_T2000_TTN_Decoder.js"),
    ("WM1110", "Wio Tracker 1110 Development Board", "Programmable geolocation board. The linked decoder is for Seeed's tracker firmware.", "", "WM1110/TTN/SenseCAP_WM1110_TTN_Decoder.js"),
    ("Wio-E5", "LoRaWAN Module", "Programmable radio module whose application payload depends on the connected host or firmware.", "", "https://www.thethingsnetwork.org/device-repository/devices/sensecap/loramodule-e5/"),
)
_GEN1 = (
    ("air-th", "Wireless Air Temperature and Humidity Sensor", "First-generation outdoor sensor that reports air temperature and relative humidity."),
    ("soil-th", "Wireless Soil Moisture and Temperature Sensor", "First-generation probe for soil volumetric water content and temperature."),
    ("light", "Wireless Light Intensity Sensor", "First-generation sensor that reports illuminance in lux."),
    ("co2", "Wireless CO₂ Sensor", "First-generation sensor that measures CO₂ with an external NDIR probe."),
    ("pressure", "Wireless Barometric Pressure Sensor", "First-generation sensor that reports atmospheric pressure."),
)

_FIELDS = {
    0x1001: "temperature", 0x1002: "humidity", 0x1003: "lux", 0x1004: "co2_ppm",
    0x1006: "temperature", 0x1007: "soil_moisture_pct", 0x100A: "soil_ph",
    0x100C: "soil_ec", 0x106C: "soil_pore_ec", 0x106D: "soil_permittivity",
}
_MODEL_IDS = {model: frozenset(ids) for model, _, _, _, ids in S210X}


def profile_key(model: str) -> str:
    return "sensecap-" + model.lower().replace(" ", "-")


def catalog():
    github = f"https://github.com/Seeed-Solution/SenseCAP-Decoder/blob/{DECODER_REVISION}"
    shared = "S210X/TTN/SenseCAP_S210X_TTN_Decoder.js"
    s210x = ((model, name, description, sku, shared) for model, name, description, sku, _ in S210X)
    for model, name, description, sku, source in chain(s210x, _OTHER):
        if not source.startswith("https://"):
            source = f"{github}/{quote(source)}"
        yield profile_key(model), {"manufacturer": MANUFACTURER, "model": model, "name": name,
                                   "description": description, "source": source, **({"sku": sku} if sku else {})}
    legacy = quote("SenseCAP Gen1 Sensor/SenseCAP_WirelessSensor_TTN_Decoder.js")
    for key, name, description in _GEN1:
        yield f"sensecap-gen1-{key}", {"manufacturer": MANUFACTURER, "model": "Gen 1", "name": name,
                                      "description": description, "source": f"{github}/{legacy}"}


def manufacturer_hint(dev_eui: str) -> str | None:
    # Seeed documents this OUI for SenseCAP nodes. It identifies the vendor family.
    return MANUFACTURER if dev_eui.upper().startswith("2CF7F1") else None


def decode_s210x(model: str, port: int, payload: bytes) -> dict:
    """Decode documented channel-one measurements and channel-zero battery status."""
    # The vendor formatter skips the two-byte trailer. Live readings are authenticated
    # by the LoRaWAN session before reaching this function.
    if port != 2 or len(payload) < 9 or (len(payload) - 2) % 7:
        return {}
    readings = {}
    measurements = _MODEL_IDS[model]
    for offset in range(0, len(payload) - 2, 7):
        channel = payload[offset]
        kind = int.from_bytes(payload[offset + 1:offset + 3], "little")
        value = payload[offset + 3:offset + 7]
        if channel == 0 and kind == 7:
            battery = int.from_bytes(value[:2], "little")
            interval = int.from_bytes(value[2:], "little")
            if battery <= 100:
                readings["battery_pct"] = battery
            if 1 <= interval <= 1440:
                readings["report_interval_s"] = interval * 60
        elif channel == 1 and kind in measurements:
            readings[_FIELDS[kind]] = int.from_bytes(value, "little", signed=True) / 1000
        elif channel and kind in _FIELDS:
            return {}
    return readings


# ---- T1000 card trackers ------------------------------------------------------------------------------------------
# Frame layouts follow Seeed's T1000 decoder at DECODER_REVISION. An uplink holds one or more frames, each a
# one-byte ID followed by this many bytes. Multi-byte values are big-endian.
_T1000_LENGTHS = {0x01: 46, 0x02: 15, 0x03: 31, 0x04: 9, 0x05: 4, 0x06: 21, 0x07: 41, 0x08: 34, 0x09: 17, 0x0A: 37,
                  0x0B: 30, 0x0D: 4, 0x0F: 16, 0x10: 12, 0x11: 13, 0x1A: 27, 0x1B: 47, 0x1C: 40, 0x1D: 19}
# Frames that open with event flags (3 bytes), a motion ID and the time of the fix, then these fields:
# (offset of position, of the Wi-Fi scan, of the Bluetooth scan, of temperature and light, of acceleration, of battery).
_T1000_REPORTS = {0x06: (8, None, None, 16, None, 20), 0x07: (None, 8, None, 36, None, 40),
                  0x08: (None, None, 8, 29, None, 33), 0x09: (8, None, None, None, None, 16),
                  0x0A: (None, 8, None, None, None, 36), 0x0B: (None, None, 8, None, None, 29),
                  0x0F: (None, None, None, 8, None, 12), 0x10: (None, None, None, None, None, 8),
                  0x1A: (8, None, None, 16, 20, 26), 0x1B: (None, 8, None, 36, 40, 46),
                  0x1C: (None, None, 8, 29, 33, 39)}
_T1000_EVENTS = ("started moving", "stopped moving", "motionless", "shock", "temperature", "light", "SOS", "button pressed")
_T1000_SOS_BIT = 6
_T1000_MODES = {0: "standby", 1: "periodic", 2: "event"}
_T1000_POSITIONING = {
    0: "ok", 1: "GNSS scan timed out", 2: "Wi-Fi scan timed out", 3: "Wi-Fi and GNSS scans timed out",
    4: "GNSS and Wi-Fi scans timed out", 5: "Bluetooth scan timed out", 6: "Bluetooth and Wi-Fi scans timed out",
    7: "Bluetooth and GNSS scans timed out", 8: "Bluetooth, Wi-Fi and GNSS scans timed out",
    9: "location server could not use the GNSS scan", 10: "location server could not use the Wi-Fi scan",
    11: "location server could not use the Bluetooth scan", 12: "accuracy too poor", 13: "time synchronisation failed",
    14: "satellite almanac too old"}
# Settings the tracker holds, as Seeed's payload page gives them. Commands go to the tracker on port 5.
_T1000_STRATEGIES = {0: "GPS only", 1: "Wi-Fi only", 2: "Wi-Fi + GPS", 3: "GPS + Wi-Fi", 4: "Bluetooth beacons only",
                     5: "Bluetooth beacons + Wi-Fi", 6: "Bluetooth beacons + GPS", 7: "Bluetooth beacons + Wi-Fi + GPS"}
_T1000_INTERVALS = ("heartbeat_minutes", "periodic_minutes", "event_minutes")
T1000_PORT = 5
T1000_SETTINGS = (
    {"name": "work_mode", "label": "Report", "type": "select", "options": [
        {"value": "standby", "label": "Only when the button is pressed"},
        {"value": "periodic", "label": "On a timer"},
        {"value": "event", "label": "When something happens (movement, shock)"}]},
    {"name": "periodic_minutes", "label": "Report every", "unit": "minutes", "type": "integer", "min": 1, "max": 10080,
     "show_if": {"work_mode": "periodic"}},
    {"name": "event_minutes", "label": "Report every, while something is happening", "unit": "minutes", "type": "integer",
     "min": 1, "max": 10080, "show_if": {"work_mode": "event"}},
    {"name": "heartbeat_minutes", "label": "Battery check-in every", "unit": "minutes", "type": "integer", "min": 1,
     "max": 10080, "help": "Sent when the tracker has reported nothing else for this long."},
    {"name": "positioning", "label": "Find position using", "type": "select",
     "options": [{"value": value, "label": label} for value, label in _T1000_STRATEGIES.items()]},
    {"name": "sos_mode", "label": "SOS on double press", "type": "select", "options": [
        {"value": 0, "label": "Report once"}, {"value": 1, "label": "Keep reporting, about once a minute"}]},
)
T1000_ACTIONS = (
    {"name": "locate", "label": "Locate now", "help": "The tracker finds and reports its position after its next report.",
     "port": T1000_PORT, "payload": "85"},
    {"name": "read", "label": "Read settings", "help": "The tracker reports the settings it holds.",
     "port": T1000_PORT, "payload": "88"},
)
T1000_REFRESH = (T1000_PORT, b"\x88")


def t1000_commands(changes: dict, values: dict) -> list[tuple[int, bytes, tuple[str, ...]]]:
    """The commands that make these changes. Each changes the settings it names and nothing else."""
    commands = []
    intervals = tuple(name for name in _T1000_INTERVALS if name in changes)
    if intervals:       # an interval of zero in this command leaves that interval as it is
        body = b"".join(changes.get(name, 0).to_bytes(2, "big") for name in _T1000_INTERVALS)
        commands.append((T1000_PORT, b"\x81" + body, intervals))
    if "positioning" in changes:
        commands.append((T1000_PORT, bytes([0x86, changes["positioning"]]), ("positioning",)))
    if "sos_mode" in changes:
        commands.append((T1000_PORT, bytes([0x80, changes["sos_mode"]]), ("sos_mode",)))
    if "work_mode" in changes:
        mode = next(code for code, name in _T1000_MODES.items() if name == changes["work_mode"])
        commands.append((T1000_PORT, bytes([0x83, mode]), ("work_mode",)))
    return commands


_T1000_ERRORS = {1: "could not get the time", 2: "satellite almanac too old", 3: "Doppler error"}


def _t1000_signed(data: bytes) -> int:
    return int.from_bytes(data, "big", signed=True)


def _t1000_events(flags: bytes, readings: dict) -> None:
    bits = int.from_bytes(flags, "big")
    readings["event"] = ", ".join(name for bit, name in enumerate(_T1000_EVENTS) if bits >> bit & 1) or "none"
    readings["sos"] = bool(bits >> _T1000_SOS_BIT & 1)


def _t1000_sensors(data: bytes, readings: dict) -> None:
    # 0x8000 marks a sensor the model does not have (the T1000-B has neither).
    if data[:2] != b"\x80\x00":
        readings["temperature"] = _t1000_signed(data[:2]) / 10
    if data[2:4] != b"\x80\x00":
        readings["light_pct"] = _t1000_signed(data[2:4])


def _t1000_scan(data: bytes) -> int:
    """How many access points or beacons a scan lists (each a MAC and a signal level; all FF is an empty slot)."""
    return sum(data[at:at + 6] != b"\xff" * 6 for at in range(0, len(data), 7))


def _t1000_seen(data: bytes, kind: str) -> list[dict]:
    """The access points or beacons in a scan, strongest first, each with its address and signal in dBm."""
    seen = [{"mac": data[at:at + 6].hex(":").upper(), "rssi": int.from_bytes(data[at + 6:at + 7], "big", signed=True),
             "kind": kind} for at in range(0, len(data) - 6, 7) if data[at:at + 6] != b"\xff" * 6]
    return sorted(seen, key=lambda entry: -entry["rssi"])


def _t1000_settings(readings: dict, mode: int, sos: int, positioning: int | None = None,
                    minutes: tuple[int, int, int] | None = None) -> None:
    told = readings.setdefault("_settings", {})
    if mode in _T1000_MODES:
        told["work_mode"] = _T1000_MODES[mode]
    if sos in (0, 1):
        told["sos_mode"] = sos
    if positioning is not None and positioning in _T1000_STRATEGIES:
        told["positioning"] = positioning
    if minutes is not None:
        told.update(zip(_T1000_INTERVALS, minutes))


def _t1000_battery(value: int, readings: dict) -> None:
    if value <= 100:
        readings["battery_pct"] = value


def _t1000_intervals(mode: int, minutes: tuple[int, int, int], readings: dict) -> None:
    readings["work_mode"] = _T1000_MODES.get(mode, str(mode))
    if mode in _T1000_MODES and 1 <= minutes[mode] <= 10080:
        readings["report_interval_s"] = minutes[mode] * 60


def decode_t1000(port: int, payload: bytes) -> dict:
    """Decode the stock uplinks of a T1000-A or T1000-B: position, battery, events and settings."""
    if port in (192, 199):      # the radio stack's own messages, not tracker data
        return {}
    readings: dict = {}
    at = 0
    while at < len(payload):
        kind = payload[at]
        if kind == 0x0E:        # a piece of a raw satellite scan that only a location server can turn into a position
            if at + 5 > len(payload):
                break
            at += 5 + payload[at + 4]
            readings["position_source"] = "raw satellite scan"
            continue
        length = _T1000_LENGTHS.get(kind)
        if length is None or at + 1 + length > len(payload):
            break
        data = payload[at + 1:at + 1 + length]
        at += 1 + length
        if kind in _T1000_REPORTS:
            position, wifi, bluetooth, sensors, motion, battery_at = _T1000_REPORTS[kind]
            _t1000_events(data[:3], readings)
            taken = int.from_bytes(data[4:8], "big")
            if position is not None:
                longitude = _t1000_signed(data[position:position + 4]) / 1e6
                latitude = _t1000_signed(data[position + 4:position + 8]) / 1e6
                if abs(latitude) <= 90 and abs(longitude) <= 180 and (latitude or longitude):
                    readings.update(latitude=latitude, longitude=longitude, position_time=taken,
                                    position_source="GNSS", positioning="ok")
            if wifi is not None:
                readings.update(wifi_seen=_t1000_scan(data[wifi:wifi + 28]), position_source="Wi-Fi scan",
                                _scan=_t1000_seen(data[wifi:wifi + 28], "wifi"))
            if bluetooth is not None:
                readings.update(bluetooth_seen=_t1000_scan(data[bluetooth:bluetooth + 21]), position_source="Bluetooth scan",
                                _scan=_t1000_seen(data[bluetooth:bluetooth + 21], "bluetooth"))
            if kind in (0x0F, 0x10):
                readings["position_source"] = "raw satellite scan"
            if sensors is not None:
                _t1000_sensors(data[sensors:sensors + 4], readings)
            if motion is not None:
                for axis, name in enumerate(("accel_x", "accel_y", "accel_z")):
                    readings[name] = _t1000_signed(data[motion + 2 * axis:motion + 2 * axis + 2])
            _t1000_battery(data[battery_at], readings)
        elif kind in (0x11, 0x1D):      # no position this time, and why
            readings["positioning"] = _T1000_POSITIONING.get(data[0], f"failed ({data[0]})")
            _t1000_events(data[1:4], readings)
            _t1000_sensors(data[8:12], readings)
            if kind == 0x1D:
                for axis, name in enumerate(("accel_x", "accel_y", "accel_z")):
                    readings[name] = _t1000_signed(data[12 + 2 * axis:14 + 2 * axis])
            _t1000_battery(data[-1], readings)
        elif kind in (0x01, 0x02):      # sent after joining: versions and settings
            _t1000_battery(data[0], readings)
            readings["firmware"] = f"{data[1]}.{data[2]}"
            readings["hardware"] = f"{data[3]}.{data[4]}"
            minutes = tuple(int.from_bytes(data[at_:at_ + 2], "big") for at_ in (7, 9, 11))
            _t1000_intervals(data[5], minutes, readings)
            readings["sos_mode"] = data[14]
            _t1000_settings(readings, data[5], data[14], data[6], minutes)
        elif kind == 0x04:
            minutes = tuple(int.from_bytes(data[at_:at_ + 2], "big") for at_ in (2, 4, 6))
            _t1000_intervals(data[0], minutes, readings)
            readings["sos_mode"] = data[8]
            _t1000_settings(readings, data[0], data[8], minutes=minutes)
        elif kind == 0x05:              # heartbeat
            _t1000_battery(data[0], readings)
            readings["work_mode"] = _T1000_MODES.get(data[1], str(data[1]))
            readings["sos_mode"] = data[3]
            _t1000_settings(readings, data[1], data[3], data[2])
        elif kind == 0x0D:
            code = int.from_bytes(data, "big")
            readings["positioning"] = _T1000_ERRORS.get(code, f"failed ({code})")
    return readings
