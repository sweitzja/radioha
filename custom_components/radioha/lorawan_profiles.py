"""Built-in application profiles for supported LoRaWAN devices."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from inspect import getsource

from . import battery, lorawan_sensecap, lorawan_sensecap_ai, lorawan_sensecap_s21, lorawan_sensecap_t2000, lorawan_sensecap_trackers, lorawan_yolink


@dataclass(frozen=True)
class ReportInterval:
    port: int
    minimum_minutes: int
    maximum_minutes: int
    encode: Callable[[int], bytes]


@dataclass(frozen=True)
class DeviceProfile:
    manufacturer: str
    name: str
    model: str
    decode: Callable[[int, bytes], dict]
    interval: ReportInterval | None = None
    description: str = ""
    reports_partial: bool = False
    encode_command: Callable[[dict], tuple[int, bytes]] | None = None
    deployment_notes: str = ""
    configuration: dict | None = None
    # ---- What a device plugin can add. The device's card draws itself from these; a plugin ships no page code. ----
    # Settings the device holds and reports back. Each is a field as in `configuration` (name, label, type and
    # limits or options), plus optional "unit", "help" and "show_if" ({other setting: value}).
    settings: tuple[dict, ...] = ()
    # Turns the settings to change into commands: (changes, all values) -> [(port, bytes, names it sets), ...].
    encode_settings: Callable[[dict, dict], list[tuple[int, bytes, tuple[str, ...]]]] | None = None
    # One-off commands shown as buttons: {"name", "label", "help", "port", "payload" (hex)}.
    actions: tuple[dict, ...] = ()
    # The command that makes the device report its settings, sent after a change so the change can be confirmed.
    refresh: tuple[int, bytes] | None = None
    # A decoder can also return two reserved readings:
    #   "_settings": {name: value}                    what the device says its settings are
    #   "_scan": [{"mac", "rssi", "kind"}, ...]       beacons ("bluetooth") or access points ("wifi") it heard


def native_formatter_sources(profile: DeviceProfile) -> tuple[str, str]:
    decoder = profile.decode.func if isinstance(profile.decode, partial) else profile.decode
    encoder = profile.encode_command or (profile.interval.encode if profile.interval else None)
    return getsource(decoder), getsource(encoder) if encoder else ""


def _agrosense_soil(port: int, payload: bytes) -> dict:
    # The older 10-byte format lacks the four-byte timestamp in the 14-byte format.
    if port != 2 or len(payload) not in (10, 14):
        return {}
    soil = int.from_bytes(payload[2:4], "big")
    if soil > 4095:
        return {}
    readings = {"soil_adc": soil, "battery_v": payload[4] / 10,
                "report_interval_s": int.from_bytes(payload[5:9], "big") / 1000}
    if len(payload) == 14:
        readings["device_time"] = int.from_bytes(payload[9:13], "big")
    return readings


def _agrosense_interval(minutes: int) -> bytes:
    return (minutes * 60).to_bytes(4, "big")


def _agrosense_pipe_pressure(port: int, payload: bytes) -> dict:
    if not 1 <= port <= 223 or len(payload) not in (18, 22):
        return {}
    voltage = int.from_bytes(payload[3:5], "big") / 1000
    readings = {"battery_v": payload[2] / 10, "pressure_sensor_v": voltage,
                "pressure_kpa": round((voltage - 0.483) * 400, 3),
                "report_interval_s": int.from_bytes(payload[13:17], "big") / 1000}
    if len(payload) == 22:
        readings["device_time"] = int.from_bytes(payload[17:21], "big")
    return readings


def _agrosense_light(port: int, payload: bytes) -> dict:
    # The 13-byte reports observed in the field have the same fields as the 12-byte format.
    if not 1 <= port <= 223 or len(payload) not in (12, 13, 16):
        return {}
    readings = {"battery_v": payload[2] / 10, "lux": int.from_bytes(payload[3:7], "big") / 100,
                "report_interval_s": int.from_bytes(payload[7:11], "big") / 1000}
    if (estimate := battery.voltage_estimate(readings["battery_v"], "aaa_2")) is not None:
        readings["battery_estimate_pct"] = estimate
    if len(payload) == 16:
        readings["device_time"] = int.from_bytes(payload[11:15], "big")
    return readings


def _qingping_pro_s(port: int, payload: bytes) -> dict:
    if (not 1 <= port <= 223 or len(payload) < 16 or payload[:2] != b"\x01\x41"
            or len(payload) != payload[2] + 5):
        return {}
    measurement_time = int.from_bytes(payload[4:8], "big")
    if payload[3] == 0x01:
        measurement = payload[8:14]
    elif payload[3] == 0x00 and len(payload) >= 18 and (len(payload) - 12) % 6 == 0:
        # History contains a starting time, an interval in seconds, and six-byte records.
        interval = int.from_bytes(payload[8:10], "big")
        measurement = payload[-8:-2]
        measurement_time += ((len(payload) - 18) // 6) * interval
    else:
        return {}
    packed = int.from_bytes(measurement[:3], "big")
    humidity = (packed & 0xFFF) / 10
    battery = measurement[5]
    readings = {"temperature": ((packed >> 12) - 500) / 10,
                "device_time": measurement_time}
    if humidity <= 100:
        readings["humidity"] = humidity
    if battery <= 100:
        readings["battery_pct"] = battery
    return readings


def _qingping_intervals(settings: dict) -> tuple[int, bytes]:
    recording = settings.get("recording_minutes")
    upload = settings.get("upload_minutes")
    if type(recording) is not int or not 1 <= recording <= 60:
        raise ValueError("Enter a recording interval of 1 to 60 whole minutes.")
    if type(upload) is not int or not 10 <= upload <= 1440:
        raise ValueError("Enter an upload interval of 10 to 1,440 whole minutes.")
    if set(settings) != {"recording_minutes", "upload_minutes"}:
        raise ValueError("Enter recording_minutes and upload_minutes.")
    packet = b"\x01\x47\x09" + upload.to_bytes(2, "big") + (recording * 60).to_bytes(2, "big") + bytes(5)
    crc = 0xFFFF
    for value in packet:
        crc ^= value
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
    return 10, packet + crc.to_bytes(2, "little")


def qingping_interval_fields(payload: bytes) -> dict:
    """Recover the two settings from a stored interval command."""
    if len(payload) != 14 or payload[:3] != b"\x01\x47\x09":
        return {}
    return {"upload_minutes": int.from_bytes(payload[3:5], "big"),
            "recording_minutes": int.from_bytes(payload[5:7], "big") // 60}


def _makerfabs_soil_gen2(port: int, payload: bytes) -> dict:
    if not 1 <= port <= 223 or len(payload) != 9:
        return {}
    return {"soil_adc": int.from_bytes(payload[2:4], "big"), "battery_v": payload[4] / 10,
            "humidity": int.from_bytes(payload[5:7], "big") / 10,
            "temperature": int.from_bytes(payload[7:9], "big", signed=True) / 10}


def _dragino_pb01(port: int, payload: bytes) -> dict:
    if port != 2 or len(payload) != 8:
        return {}
    return {"battery_v": int.from_bytes(payload[:2], "big") / 1000,
            "temperature": int.from_bytes(payload[4:6], "big", signed=True) / 10,
            "humidity": int.from_bytes(payload[6:8], "big") / 10}


def _dragino_lht65(port: int, payload: bytes) -> dict:
    if port != 2 or len(payload) != 11:
        return {}
    return {"battery_v": (int.from_bytes(payload[:2], "big") & 0x3FFF) / 1000,
            "temperature": int.from_bytes(payload[2:4], "big", signed=True) / 100,
            "humidity": (int.from_bytes(payload[4:6], "big") & 0xFFF) / 10}


_MAKERFAB_INTERVAL = ReportInterval(1, 5, 1440, _agrosense_interval)
PROFILES = {
    "makerfabs_agrosense_soil": DeviceProfile(
        "Makerfabs", "AgroSense Soil Moisture", "AGLWSM01", _agrosense_soil, _MAKERFAB_INTERVAL,
        "Capacitive soil probe that reports raw moisture readings, battery voltage, and its reporting interval.",
    ),
    "makerfabs_agrosense_pipe_pressure": DeviceProfile(
        "Makerfabs", "AgroSense Pipe Pressure Sensor", "AGLWPP01", _agrosense_pipe_pressure, _MAKERFAB_INTERVAL,
        "Monitors liquid or gas pressure in pipes and reports transducer voltage alongside the converted pressure.",
    ),
    "makerfabs_agrosense_light": DeviceProfile(
        "Makerfabs", "AgroSense Light Intensity Sensor", "AGLWL01", _agrosense_light, _MAKERFAB_INTERVAL,
        "BH1750 light sensor that reports illuminance in lux for growing and outdoor monitoring.",
    ),
    "qingping_cgp22lh": DeviceProfile(
        "Qingping", "Temp & RH Monitor Pro S", "CGP22LH", _qingping_pro_s,
        description="Indoor monitor with a local display for temperature and relative humidity, plus LoRaWAN reports.",
        encode_command=_qingping_intervals,
        configuration={"fport": 10, "fields": [
            {"name": "recording_minutes", "label": "Recording interval (min)", "type": "integer", "min": 1, "max": 60},
            {"name": "upload_minutes", "label": "Upload interval (min)", "type": "integer", "min": 10, "max": 1440},
        ]},
        deployment_notes=("Set the uplink data rate to DR2 (SF8, 125 kHz). Use US915 sub-band 2 with channels 8–15 and 65. "
                          "In the live trial, DR0 carried only setup messages. DR2 delivered temperature, humidity, and battery readings."),
    ),
    "makerfabs_lowaasr01": DeviceProfile(
        "Makerfabs", "Gen 2 Temperature, Humidity & Soil Moisture Sensor", "LOWAASR01", _makerfabs_soil_gen2,
        description="Capacitive soil probe with an AHT20 sensor for ambient temperature and relative humidity.",
    ),
    "dragino-pb01": DeviceProfile("Dragino", "LoRaWAN Push Button", "PB01", _dragino_pb01),
    "dragino-lht65": DeviceProfile("Dragino", "Temperature & Humidity Sensor", "LHT65", _dragino_lht65),
    "dragino-lht65n": DeviceProfile("Dragino", "Temperature & Humidity Sensor", "LHT65N", _dragino_lht65),
}

for _model, _name, _description, _, _ in lorawan_sensecap._OTHER:
    if _model in ("T1000-A", "T1000-B"):
        PROFILES[lorawan_sensecap.profile_key(_model)] = DeviceProfile(
            lorawan_sensecap.MANUFACTURER, _name, _model, lorawan_sensecap.decode_t1000,
            description=_description, reports_partial=True,
            deployment_notes="In Seeed's SenseCraft app set the platform to Other Platform before joining. "
                             "Positions from GNSS are decoded. Name the beacons and access points a Bluetooth or "
                             "Wi-Fi scan hears to get the room the tracker is in.",
            settings=lorawan_sensecap.T1000_SETTINGS, encode_settings=lorawan_sensecap.t1000_commands,
            actions=lorawan_sensecap.T1000_ACTIONS, refresh=lorawan_sensecap.T1000_REFRESH,
        )

# The rest of Seeed's catalog, each decoded as Seeed's own published decoder does.
_TRACKER_NOTES = ("In Seeed's SenseCraft app set the platform to Other Platform before joining. "
                  "Positions from GNSS are decoded; Wi-Fi and Bluetooth scans need a location service.")
_SENSECAP_DECODERS = {
    "S2100": (lorawan_sensecap_s21.decode_s2100, "Readings are numbered by channel, because their meaning depends on the sensor wired to the logger."),
    "S2107": (lorawan_sensecap_s21.decode_s2107, ""),
    "S2120": (lorawan_sensecap_s21.decode_s2120, ""),
    "A1101": (lorawan_sensecap_ai.decode_a1101, ""),
    "A1102": (lorawan_sensecap_ai.decode_a1102, ""),
    "T1000-E": (lorawan_sensecap_trackers.decode_t1000e, _TRACKER_NOTES),
    "T2000-A": (lorawan_sensecap_t2000.decode_t2000, _TRACKER_NOTES),
    "T2000-B": (lorawan_sensecap_t2000.decode_t2000, _TRACKER_NOTES),
    "T2000-C": (lorawan_sensecap_t2000.decode_t2000, _TRACKER_NOTES),
    "WM1110": (lorawan_sensecap_trackers.decode_wm1110, "Decodes Seeed's tracker firmware. Satellite, Wi-Fi and Bluetooth scans need a location service to become a position."),
}
for _model, _name, _description, _, _ in lorawan_sensecap._OTHER:
    if _model in _SENSECAP_DECODERS:
        _decode, _notes = _SENSECAP_DECODERS[_model]
        PROFILES[lorawan_sensecap.profile_key(_model)] = DeviceProfile(
            lorawan_sensecap.MANUFACTURER, _name, _model, _decode, description=_description, reports_partial=True,
            deployment_notes=_notes)
for _key, _name, _description in lorawan_sensecap._GEN1:
    PROFILES[f"sensecap-gen1-{_key}"] = DeviceProfile(
        lorawan_sensecap.MANUFACTURER, _name, "Gen 1", lorawan_sensecap_ai.decode_gen1, description=_description,
        reports_partial=True)

for _model, _name, _description, _, _ in lorawan_sensecap.S210X:
    PROFILES[lorawan_sensecap.profile_key(_model)] = DeviceProfile(
        lorawan_sensecap.MANUFACTURER, _name, _model,
        partial(lorawan_sensecap.decode_s210x, _model), description=_description, reports_partial=True,
    )

# YoLink (YoSmart) — model number auto-selects the decoder at adoption. reports_partial keeps a
# momentary reading (motion) until the next uplink; the binary_sensor self-clears after an hour.
for _model, _name, _description in lorawan_yolink.CATALOG:
    _decode = lorawan_yolink.DECODERS.get(_model)
    if _decode is not None:
        PROFILES[lorawan_yolink.profile_key(_model)] = DeviceProfile(
            lorawan_yolink.MANUFACTURER, _name, _model, _decode,
            description=_description, reports_partial=True,
        )
