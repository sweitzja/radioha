"""ESPHome sensor catalogs and reports carried as LoRaWAN application payloads.

A node running the `radioha_lorawan` ESPHome component sends its sensor catalog on port 201 and its readings on
port 202. A report names its catalog by fingerprint; when RadioHA does not hold that one, it asks for it on port 201.
The bodies are the same as the `esphome_radio` protocol's; LoRaWAN supplies the join, the encryption and the replay
protection. Each payload is one fragment: index, count, then up to 180 bytes.
"""
from __future__ import annotations

from hashlib import sha256

from . import esphome_radio

CATALOG_PORT = 201
REPORT_PORT = 202
PORTS = (CATALOG_PORT, REPORT_PORT)
LIST_REQUEST = b"\x01"      # sent to the node on CATALOG_PORT: send the catalog again, and the report it belongs to
_ASSEMBLY_TIMEOUT = 60
_MAX_FRAGMENTS = 100


class Assembler:
    def __init__(self) -> None:
        self._parts: dict[tuple[str, int], tuple[float, int, dict[int, bytes]]] = {}

    def accept(self, dev_eui: str, port: int, payload: bytes, now: float) -> bytes | None:
        """Take one fragment; return the whole message once every fragment has arrived."""
        if len(payload) < 3:
            return None
        index, count = payload[0], payload[1]
        if not index < count <= _MAX_FRAGMENTS:
            return None
        slot = (dev_eui, port)
        started, expected, chunks = self._parts.get(slot, (now, count, {}))
        if index == 0 or expected != count or now - started > _ASSEMBLY_TIMEOUT:
            started, chunks = now, {}
        chunks[index] = payload[2:]
        if len(chunks) < count:
            self._parts[slot] = (started, count, chunks)
            return None
        self._parts.pop(slot, None)
        return b"".join(chunks[i] for i in range(count))


def list_unknown(port: int, payload: bytes, schema: str | None) -> bool:
    """Whether a report's first fragment belongs to another catalog than the one held (its fingerprint, or None)."""
    return port == REPORT_PORT and len(payload) >= 6 and payload[0] == 0 and payload[2:6].hex() != schema


def apply(dev: dict, port: int, message: bytes, now: float) -> tuple[bool, str]:
    """Update a device from a whole message. Returns (the catalog changed, a summary); raises ValueError."""
    if port == CATALOG_PORT:
        name, interval, sensors = esphome_radio.decode_setup(message)
        schema = sha256(message).digest()[:4].hex()
        changed = schema != dev.get("esphome_schema")
        dev.update(esphome_name=name, esphome_schema=schema, esphome_sensors=sensors)
        dev["state"]["report_interval_s"] = interval
        if changed:
            dev.pop("esphome_report_at", None)
            dev["state"].pop("readings", None)
        return changed, f"ESPHome catalog · {len(sensors)} sensors"
    if message[:4].hex() != dev.get("esphome_schema"):
        raise ValueError("Waiting for this node's sensor catalog.")
    readings = esphome_radio.decode_report(message[4:], dev["esphome_sensors"])
    dev["state"]["readings"] = readings
    dev["esphome_report_at"] = now
    return False, f"ESPHome report · {sum(value is not None for value in readings.values())} readings"
