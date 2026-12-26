"""Protocol library: every radio protocol RadioHA knows of, and what the deployed gateways can do with each.

A protocol is how a device talks on the air. For most simple sensors the protocol also fixes the data format; LoRaWAN
is the exception, where each device model adds its own profile on top.

Each protocol gets one of these states for the gateways that are actually deployed:
  running     a gateway is set to it now and RadioHA decodes it
  ready       a gateway supports it but is set to something else
  capture     a gateway can record it (on/off keyed), but decoding is a manual export through rtl_433
  no_decoder  a gateway's radio can receive it, but RadioHA has no decoder for it
  no_radio    no deployed gateway has a radio for it
"""
from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path
import re

LIBRARY_FILE = Path(__file__).with_name("device_library.json")

# Radio chip types. "ranges" is what the gateway built around it is fitted for, in MHz.
RADIOS = {
    "CC1101": {"label": "CC1101", "ranges": [(300, 348), (387, 464), (779, 928)], "keying": ["OOK", "FSK"]},
    "SX127x": {"label": "SX127x", "ranges": [(863, 928)], "keying": ["OOK", "FSK", "LoRa"]},
    "SX126x": {"label": "SX126x", "ranges": [(863, 928)], "keying": ["LoRa"]},
    "SX1302": {"label": "SX1302 concentrator", "ranges": [(863, 928)], "keying": ["LoRa"]},
    "ESP-NOW": {"label": "ESP32 Wi-Fi radio", "ranges": [(2400, 2484)], "keying": ["ESP-NOW"]},
}
# Protocols RadioHA decodes itself. "radio" is the chip the gateway firmware implements it on. "listen" is the gateway
# setting that receives it when that is not the protocol's own id: several protocols can share one setting, because a
# radio set to it hears them all. "listen_frequency" is what the gateway is tuned to when the user picks the protocol.
NATIVE = [
    {"id": "lutron_caseta", "name": "Lutron Caseta / Clear Connect Type A", "category": "lighting", "keying": "FSK",
     "coding": "62.5 kBd, 10-bit bytes", "frequencies_mhz": [433.603], "radio": "CC1101", "listen_frequency": 433.6028,
     "fields": ["button", "level", "occupancy", "shade position"]},
    {"id": "acurite", "name": "AcuRite 5-in-1 weather station (Iris)", "category": "weather and climate", "keying": "OOK",
     "coding": "pulse width, 64 bits", "frequencies_mhz": [433.92], "radio": "SX127x", "listen": "ook",
     "listen_frequency": 433.92, "fields": ["temperature", "humidity", "wind speed", "wind direction", "rain", "battery"]},
    {"id": "wirelesstag", "name": "WirelessTag sensor tags", "category": "weather and climate", "keying": "FSK",
     "coding": "9.6 kBd", "frequencies_mhz": [431.0125, 437.092], "radio": "CC1101",
     "fields": ["temperature", "humidity", "battery", "motion"]},
    {"id": "makerfabs", "name": "Makerfabs soil moisture (raw LoRa)", "category": "weather and climate", "keying": "LoRa",
     "coding": "SF9, 125 kHz", "frequencies_mhz": [915.0], "radio": "SX127x", "listen_frequency": 915.0,
     "fields": ["soil moisture", "temperature", "battery"]},
    {"id": "esphome_radio", "name": "ESPHome sensor reports", "category": "other", "keying": "LoRa",
     "coding": "raw LoRa or ESP-NOW", "frequencies_mhz": [915.0], "radio": "SX127x",
     "fields": ["any ESPHome sensor"]},
    {"id": "lorawan", "name": "LoRaWAN", "category": "network", "keying": "LoRa", "coding": "US915, Class A",
     "frequencies_mhz": [902.3, 914.9], "radio": "SX1302", "fields": ["set by the device profile"]},
    {"id": "lorawan_sc", "name": "Single-channel LoRaWAN (YoLink)", "category": "network", "keying": "LoRa",
     "coding": "SF7, 125 kHz, one fixed channel", "frequencies_mhz": [910.3], "radio": "SX127x",
     "fields": ["set by the device profile"]},
]
STATE_ORDER = ["running", "ready", "capture", "no_decoder", "no_radio"]


