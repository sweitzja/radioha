"""On/off-keyed sensors: turn a gateway's raw pulse train into messages. Pure Python, no Home Assistant imports.

A generic 433 MHz gateway demodulates the carrier and forwards how long it was on and off, nothing more. Here each
known radio profile (pulse timings and message length) is tried on the train; what a profile slices out goes to that
profile's decoder as ordinary bytes, so duplicates from several gateways merge on those bytes.
"""
from __future__ import annotations

from . import acurite

PROTOCOL = "ook"          # what a gateway calls a raw pulse train
MIN_EDGES = 40

# Pulse-width profiles: a long pulse is a 1, a short pulse a 0, a message starts after `min_sync` sync pulses.
PROFILES = [
    {"protocol": acurite.PROTOCOL, "short_us": 220, "long_us": 408, "sync_us": 620, "min_sync": 2,
     "bits": 8 * acurite.LENGTH},
]


def parse_edges(hex_data: str) -> list[int]:
    """Gateway format: four hex digits per stretch, bits 0-14 microseconds, bit 15 set while the carrier is on.
    Returns microseconds, positive for carrier on and negative for off."""
    hex_data = hex_data.replace(" ", "")
    if len(hex_data) % 4:
        raise ValueError("pulse data is not a whole number of edges")
    out = []
    for i in range(0, len(hex_data), 4):
        value = int(hex_data[i:i + 4], 16)
        out.append((value & 0x7FFF) if value & 0x8000 else -(value & 0x7FFF))
    return out


def format_edges(timings: list[int]) -> str:
    return "".join(f"{(min(abs(t), 0x7FFF) | (0x8000 if t > 0 else 0)):04x}" for t in timings)


def slice_pwm(timings: list[int], profile: dict) -> list[bytes]:
    """Every complete message the profile finds in the train."""
    short, long, sync, bits = profile["short_us"], profile["long_us"], profile["sync_us"], profile["bits"]
    zero_min, one_min = short // 2, (short + long) // 2
    sync_min, sync_max = (long + sync) // 2, sync + sync // 3
    out: list[bytes] = []
    syncs = count = value = 0
    in_message = False
    for t in timings:
        if t < 0:
            if -t > 2 * sync:                 # silence far longer than a bit ends whatever was being collected
                syncs = count = value = 0
                in_message = False
            continue
        if sync_min <= t <= sync_max:
            if in_message:
                syncs = count = value = 0
                in_message = False
            syncs += 1
            continue
        if t < zero_min or t > sync_max or syncs < profile["min_sync"]:
            syncs = count = value = 0
            in_message = False
            continue
        in_message = True
        value = value << 1 | (t >= one_min)
        count += 1
        if count == bits:
            out.append(value.to_bytes(bits // 8, "big"))
            syncs = count = value = 0
            in_message = False
    return out


def messages(timings: list[int]) -> list[tuple[str, bytes]]:
    """(protocol, message) for everything any profile slices out of the train, in order of profile."""
    found = []
    for profile in PROFILES:
        found.extend((profile["protocol"], data) for data in slice_pwm(timings, profile))
    return found


def describe(data: bytes) -> dict:
    """A train no profile matched, kept as a raw packet."""
    return {"kind": "raw", "summary": f"On/off-keyed burst, {len(data) // 2} edges, no decoder matched"}
