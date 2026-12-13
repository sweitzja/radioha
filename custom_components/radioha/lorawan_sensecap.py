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
