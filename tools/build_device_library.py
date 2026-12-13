"""Build RadioHA's device library from the rtl_433 source: which devices exist, on what frequency, how they are coded.

    python build_device_library.py <rtl_433 source folder> [--help-text <saved output of "rtl_433 -R help">]

Writes library/devices.json and docs/DEVICE_LIBRARY.md. Everything comes from each decoder's `r_device` definition and
the comments around it in rtl_433 (GPL-2.0, https://github.com/merbanan/rtl_433); only names, numbers and field
names are taken, no code. Frequencies are those mentioned in the decoder's own comments, so many devices have none.
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# What each RadioHA radio can tune (MHz).
# Radio chip types: what each can tune (MHz), which keying it can receive, and which RadioHA gateway carries it.
# "board" is the range the fitted antenna and matching suit; the chip itself may tune wider.
RADIOS = {
    "CC1101": {"ranges": [(300, 348), (387, 464), (779, 928)], "keying": ["OOK", "FSK"], "gateway": "RadioHA Gateway",
               "note": "OOK and 2-FSK/GFSK/MSK up to 600 kBaud; raw pulse output for unknown OOK"},
    "SX127x": {"ranges": [(137, 1020)], "board": [(863, 928)], "keying": ["OOK", "FSK"], "gateway": "RadioHA Makerfabs",
               "note": "OOK, FSK and LoRa; the Makerfabs board is built for 915 MHz, so lower bands are weak"},
    "SX1302": {"ranges": [(863, 928)], "keying": ["LoRa"], "gateway": "LilyGO LoRaWAN gateway (8-channel concentrator)",
               "note": "LoRa only, eight channels at once; carries LoRaWAN, whose device profiles live in RadioHA's LoRaWAN profile library, not here"},
    "RTL-SDR": {"ranges": [(24, 1766)], "keying": ["OOK", "FSK"], "gateway": "USB stick on a PC, with rtl_433",
                "note": "receives everything rtl_433 decodes; needs a computer, not a gateway"},
}
BANDS = [(303.8, 304.0, "303.9"), (310, 319.9, "315"), (344, 346, "345"), (388, 392, "390"), (418, 418.1, "418"),
         (426, 430, "426-430 (Japan)"), (433, 435, "433.92"), (446, 448, "447 (Korea)"), (863, 870, "868"), (902, 928, "915")]
CODING = {"PCM": "plain bits (NRZ)", "PPM": "gap length", "PWM": "pulse length", "MANCHESTER_ZEROBIT": "Manchester",
          "DMC": "differential Manchester", "PIWM_DC": "pulse and gap length", "PWM_OSV": "Oregon Scientific v1",
          "RZ": "return to zero", "NRZS": "NRZ-S"}
NATIVE = [
    {"name": "Lutron Caseta / Clear Connect Type A", "category": "lighting", "keying": "FSK", "coding": "plain bits (NRZ)",
     "frequencies_mhz": [433.603], "bands": ["433.92"], "short_us": 16, "fields": ["button", "level", "device id"], "radios": ["CC1101", "RTL-SDR"],
     "radios_as_fitted": ["CC1101", "RTL-SDR"], "route": "native", "status": "decoded by the gateway today", "source": "radioha"},
    {"name": "WirelessTag sensor tags", "category": "weather and climate", "keying": "FSK", "coding": "plain bits (NRZ)",
     "frequencies_mhz": [431.012, 437.092], "bands": ["426-430 (Japan)"], "short_us": 104,
     "fields": ["temperature", "humidity", "battery", "motion"], "radios": ["CC1101", "SX127x", "RTL-SDR"],
     "radios_as_fitted": ["CC1101", "RTL-SDR"], "route": "native",
     "status": "decoded by the gateway today", "source": "radioha"},
]


def category(name: str, fields: list[str]) -> str:
    text, has = name.lower(), set(fields)
    if "tpms" in text or "tire" in text or "tyre" in text or "pressure_kPa" in has or "pressure_PSI" in has:
        return "tyre pressure"
    if has & {"wind_avg_km_h", "wind_avg_m_s", "wind_dir_deg", "rain_mm", "rain_in", "rain_rate_mm_h", "uv", "uvi", "light_lux",
              "strike_count", "wind_max_m_s", "wind_avg_mi_h"}:
        return "weather station"
    if has & {"energy_kWh", "power_W", "current_A", "consumption", "consumption_data", "volume_m3", "total_kWh", "meter_type",
              "depth_cm", "volume_gal"} or re.search(r"\bmeters?\b|energy|\bpower\b|watt|\boil\b|\btank\b|\bert\b|\bscm\b|m-bus|currentcost|efergy", text):
        return "meters and tanks"
    if has & {"temperature_C", "temperature_F", "humidity", "moisture", "temperature_1_C", "co2_ppm", "pm2_5_ug_m3"}:
        return "weather and climate"
    if re.search(r"alarm|security|pir|motion|contact|door|window|smoke|siren|honeywell|dsc|visonic|interlogix|x10 sec|leak|water sens", text) \
            or has & {"tamper", "alarm", "contact_open", "reed_open", "motion", "event"}:
        return "security and safety"
    if re.search(r"remote|switch|doorbell|button|keyfob|key fob|garage|gate|dimmer|socket|outlet|chime|fan|car key|cover|blind|shade", text) \
            or has & {"button", "cmd", "command", "state", "code", "unit", "channel", "house_code", "group", "btn"}:
        return "remotes and switches"
    return "other"


def band(mhz: float) -> str | None:
    for low, high, label in BANDS:
        if low <= mhz <= high:
            return label
    return None


def reach(frequencies: list[float], keying: str | None = None, fitted: bool = False) -> list[str]:
    """Radio types that can receive this. With no frequency stated, only the keying is checked."""
    out = []
    for radio, spec in RADIOS.items():
        if not ({keying} if keying else {"OOK", "FSK"}) & set(spec["keying"]):
            continue
        ranges = spec.get("board", spec["ranges"]) if fitted else spec["ranges"]
        if not frequencies or any(low <= f <= high for f in frequencies for low, high in ranges):
            out.append(radio)
    return out


def parse(source: Path, numbers: dict[str, tuple[int, bool]]) -> list[dict]:
    devices = []
    for path in sorted((source / "src" / "devices").glob("*.c")):
        text = path.read_text(encoding="utf-8", errors="replace")
        arrays = {m.group(1): re.findall(r'"([^"]+)"', m.group(2))
                  for m in re.finditer(r"static char const \*(?:const )?(\w+)\[\]\s*=\s*\{(.*?)\};", text, re.S)}
        last = 0
        for match in re.finditer(r"r_device const (\w+)\s*=\s*\{(.*?)\n\};", text, re.S):
            body, before = match.group(2), text[last:match.start()]
            last = match.end()
            name = re.search(r'\.name\s*=\s*"((?:[^"\\]|\\.)*)"', body)
            modulation = re.search(r"\.modulation\s*=\s*(\w+)", body)
            if not name or not modulation or "Template" in name.group(1):
                continue
            number = lambda key: (lambda m: float(m.group(1)) if m else None)(  # noqa: E731
                re.search(rf"\.{key}\s*=\s*([\d.]+)", body))
            keying, _, code = modulation.group(1).partition("_PULSE_")
            fields_name = re.search(r"\.fields\s*=\s*(\w+)", body)
            fields = [f for f in arrays.get(fields_name.group(1), []) if f not in ("model", "mic", "id")] if fields_name else []
            comments = " ".join(re.findall(r"/\*.*?\*/|//[^\n]*", before, re.S))
            found = sorted({round(float(v), 3) for v in re.findall(r"(?<![\d.])(\d{3}(?:\.\d{1,3})?) ?M[Hh]z", comments)
                            if band(float(v))})
            title = name.group(1).replace('\\"', '"')
            protocol, enabled = numbers.get(title, (None, "disabled" not in body.replace(".disabled    = 0", "")))
            short = number("short_width")
            entry = {"name": title, "category": category(title, fields), "keying": keying,
                     "coding": CODING.get(code, code), "frequencies_mhz": found,
                     "bands": sorted({band(f) for f in found}), "short_us": short, "long_us": number("long_width"),
                     "gap_us": number("gap_limit"), "reset_us": number("reset_limit"), "fields": fields,
                     "rtl_433_protocol": protocol, "rtl_433_default": enabled, "source": f"rtl_433 src/devices/{path.name}"}
            if keying == "OOK":
                entry["route"] = "pulse capture (OOK), then rtl_433"
                entry["status"] = "works by hand today (export a capture, run rtl_433 on pulses.ook); not automatic"
            elif short and short < 40:
                entry["route"] = "SDR with rtl_433"
                entry["status"] = "too fast for the gateway's pulse capture"
            else:
                entry["route"] = "SDR with rtl_433, or a native gateway decoder"
                entry["status"] = "rtl_433 cannot read FSK from pulse files; needs the SDR or its own decoder"
            entry["radios"] = reach(found, keying)
            entry["radios_as_fitted"] = reach(found, keying, fitted=True) if found else []
            devices.append(entry)
    return devices


def table(rows: list[dict]) -> list[str]:
    lines = ["| Device | Frequency MHz | Keying | Coding | Shortest pulse | Radio types | Reports | rtl_433 no. |", "|---|---|---|---|---|---|---|---|"]
    for d in sorted(rows, key=lambda d: d["name"].lower()):
        frequency = ", ".join(f"{f:g}" for f in d["frequencies_mhz"]) or "not stated"
        short = f"{d['short_us']:g} us" if d.get("short_us") else ""
        number = d.get("rtl_433_protocol")
        lines.append(f"| {d['name'].replace('|', '/')} | {frequency} | {d['keying']} | {d['coding']} | {short} | {', '.join(d['radios'])} | "
                     f"{', '.join(d['fields'][:8])} | {'' if number is None else number}{'' if d.get('rtl_433_default', True) else ' (off by default)'} |")
    return lines


def main() -> None:
    source = Path(sys.argv[1])
    numbers: dict[str, tuple[int, bool]] = {}
    if "--help-text" in sys.argv:
        for line in Path(sys.argv[sys.argv.index("--help-text") + 1]).read_text(encoding="utf-8", errors="replace").splitlines():
            found = re.match(r"\s*\[(\d+)\](\*?)\s+(.*\S)", line)
            if found:
                numbers[found.group(3)] = (int(found.group(1)), not found.group(2))
    devices = NATIVE + parse(source, numbers)
    version = source.name.replace("rtl_433-", "")
    by_band: dict[str, list[dict]] = defaultdict(list)
    for d in devices:
        for label in d["bands"] or ["not stated"]:
            by_band[label].append(d)
    bands = []
    for label in [b[2] for b in BANDS] + ["not stated"]:
        rows = by_band.get(label, [])
        if rows:
            centre = next(((low + high) / 2 for low, high, name in BANDS if name == label), None)
            bands.append({"band": label, "devices": len(rows), "ook": sum(d["keying"] == "OOK" for d in rows),
                          "fsk": sum(d["keying"] == "FSK" for d in rows),
                          "radios": reach([centre]) if centre else [],
                          "radios_as_fitted": reach([centre], fitted=True) if centre else [],
                          "categories": dict(Counter(d["category"] for d in rows).most_common())})
    out = ROOT / "library"
    out.mkdir(exist_ok=True)
    (out / "devices.json").write_text(json.dumps({"rtl_433_version": version, "radios": RADIOS, "bands": bands, "devices": devices},
                                                 indent=1), encoding="utf-8", newline="\n")
    keep = ("name", "category", "keying", "coding", "frequencies_mhz", "short_us", "fields", "rtl_433_protocol", "source")
    slim = [{key: d[key] for key in keep if d.get(key) not in (None, [], "")} | {"fields": d["fields"][:10]} for d in devices]
    (ROOT / "custom_components" / "radioha" / "device_library.json").write_text(
        json.dumps({"rtl_433_version": version, "devices": slim}, separators=(",", ":")), encoding="utf-8", newline="\n")
    ook = sum(d["keying"] == "OOK" for d in devices)
    stated = sum(bool(d["frequencies_mhz"]) for d in devices)
    lines = ["# Device library", "",
             f"{len(devices)} device decoders RadioHA could offer: 2 it decodes itself today and {len(devices) - 2} from rtl_433 {version}. "
             "Built by `tools/build_device_library.py`; the same data is in `library/devices.json`.", "",
             f"- **{ook} are on/off keyed (OOK).** The CC1101 gateway's pulse capture can record these and rtl_433 can decode the "
             "recording. Today that is a manual step (export, then run rtl_433 on `pulses.ook`).",
             f"- **{len(devices) - ook - 2} are FSK.** rtl_433 cannot read FSK from a pulse file, so these need the RTL-SDR or a decoder "
             "written for the gateway, as was done for Caseta and WirelessTag.",
             f"- **Frequencies are only known for {stated} devices.** They come from the comments in each decoder; the rest say nothing. "
             "Most unstated ones are 433.92 MHz (Europe) or 315/433.92/915 MHz (North America), which is a general rule, not a "
             "fact about each device.",
             "- **None of this has been tested against a real device here.** The table says what a decoder exists for.", "",
             "## Frequencies to watch", "", "| Band MHz | Decoders | OOK | FSK | Radios fitted for it | Mostly |", "|---|---|---|---|---|---|"]
    for b in bands:
        mostly = ", ".join(f"{k} {v}" for k, v in list(b["categories"].items())[:3])
        lines.append(f"| {b['band']} | {b['devices']} | {b['ook']} | {b['fsk']} | {', '.join(b['radios_as_fitted']) or ''} | {mostly} |")
    lines += ["", "A device listed on several frequencies is counted in each band.", "", "## Radio types", "",
              "| Radio | On | Can tune MHz | Fitted for MHz | Keying | Notes |", "|---|---|---|---|---|---|"]
    span = lambda ranges: ", ".join(f"{a}-{b}" for a, b in ranges)  # noqa: E731
    for radio, spec in RADIOS.items():
        can = [d for d in devices if radio in d["radios"]]
        lines.append(f"| {radio} | {spec['gateway']} | {span(spec['ranges'])} | {span(spec.get('board', spec['ranges']))} | "
                     f"{', '.join(spec['keying'])} | {spec['note']}. Matches {len(can)} decoders. |")
    lines += ["", "In the device tables, \"Radio types\" lists the chips whose tuning range and keying fit the device. Where the "
              "frequency is not stated, only the keying was checked. A match means the chip can receive the signal, not that "
              "RadioHA decodes it yet."]
    groups: dict[str, list[dict]] = defaultdict(list)
    for d in devices:
        groups[d["category"]].append(d)
    for name in ["weather station", "weather and climate", "tyre pressure", "meters and tanks", "security and safety",
                 "remotes and switches", "lighting", "other"]:
        if groups.get(name):
            lines += ["", f"## {name.capitalize()} ({len(groups[name])})", ""] + table(groups[name])
    lines += ["", "Categories are guessed from each decoder's name and the values it reports, so some are misfiled."]
    (ROOT / "docs" / "DEVICE_LIBRARY.md").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(len(devices), "devices;", ook, "OOK;", stated, "with a frequency")
    for b in bands:
        print(b["band"], b["devices"], b["ook"], b["fsk"], b["categories"])


if __name__ == "__main__":
    main()