@lru_cache(maxsize=1)
def load_library() -> list[dict]:
    """Device decoders taken from rtl_433 (see tools/build_device_library.py). Reads a file: call from a worker thread."""
    try:
        devices = json.loads(LIBRARY_FILE.read_text(encoding="utf-8"))["devices"]
    except (OSError, ValueError, KeyError):
        return []
    return [device for device in devices if device.get("source") != "radioha"]


CHIP_FAMILIES = {"cc1101": "CC1101", "sx127x": "SX127x", "sx126x": "SX126x"}


def radio_types(gateway: dict) -> list[str]:
    """Radio chips on a gateway, worked out from what its firmware offers."""
    supported = set(gateway.get("supported_protocols") or [])
    found = []
    if gateway.get("lorawan") is not None:
        found.append("SX1302")
    # A gateway on the radioha component names its chip with every packet.
    named = [CHIP_FAMILIES[radio] for radio in gateway.get("radios") or {} if radio in CHIP_FAMILIES]
    if named:
        found += named
        supported = set()
    # An SX127x gateway built for on/off-keyed sensors can offer Caseta too, so Caseta alone does not mean a CC1101.
    if "wirelesstag" in supported or ("lutron_caseta" in supported and "ook" not in supported):
        found.append("CC1101")
    if supported & {"makerfabs", "ook"}:
        found.append("SX127x")
    entities = (gateway.get("config") or {}).get("entities") or {}
    if "espnow_ready" in entities or "espnow" in (gateway.get("radios") or {}):
        found.append("ESP-NOW")
    return found


def _fits(radio: str, keying: str, frequencies: list[float]) -> bool:
    spec = RADIOS[radio]
    if keying not in spec["keying"]:
        return False
    return not frequencies or any(low <= mhz <= high for mhz in frequencies for low, high in spec["ranges"])


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60]


def _setting(entry: dict) -> str:
    return entry.get("listen", entry["id"])


def _choices(entry: dict, able: list[dict], gateways: list[dict], names: dict[str, str],
             device_counts: dict[str, int]) -> list[dict]:
    """For each gateway that can be switched to this protocol: whether it listens for it now and, if not, what
    switching it would stop. Only protocols RadioHA has devices for count as stopping. "covered" says another
    gateway keeps hearing what would stop. "open" marks a gateway that can be switched with nothing lost."""
    setting, out = _setting(entry), []
    for gateway in able:
        config = gateway.get("config") or {}
        if not config.get("configurable") or setting not in (config.get("listen_options") or config.get("options") or []):
            continue
        current = config.get("protocol")
        stops = []
        if current != setting:
            others = [names[g["key"]] for g in gateways
                      if g is not gateway and (g.get("config") or {}).get("protocol") == current]
            stops = [{"name": other["name"], "covered": bool(others), "by": others,
                      "devices": device_counts.get(other["id"], 0)}
                     for other in NATIVE if _setting(other) == current and device_counts.get(other["id"], 0)]
        out.append({"gateway": gateway["key"], "name": names[gateway["key"]], "active": current == setting,
                    "setting": setting, "frequency": entry.get("listen_frequency"), "stops": stops,
                    "open": current != setting and not stops,
                    # WirelessTag needs a network (frequency and sync word) chosen on the gateway itself.
                    "manual": entry["id"] == "wirelesstag"})
    return out


