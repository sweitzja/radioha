"""Authenticated ESPHome sensor catalogs and scheduled snapshots over packet radios."""
from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
from hmac import compare_digest, digest
import math
from struct import Struct

PROTOCOL = "esphome_radio"
SETUP = 0x11
REPORT = 0x12
NUMERIC, BINARY, TEXT = range(3)
HEADER = Struct(">2sB6sII4sBB")
UINT = Struct(">I")
FLOAT = Struct(">f")
TAG_SIZE = 12
CHUNK_SIZE = 80
MAX_CHUNKS = 224
MAX_SENSORS = 64
ASSEMBLY_TIMEOUT = 360


def is_frame(data: bytes) -> bool:
    return (HEADER.size + TAG_SIZE < len(data) <= HEADER.size + TAG_SIZE + CHUNK_SIZE
            and data[:2] == b"RH" and data[2] in (SETUP, REPORT))


class Reader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.offset = 0

    def take(self, size: int) -> bytes:
        end = self.offset + size
        if end > len(self.data):
            raise ValueError("Truncated ESPHome radio message")
        value = self.data[self.offset:end]
        self.offset = end
        return value

    def byte(self) -> int:
        return self.take(1)[0]

    def string(self, limit: int) -> str:
        size = self.byte()
        if size > limit:
            raise ValueError("ESPHome radio field exceeds its limit")
        return self.take(size).decode("utf-8")

    def finish(self) -> None:
        if self.offset != len(self.data):
            raise ValueError("Extra bytes in ESPHome radio message")


def decode_setup(body: bytes) -> tuple[str, int, dict]:
    reader = Reader(body)
    interval = UINT.unpack(reader.take(4))[0]
    name, count = reader.string(120), reader.byte()
    if not name or not 10 <= interval <= 86400 or not 1 <= count <= MAX_SENSORS:
        raise ValueError("Invalid ESPHome node catalog")
    sensors = {}
    for _ in range(count):
        kind = reader.byte()
        key = f"{kind}_{reader.take(8).hex()}"
        decimals, state_class, category = reader.take(3)
        name_field, unit, device_class = reader.string(120), reader.string(47), reader.string(47)
        if (kind not in (NUMERIC, BINARY, TEXT) or key in sensors or not name_field
                or decimals > 16 or state_class > 4 or category > 2):
            raise ValueError("Invalid ESPHome sensor descriptor")
        sensors[key] = {"kind": kind, "name": name_field, "unit": unit, "device_class": device_class,
                        "decimals": decimals, "state_class": state_class, "category": category}
    reader.finish()
    return name, interval, sensors


def decode_report(body: bytes, sensors: dict) -> dict:
    reader = Reader(body)
    mask = reader.take((len(sensors) + 7) // 8)
    if len(sensors) % 8 and mask[-1] >> (len(sensors) % 8):
        raise ValueError("Invalid ESPHome validity bitmap")
    readings = {}
    for i, key in enumerate(sorted(sensors)):
        sensor = sensors[key]
        if not mask[i // 8] & (1 << (i % 8)):
            readings[key] = None
        elif sensor["kind"] == NUMERIC:
            value = FLOAT.unpack(reader.take(4))[0]
            if not math.isfinite(value):
                raise ValueError("Invalid ESPHome numeric reading")
            readings[key] = value
        elif sensor["kind"] == BINARY:
            value = reader.byte()
            if value not in (0, 1):
                raise ValueError("Invalid ESPHome binary reading")
            readings[key] = bool(value)
        else:
            readings[key] = reader.string(255)
    reader.finish()
    return readings


@dataclass
class Assembly:
    message: tuple
    started: float
    chunks: dict[int, bytes] = field(default_factory=dict)


@dataclass
class Accepted:
    identity: str
    counter: tuple[int, int]
    schema: str
    catalog: tuple[str, int, dict] | None = None
    readings: dict | None = None


class Receiver:
    def __init__(self) -> None:
        self.keys: dict[str, bytes] = {}
        self.assemblies: dict[tuple[str, int], Assembly] = {}

    def accept(self, data: bytes, now: float, devices: dict) -> tuple[Accepted | None, bool | None, str]:
        if not is_frame(data):
            return None, False, "Invalid ESPHome radio frame."
        _, kind, mac, boot, sequence, schema, index, count = HEADER.unpack_from(data)
        identity = mac.hex()
        key = self.keys.get(identity)
        if key is None or not compare_digest(digest(key, data[:-TAG_SIZE], "sha256")[:TAG_SIZE], data[-TAG_SIZE:]):
            return None, False, "ESPHome node key is missing or authentication failed."
        counter = (boot, sequence)
        device = devices.get(f"{PROTOCOL}:{identity}", {})
        if not boot or not sequence or counter <= tuple(device.get("esphome_counter", (0, 0))):
            return None, False, "Duplicate or older ESPHome radio message."
        chunk = data[HEADER.size:-TAG_SIZE]
        if not 0 <= index < count <= MAX_CHUNKS or (index + 1 < count and len(chunk) != CHUNK_SIZE):
            return None, False, "Invalid ESPHome radio fragment."
        slot = (identity, kind)
        message = (*counter, schema, count)
        assembly = self.assemblies.get(slot)
        if assembly is None or now - assembly.started > ASSEMBLY_TIMEOUT or counter > assembly.message[:2]:
            assembly = self.assemblies[slot] = Assembly(message, now)
        if message != assembly.message:
            return None, None, "Waiting for matching ESPHome fragments."
        assembly.chunks.setdefault(index, chunk)
        if len(assembly.chunks) != count:
            return None, None, "Waiting for remaining ESPHome fragments."
        del self.assemblies[slot]
        body = b"".join(assembly.chunks[i] for i in range(count))
        result = Accepted(identity, counter, schema.hex())
        try:
            if kind == SETUP:
                if sha256(body).digest()[:4] != schema:
                    raise ValueError("ESPHome catalog revision does not match")
                result.catalog = decode_setup(body)
                return result, True, f"ESPHome setup · {len(result.catalog[2])} sensors"
            if result.schema != device.get("esphome_schema"):
                return None, None, "Waiting for this ESPHome node's sensor catalog."
            result.readings = decode_report(body, device["esphome_sensors"])
        except ValueError as err:
            return None, False, str(err)
        return result, True, f"ESPHome report · {sum(v is not None for v in result.readings.values())} readings"


def stale_after(device: dict) -> int:
    return max(120, 3 * device["state"].get("report_interval_s", 0))


def sensor_value(device: dict, key: str, now: float) -> float | bool | str | None:
    if now - device.get("esphome_report_at", 0) > stale_after(device):
        return None
    return device["state"].get("readings", {}).get(key)
