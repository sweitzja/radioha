"""Battery telemetry and voltage reference ranges for supported device families."""
from __future__ import annotations

import math

_RANGES = {
    "aaa_2": (2.0, 3.0),
    "coin_3v": (2.4, 3.0),
    "liion_1s": (3.2, 4.2),
    "dragino_pb01": (2.1, 3.0),
    "dragino_lht65": (2.5, 3.0),
}
POWER_OPTIONS = {
    "": "Automatic",
    "battery": "Battery powered",
    "aaa_2": "Two 1.5 V alkaline cells",
    "coin_3v": "3 V lithium coin cell",
    "liion_1s": "Single 3.7 V lithium-ion cell",
    "external": "External power",
}
_LORAWAN_POWER = {
    "makerfabs_agrosense_light": "aaa_2",
    "makerfabs_agrosense_soil": "aaa_2",
    "makerfabs_lowaasr01": "aaa_2",
    "makerfabs_agrosense_pipe_pressure": "liion_1s",
    "dragino-pb01": "dragino_pb01",
    "dragino-lht65": "dragino_lht65",
    "dragino-lht65n": "dragino_lht65",
    "qingping_cgp22lh": "battery",
}


def _number(value: object) -> bool:
    return type(value) is int or (type(value) is float and math.isfinite(value))


def is_percentage(value: object) -> bool:
    return _number(value) and 0 <= value <= 100


def voltage_estimate(voltage: float | None, power: str) -> int | None:
    if power not in _RANGES or not _number(voltage) or voltage <= 0:
        return None
    empty, full = _RANGES[power]
    fraction = (min(full, max(empty, voltage)) - empty) / (full - empty)
    return round(fraction * 100)


def power_type(device: dict, lorawan_profile: str | None = None) -> str:
    if override := device.get("power_source"):
        return override
    protocol, kind = device.get("protocol"), device["kind"]
    if protocol == "makerfabs":
        return "aaa_2"
    if protocol == "acurite":
        return "battery"
    if protocol == "wirelesstag":
        if kind == "wt_hub":
            return "external"
        return "battery" if kind == "wt_tag" else "coin_3v"
    if protocol == "lutron_caseta":
        if kind in ("motion", "pico", "shade"):
            return "battery"
        return "external" if kind == "light" else ""
    if lorawan_profile in _LORAWAN_POWER:
        return _LORAWAN_POWER[lorawan_profile]
    if lorawan_profile and lorawan_profile.startswith("sensecap-s210"):
        return "battery"
    state = device["state"]
    voltage = state.get("battery_v")
    if is_percentage(state.get("battery_pct")) or (_number(voltage) and voltage > 0):
        return "battery"
    return ""


def update_estimate(device: dict, lorawan_profile: str | None = None) -> bool:
    """Refresh the estimate and return whether a new reading is available for entity creation."""
    state = device["state"]
    previous = state.pop("battery_estimate_pct", None)
    if is_percentage(state.get("battery_pct")):
        return False
    estimate = voltage_estimate(state.get("battery_v"), power_type(device, lorawan_profile))
    if estimate is None:
        return False
    state["battery_estimate_pct"] = estimate
    return previous is None


def formatter_readings(values: dict, profile: str | None) -> dict:
    """Recognize battery fields whose units are explicit or defined by the vendor codec."""
    fields = {"".join(c for c in name.casefold() if c.isalnum()): value for name, value in values.items()}
    readings = {}
    for key in ("batterypct", "batterypercent", "batterypercentage", "batterylevelpercent"):
        if is_percentage(value := fields.get(key)):
            readings["battery_pct"] = value
            break
    else:
        if profile and profile.startswith("milesight-") and is_percentage(value := fields.get("battery")):
            readings["battery_pct"] = value
    for key, divisor in (("batteryv", 1), ("batteryvoltage", 1), ("batterymv", 1000), ("batteryvoltagemv", 1000)):
        value = fields.get(key)
        if _number(value) and 0 < value <= 100 * divisor:
            readings["battery_v"] = value / divisor
            break
    return readings
