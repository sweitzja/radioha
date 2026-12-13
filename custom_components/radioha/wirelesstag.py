"""WirelessTag (Cao Gadgets) 433 MHz frame decoder. Pure Python, no Home Assistant imports.

Input is the frame after the sync word with the CRC-32 already checked and removed by the gateway.
Layouts and formulas: Wireless Tag project, docs/RADIO.md and docs/FRAME_FORMAT.md.

Tag reading on air:  <retry> 54 <type> <len+0x7a> <b11> <samples...> <slot> <crc8>
Hub command on air:  <length> <opcode> <slot> <args...>
"""
from __future__ import annotations

CLIMATE_TYPES = (0x69, 0x66, 0x6A, 0x6B)


def crc8_maxim(data: bytes) -> int:
    """CRC-8/MAXIM (Dallas 1-Wire), over the battery byte through the slot byte."""
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8C if crc & 1 else crc >> 1
    return crc


def _temp_c(raw: int) -> float:
    return round(-46.85 + 175.72 * raw / 65536, 2)


def _rh(raw: int) -> float:
    return round(max(0.0, min(100.0, -6 + 125 * raw / 65536)), 2)


def decode(data: bytes) -> dict:
    """Return a dict describing the frame. Always has 'kind', 'type' and 'summary'."""
    n = len(data)
    out: dict = {"type": data[0] if data else 0, "kind": "unknown", "summary": "unknown"}
    if n >= 7 and data[1] == 0x54 and data[3] == (n + 1 + 0x7A) & 0xFF:
        return _decode_tag(data, out)
    if n == 3 and data[0] == 0x13 and data[2] == 0x08:
        out.update(kind="hub_ack", slot=data[1], summary=f"hub ack to slot {data[1]}")
    elif n >= 3 and data[0] == n - 1:
        out.update(kind="hub_command", opcode=data[1], slot=data[2],
                   summary=f"hub command {data[1]:02x} to slot {data[2]}")
    elif n >= 2 and data[0] in (0x46, 0x27):
        out.update(kind="tag_reply", summary=f"tag reply {data[0]:02x} {data[1]:02x}")
    return out


def _decode_tag(data: bytes, out: dict) -> dict:
    rtype, b11, samples, slot = data[2], data[4], data[5:-2], data[-2]
    out.update(kind="tag", rtype=rtype, slot=slot, retry=data[0], values={})
    if crc8_maxim(data[4:-1]) != data[-1]:
        out.update(kind="tag_bad", summary=f"slot {slot}: inner checksum wrong")
        return out
    values: dict = out["values"]
    if rtype in CLIMATE_TYPES:
        stride = 6 if rtype == 0x66 else 4
        count = len(samples) // stride
        if count:
            last = samples[(count - 1) * stride:count * stride]        # samples are oldest first
            values["temperature"] = _temp_c(int.from_bytes(last[0:2], "little"))
            values["humidity"] = _rh(int.from_bytes(last[2:4], "little"))
            if stride == 6:
                lux_raw = int.from_bytes(last[4:6], "little")
                if lux_raw != 0xFFFF:                                   # ffff = no light sensor fitted
                    values["lux"] = round(lux_raw * 0.1046, 2)
            out["samples"] = count
        if rtype in (0x69, 0x66) and b11:
            values["battery_v"] = round(529 / b11, 2)
        out["summary"] = (f"slot {slot}: {values.get('temperature')} °C, {values.get('humidity')} %"
                          + (f" ({count} samples)" if count > 1 else "")) if count else f"slot {slot}: no sample"
    elif rtype == 0x6C:                                                 # PIR status: ff = motion, 00 = idle
        values["motion"] = b11 == 0xFF
        out["summary"] = f"slot {slot}: {'motion' if values['motion'] else 'no motion'}"
    elif rtype == 0x56:                                                 # leak event: wet-probe bitmask
        probes = bin(b11 & 0x0F).count("1")
        values["wet"] = probes > 0
        values["wet_probes"] = probes
        out["summary"] = f"slot {slot}: {'water on ' + str(probes) + ' probe(s)' if probes else 'dry'}"
    elif rtype == 0x8A and len(samples) >= 4:                           # leak sensor periodic record
        a = int.from_bytes(samples[0:2], "little")
        b = int.from_bytes(samples[2:4], "little")
        values["temperature"] = round(a / 320 - 50, 2)
        if b >= 256:
            values["battery_v"] = round(529 / (b / 256), 2)
        out["summary"] = f"slot {slot}: {values['temperature']} °C (leak sensor)"
    else:
        out["summary"] = f"slot {slot}: record type {rtype:02x}"
    return out
