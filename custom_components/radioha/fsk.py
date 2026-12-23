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


def crc32_bzip2(data: bytes) -> int:
    """CRC-32/BZIP2 (WirelessTag): polynomial 0x04C11DB7, most significant bit first, start and final XOR all ones."""
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte << 24
        for _ in range(8):
            crc = (crc << 1 ^ 0x04C11DB7 if crc & 0x80000000 else crc << 1) & 0xFFFFFFFF
    return crc ^ 0xFFFFFFFF


def wirelesstag_messages(payload: bytes) -> list[bytes]:
    """The WirelessTag frame at the start of the bytes after the network's sync word, without its checksum. A frame
    has no length the radio could use: its end is the first length (3 bytes or more) whose next four bytes are its
    CRC-32. A run of FF bytes also passes that test and is not a frame."""
    crc = 0xFFFFFFFF
    for length in range(1, len(payload) - 3):
        crc ^= payload[length - 1] << 24
        for _ in range(8):
            crc = (crc << 1 ^ 0x04C11DB7 if crc & 0x80000000 else crc << 1) & 0xFFFFFFFF
        if length >= 3 and crc ^ 0xFFFFFFFF == int.from_bytes(payload[length:length + 4], "big"):
            return [] if all(byte == 0xFF for byte in payload[:length + 4]) else [payload[:length]]
    return []


# What the radio needs, and how its bytes become messages. "protocol" is the RadioHA decoder the messages go to.
# "detail" names a setting that differs between installations of the same system (a WirelessTag network's sync
# word); it travels in the id as "<profile>.<detail>" and is handed to the decoder as the network.
PROFILES: dict[str, dict] = {
    "lutron_caseta": {"protocol": "lutron_caseta", "frequency": 433.6028, "bitrate": 62500, "deviation": 41260,
                      "bandwidth": 100000, "marker": "fcf7", "bytes": 64, "messages": lutron_messages},
    # 2-FSK 9600 bit/s, deviation 3.2 kHz, a 58 kHz filter. Tags and hubs send alternating bits, then the network's two
    # sync bytes. 64 bytes after them hold the longest frame seen (a 53 ms capture).
    "wirelesstag": {"protocol": "wirelesstag", "frequency": 431.0125, "bitrate": 9600, "deviation": 3200,
                    "bandwidth": 29000, "marker": "2ad1", "bytes": 64, "messages": wirelesstag_messages,
                    "afc": 1, "detail": "marker", "track_offset": True},
}
RADIO_FIELDS = ("bitrate", "deviation", "bandwidth", "marker", "bytes", "afc")


def _split(profile_id: str | None) -> tuple[str, str | None]:
    base, _, detail = (profile_id or "").partition(".")
    return base, detail or None


def settings(profile_id: str, detail: str | None = None) -> str:
    """The line a gateway's Radio Settings entity takes for this profile. detail: for WirelessTag, the network's sync
    word as four hex digits."""
    profile = dict(PROFILES[profile_id])
    label = profile_id
    if detail and profile.get("detail") == "marker":
        detail = detail.replace(" ", "").lower()
        profile["marker"] = detail
        label = f"{profile_id}.{detail}"
    return " ".join([f"id={label}"] + [f"{field}={profile[field]}" for field in RADIO_FIELDS if field in profile])


def profile_of(settings_text: str | None) -> str | None:
    """The profile id in a gateway's Radio Settings, if it is one RadioHA knows."""
    for part in (settings_text or "").split():
        name, _, value = part.partition("=")
        if name == "id":
            base = _split(value)[0]
            return base if base in PROFILES else None
    return None


def detail_of(settings_text: str | None) -> str | None:
    """The installation detail in a gateway's Radio Settings (a WirelessTag network's sync word), if any."""
    for part in (settings_text or "").split():
        name, _, value = part.partition("=")
        if name == "id":
            return _split(value)[1]
    return None


def messages(profile_id: str | None, payload: bytes) -> list[tuple[str, bytes, str | None]]:
    """(protocol, message, network) for everything the profile finds in the bytes a gateway forwarded."""
    base, detail = _split(profile_id)
    profile = PROFILES.get(base)
    if profile is None:
        return []
    framer: Callable[[bytes], list[bytes]] = profile["messages"]
    return [(profile["protocol"], message, detail) for message in framer(payload)]


def describe(data: bytes) -> dict:
    """Bytes no profile made a message of, kept as a raw packet."""
    return {"kind": "raw", "summary": f"FSK payload, {len(data)} bytes, no valid message"}
