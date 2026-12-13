"""Decode stock Makerfabs LoRa Soil Moisture Sensor V3 packets."""
from __future__ import annotations

import re

PACKET = re.compile(
    rb"ID([0-9A-Fa-f]{6,8})\s+REPLY\s*:\s*SOIL\s+IN(?:EDX|DEX):(-?\d{1,5})\s+"
    rb"H:(-?\d{1,3}(?:\.\d{1,3})?|nan)\s+T:(-?\d{1,3}(?:\.\d{1,3})?|nan)\s+"
    rb"ADC:(\d{1,4})\s+BAT:(\d{1,4})"
)

V3_REFERENCE = {"dry_adc": 884, "wet_adc": 560}


def check_moisture_calibration(dry_adc: int | None, wet_adc: int | None) -> dict:
    if (type(dry_adc) is not int or type(wet_adc) is not int or dry_adc == wet_adc
            or not 0 <= dry_adc <= 65535 or not 0 <= wet_adc <= 65535):
        raise ValueError("Enter two different ADC reference values from 0 to 65535.")
    return {"dry_adc": dry_adc, "wet_adc": wet_adc}


def moisture_percentage(adc: int | float, calibration: dict) -> float:
    dry, wet = calibration["dry_adc"], calibration["wet_adc"]
    return round(min(100, max(0, 100 * (adc - dry) / (wet - dry))), 1)


def soil_calibration(device: dict) -> dict | None:
    if device.get("protocol") != "makerfabs" and not device.get("lorawan_soil"):
        return None
    if device.get("soil_calibration"):
        return {**device["soil_calibration"], "reference": "device"}
    if device.get("protocol") == "makerfabs":
        return {**V3_REFERENCE, "reference": "manufacturer"}
    return {}


def update_soil_moisture(device: dict) -> None:
    state = device["state"]
    calibration = soil_calibration(device)
    if calibration and (adc := state.get("soil_adc")) is not None:
        state["soil_moisture_pct"] = moisture_percentage(adc, calibration)
    else:
        state.pop("soil_moisture_pct", None)


def decode(data: bytes) -> dict:
    """Attribute only the stock ASCII format. Preserve other LoRa bytes as raw packets."""
    match = PACKET.fullmatch(data.rstrip(b" \r\n\x00")) if len(data) <= 100 else None
    if match:
        uid, seq, humidity, temperature, soil, battery = match.groups()
        counter, soil_adc, battery_adc = int(seq), int(soil), int(battery)
        if -32768 <= counter <= 32767 and soil_adc <= 1023 and battery_adc <= 1023:
            values = {
                "soil_adc": soil_adc,
                "battery_adc": battery_adc,
                # The stock sketch gives the nominal pack voltage, based on the input divider.
                "battery_v": round(battery_adc * 3.3 / 1024, 3),
            }
            rh, temp = float(humidity), float(temperature)
            if 0 <= rh <= 100:
                values["humidity"] = rh
            if -40 <= temp <= 85:
                values["temperature"] = temp
            uid = uid.decode("ascii").upper()
            return {"kind": "soil_report", "device": uid, "counter": counter, "values": values,
                    "summary": f"Makerfabs {uid} · soil ADC {soil_adc} · battery {values['battery_v']:.2f} V"}
    return {"kind": "raw", "summary": "Raw LoRa packet"}