def catalog(gateways: list[dict], library: list[dict], lorawan_profiles: int,
            device_counts: dict[str, int] | None = None) -> dict:
    """The protocol list with each entry's state for these gateways (gateway views from the hub).
    device_counts: how many devices RadioHA knows for each protocol id, to point out ones nothing listens for."""
    device_counts = device_counts or {}
    radios = []
    for gateway in gateways:
        types = radio_types(gateway)
        # A gateway's firmware and antenna cover less than its chip can tune: use its own limits when it reports them.
        bounds = (gateway.get("config") or {}).get("frequency_bounds")
        ranges = [tuple(bounds)] if bounds else sorted({span for kind in types for span in RADIOS[kind]["ranges"]})
        radios.append({"key": gateway["key"], "name": gateway["name"], "types": types,
                       "current": (gateway.get("config") or {}).get("protocol"),
                       "capture": bool(gateway.get("capture_supported")),
                       "ranges": ranges,
                       "keying": sorted({k for kind in types for k in RADIOS[kind]["keying"]})})
    names = {radio["key"]: radio["name"] for radio in radios}
    protocols = []
    for entry in NATIVE:
        setting = _setting(entry)
        able = [g for g in gateways if setting in (g.get("supported_protocols") or [])]
        active = [g for g in able if (g.get("config") or {}).get("protocol") == setting
                  or (entry["id"] == "lorawan" and g.get("lorawan") is not None)
                  or (entry["id"] == "esphome_radio" and (g.get("config") or {}).get("protocol") == "makerfabs")]
        if active:
            state, reason = "running", f"Decoded now on {', '.join(names[g['key']] for g in active)}."
        elif able:
            state = "ready"
            reason = (f"{', '.join(names[g['key']] for g in able)} can decode this but is set to another protocol. "
                      "Switch it here; a radio listens to one protocol at a time.")
        else:
            state, reason = "no_radio", f"Needs a gateway with a {RADIOS[entry['radio']]['label']} radio."
        row = {**entry, "source": "RadioHA", "decoder": "RadioHA", "state": state, "reason": reason,
               "gateways": [g["key"] for g in (active or able)], "radios": [entry["radio"]],
               "devices": device_counts.get(entry["id"], 0), "choices": _choices(entry, able, gateways, names, device_counts)}
        if entry["id"] == "lorawan":
            row["profiles"] = lorawan_profiles
        protocols.append(row)
    seen: set[str] = set()
    for device in library:
        slug = _slug(device["name"])
        while slug in seen:
            slug += "-2"
        seen.add(slug)
        keying, frequencies = device["keying"], device.get("frequencies_mhz") or []
        fitting = [radio for radio in radios if keying in radio["keying"] and (
            not frequencies or any(low <= mhz <= high for mhz in frequencies for low, high in radio["ranges"]))]
        chip_only = [radio for radio in radios if radio not in fitting
                     and any(_fits(kind, keying, frequencies) for kind in radio["types"])]
        capturing = [radio for radio in fitting if radio["capture"] and "CC1101" in radio["types"]]
        chips = [kind for kind in ("CC1101", "SX127x") if _fits(kind, keying, frequencies)]
        where = f"{frequencies[0]:g} MHz" if frequencies else "its frequency"
        if not fitting:
            state = "no_radio"
            reason = (f"No deployed gateway can tune {where}." if chips else "Too far from any supported radio band.")
            if chip_only:
                reason += (f" The radio chip in {', '.join(r['name'] for r in chip_only)} covers it, but that gateway is built "
                           f"for {', '.join(f'{low:g}-{high:g}' for low, high in chip_only[0]['ranges'])} MHz.")
            elif chips:
                reason += f" Fits a {' or '.join(RADIOS[c]['label'] for c in chips)} gateway."
        elif keying == "OOK" and capturing:
            state = "capture"
            reason = (f"{', '.join(r['name'] for r in capturing)} can record this with pulse capture. Decoding is a manual step "
                      "today: export the capture and run rtl_433 on it. No entities are created.")
        elif keying == "OOK":
            state = "no_decoder"
            reason = f"{', '.join(r['name'] for r in fitting)} could receive this, but its firmware has no pulse capture."
        else:
            state = "no_decoder"
            reason = (f"{', '.join(r['name'] for r in fitting)} can receive this FSK signal, but RadioHA has no decoder for it. "
                      "An RTL-SDR with rtl_433 decodes it today.")
        protocols.append({"id": f"rtl433-{slug}", "name": device["name"], "category": device["category"], "keying": keying,
                          "coding": device["coding"], "frequencies_mhz": frequencies, "fields": device.get("fields", [])[:10],
                          "source": device.get("source", ""), "decoder": "rtl_433", "rtl_433_protocol": device.get("rtl_433_protocol"),
                          "short_us": device.get("short_us"), "state": state, "reason": reason,
                          "gateways": [r["key"] for r in (capturing if state == "capture" else fitting)], "radios": chips})
    counts = {state: sum(p["state"] == state for p in protocols) for state in STATE_ORDER}
    # Devices RadioHA knows that no gateway is listening for now.
    unheard = [{"id": p["id"], "name": p["name"], "devices": p["devices"], "state": p["state"]}
               for p in protocols if p.get("devices") and p["state"] in ("ready", "no_radio")]
    return {"unheard": unheard, "radios": radios, "radio_types": {key: {"label": spec["label"], "ranges": spec["ranges"], "keying": spec["keying"]}
                                               for key, spec in RADIOS.items()},
            "protocols": protocols, "counts": counts}
