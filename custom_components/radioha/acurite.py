"""AcuRite 5-in-1 weather station (Iris, model 06004 / VN1TXC) decoder. Pure Python, no Home Assistant imports.

The station sends on 433.92 MHz, on/off keyed, pulse-width coded: after four sync pulses a long pulse is a 1 and a
short pulse a 0. A transmission is the same 8-byte message three times, about every 18.5 s, alternating two message
types. Input here is one 8-byte message in that bit sense (long pulse = 1). Layout: RadioHA/docs/ACURITE.md.
"""
from __future__ import annotations

PROTOCOL = "acurite"
KIND_5N1 = "acurite_5n1"
LENGTH = 8
CHANNELS = {0b11: "A", 0b10: "B", 0b00: "C"}
WIND_RAIN, WIND_CLIMATE = 0x31, 0x38
# Wind vane position (4 bits) to compass degrees. Only position 3 (270) has been seen on the air here.
DIRECTIONS = (315.0, 247.5, 292.5, 270.0, 337.5, 225.0, 0.0, 202.5, 67.5, 135.0, 90.0, 112.5, 45.0, 157.5, 22.5, 180.0)
RAIN_MM_PER_COUNT = 0.254            # one bucket tip is 0.01 inch


def invert(data: bytes) -> bytes:
    """Flip every bit: for a slicer that reports a short pulse as 1 (rtl_433's generic pulse-width slicer does)."""
    return bytes(b ^ 0xFF for b in data)


def event_bytes(data: bytes) -> bytes:
    """The message without its repeat counter and checksum: the same for all three copies of one transmission."""
    return bytes([data[0] & 0xCF]) + bytes(data[1:7])


def _even_parity(byte: int) -> bool:
    return bin(byte).count("1") % 2 == 0


def decode(data: bytes) -> dict:
    """Return a dict describing the message. Always has 'kind' and 'summary'."""
    if len(data) != LENGTH:
        return {"kind": "raw", "summary": "Not an AcuRite 5-in-1 message"}
    if sum(data[:7]) & 0xFF != data[7] or not any(data):
        return {"kind": "acurite_bad", "summary": "AcuRite message, checksum failed"}
    if not all(_even_parity(b) for b in data[2:7]):
        return {"kind": "acurite_bad", "summary": "AcuRite message, parity failed"}
    channel = CHANNELS.get(data[0] >> 6, "?")
    device = f"{(data[0] & 0x0F) << 8 | data[1]:04x}"
    message_type = data[2] & 0x3F
    out = {"kind": "unknown", "device": device, "channel": channel, "sequence": data[0] >> 4 & 0x03,
           "message_type": message_type, "summary": f"AcuRite {device} · message type {message_type:02x}"}
    if message_type not in (WIND_RAIN, WIND_CLIMATE):
        return out
    wind_raw = (data[3] & 0x1F) << 3 | (data[4] & 0x70) >> 4
    wind_kmh = wind_raw * 0.8278 + 1.0 if wind_raw else 0.0
    values: dict = {"battery_low": not data[2] & 0x40, "wind_speed_ms": round(wind_kmh / 3.6, 2)}
    if message_type == WIND_RAIN:
        values["wind_direction_deg"] = DIRECTIONS[data[4] & 0x0F]
        rain_counts = (data[5] & 0x7F) << 7 | data[6] & 0x7F
        values["rain_accumulation_mm"] = round(rain_counts * RAIN_MM_PER_COUNT, 3)
        text = f"wind {wind_kmh:.1f} km/h from {values['wind_direction_deg']:g}° · rain counter {rain_counts}"
    else:
        temp_f = (((data[4] & 0x0F) << 7 | data[5] & 0x7F) - 400) / 10
        values["temperature"] = round((temp_f - 32) * 5 / 9, 2)
        values["humidity"] = data[6] & 0x7F
        text = f"wind {wind_kmh:.1f} km/h · {values['temperature']:.1f} °C · {values['humidity']} %"
    out.update(kind="weather", values=values, summary=f"AcuRite {device} ch {channel} · {text}")
    return out
