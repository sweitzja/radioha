"""FSK packets from a generic gateway. Pure Python, no Home Assistant imports.

A generic gateway in fsk mode knows no device. RadioHA sends it radio settings (bit rate, deviation, filter, the marker
to lock onto, how many bytes to take after it) and gets those bytes back as they came off the air, tagged with the
profile id it was given. Here each profile says what the radio needs and how to turn the bytes into messages for its
decoder, so duplicates from several gateways merge on the message, not on the noise around it.
"""
from __future__ import annotations

from typing import Callable

PROTOCOL = "fsk"          # what a gateway calls bytes taken after a marker


def _bits(payload: bytes) -> str:
    return "".join(f"{byte:08b}" for byte in payload)


def serial_bytes(payload: bytes | str) -> list[int]:
    """Bytes sent the way a serial port sends them: a 0 start bit, eight data bits least significant first, a 1 stop
    bit. Takes bytes or a string of bits, reads from the first bit and stops at the first byte whose start or stop bit
    is wrong."""
    bits = payload if isinstance(payload, str) else _bits(payload)
    out = []
    for at in range(0, len(bits) - 9, 10):
        if bits[at] != "0" or bits[at + 9] != "1":
            break
        out.append(int(bits[at + 8:at:-1], 2))
    return out


def crc16_ca0f(data: bytes) -> int:
    """CRC-16, polynomial 0xCA0F, start 0, non-augmented (Lutron Clear Connect Type A)."""
    crc = 0
    for byte in data:
        for bit in range(7, -1, -1):
            top = crc & 0x8000
            crc = (crc << 1 | (byte >> bit & 1)) & 0xFFFF
            if top:
                crc ^= 0xCA0F
    return crc


LUTRON_MARKER = "1111110011110111"     # FA DE as serial bytes, the marker the gateway locks onto (fc f7)


def _lutron_packet(bits: str) -> bytes | None:
    """The Lutron packet at the start of these bits, without its checksum. The same rule the CC1101 gateway applies in
    its firmware: 5 bytes if type & 0xC0 == 0, otherwise 24 (53-byte pairing packets are not decoded)."""
    found = serial_bytes(bits[:240])
    if len(found) < 5:
        return None
    length = 5 if found[0] & 0xC0 == 0 else 53 if found[0] & 0xE0 == 0xA0 else 24
    if length > len(found) or length == 53:
        return None
    packet = bytes(found[:length])
    if crc16_ca0f(packet[:-2]) != int.from_bytes(packet[-2:], "big"):
        return None
    return packet[:-2]


def lutron_messages(payload: bytes) -> list[bytes]:
    """Every Lutron packet in the bytes a gateway took after the marker. The first starts at the first bit. The
    gateway keeps taking bytes after it, so a packet from another sender that follows closely (a repeater's copy
    0.2 ms after a dimmer's reply) is in the same bytes, at whatever bit its own marker falls on: look for the marker
    at every bit and take what follows it. The checksum rejects a marker found in noise."""
    bits = _bits(payload)
    out, at = [], 0
    while at is not None and at < len(bits) - 50:
        packet = _lutron_packet(bits[at:])
        if packet is not None:
            out.append(packet)
            at += (len(packet) + 2) * 10
        found = bits.find(LUTRON_MARKER, at)
        at = found + len(LUTRON_MARKER) if found >= 0 else None
    return out


# What the radio needs, and how its bytes become messages. "protocol" is the RadioHA decoder the messages go to.
PROFILES: dict[str, dict] = {
    "lutron_caseta": {"protocol": "lutron_caseta", "frequency": 433.6028, "bitrate": 62500, "deviation": 41260,
                      "bandwidth": 100000, "marker": "fcf7", "bytes": 64, "messages": lutron_messages},
}
RADIO_FIELDS = ("bitrate", "deviation", "bandwidth", "marker", "bytes")


def settings(profile_id: str) -> str:
    """The line a gateway's Radio Settings entity takes for this profile."""
    profile = PROFILES[profile_id]
    return " ".join([f"id={profile_id}"] + [f"{field}={profile[field]}" for field in RADIO_FIELDS if field in profile])


def profile_of(settings_text: str | None) -> str | None:
    """The profile id in a gateway's Radio Settings, if it is one RadioHA knows."""
    for part in (settings_text or "").split():
        name, _, value = part.partition("=")
        if name == "id":
            return value if value in PROFILES else None
    return None


def messages(profile_id: str | None, payload: bytes) -> list[tuple[str, bytes]]:
    """(protocol, message) for everything the profile finds in the bytes a gateway forwarded."""
    profile = PROFILES.get(profile_id or "")
    if profile is None:
        return []
    framer: Callable[[bytes], list[bytes]] = profile["messages"]
    return [(profile["protocol"], message) for message in framer(payload)]


def describe(data: bytes) -> dict:
    """Bytes no profile made a message of, kept as a raw packet."""
    return {"kind": "raw", "summary": f"FSK payload, {len(data)} bytes, no valid message"}
