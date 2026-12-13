"""Lutron Caseta (Clear Connect Type A) packet decoder. Pure Python, no Home Assistant imports.

Input is the packet from the type byte onward with the CRC already checked and removed by the gateway:
22 bytes for a normal packet, 3 bytes for a short reply. Layouts: RadioHA/docs/LUTRON_CASETA.md.
"""
from __future__ import annotations

BUTTONS = {0x02: "on", 0x03: "favorite", 0x04: "off", 0x05: "raise", 0x06: "lower"}
SCENES = {0x20: "on", 0x21: "favorite", 0x22: "off"}
_REPORT = bytes.fromhex("0004001b01")


def decode(data: bytes) -> dict:
    """Return a dict describing the packet. Always has 'kind', 'type' and 'summary'."""
    out: dict = {"type": data[0] if data else 0, "kind": "unknown", "summary": "unknown"}
    n = len(data)
    if n == 3:
        level = data[2]
        out.update(kind="reply", counter=data[1], level=level, level_pct=round(level / 255 * 100),
                   summary=f"reply {round(level / 255 * 100)}%")
        return out
    if n < 20:
        return out
    typ, slot = data[0], data[1]
    out["slot"] = slot

    if typ & 0xFC == 0x88:                      # sent under a 4-byte factory ID (Pico, motion sensor)
        out["device"] = data[2:6].hex()
        # A device sends in slots that are a multiple of 6; the bridge and repeater relay in the next one or two.
        out["own"] = (slot & 0x7F) % 6 == 0
        if data[6] == 0x21 and data[8] == 0x04 and data[10] == 0x02:
            checkin = bool(data[11] & 0x20)
            occupied = data[12] == 0x03
            out.update(kind="motion", checkin=checkin, occupied=occupied,
                       summary=("check-in, " if checkin else "") + ("occupied" if occupied else "vacant"))
        elif data[6] == 0x21 and data[8] == 0x03:
            button = BUTTONS.get(data[10], f"button_{data[10]:02x}")
            action = "release" if data[11] == 0x01 else "press"
            out.update(kind="pico", button=button, action=action, summary=f"{button} {action}")
        else:
            out.update(kind="device_unknown", summary="unrecognised device packet")
        return out

    if typ & 0xFC == 0x80:                      # network header: <flags> <network x2> <addr>
        flags, addr = data[2], data[5]
        out.update(flags=flags, network=data[3:5].hex(), addr=f"{addr:02x}")
        if data[6:11] == _REPORT:
            level = data[11]
            pct = min(100, round(level / 0xFE * 100))
            out.update(kind="level_report", level=level, level_pct=pct, own=flags == 0x80,
                       summary=f"level {pct}%")
        elif data[6] == 0x21 and data[7] == 0x0E and data[13:16] == b"\xfe\x40\x02":
            level16 = int.from_bytes(data[16:18], "big")
            pct = min(100.0, round(level16 / 0xFEFF * 100, 1))
            # A device answers with a short reply whose level byte is this level rounded to 8 bits.
            out.update(kind="set_level", target=data[9:13].hex(), level_pct=pct, fade=data[19],
                       reply_level=min(0xFF, round(level16 / 257)),
                       summary=f"set {data[9:13].hex()} to {pct:g}%")
        elif data[6] == 0x21 and data[7] == 0x0B:
            preset = int.from_bytes(data[11:13], "big")
            scene = SCENES.get(data[16], f"{data[16]:02x}")
            out.update(kind="broadcast", preset=preset, scene=scene, summary=f"preset {preset:04x} ({scene})")
            if data[13:16] == b"\x00\x40\x00" and data[16] in SCENES and any(data[9:13]):
                pico = data[9:13].hex()
                out.update(pico=pico, summary=f"Pico group {pico} ({scene})")
        else:
            out.update(kind="bridge_unknown", summary="unrecognised bridge packet")
        return out
    return out
