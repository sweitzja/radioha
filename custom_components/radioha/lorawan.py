"""Receive LoRaWAN frames from a Semtech UDP packet forwarder."""
from __future__ import annotations

import asyncio
import base64
import binascii
import json
import math
import time
from collections.abc import Callable, Collection
from dataclasses import dataclass
from secrets import token_bytes

PROTOCOL_VERSION = 2
PUSH_DATA, PUSH_ACK, PULL_DATA, PULL_ACK = 0, 1, 2, 4
PULL_RESP, TX_ACK = 3, 5
# A LoRaWAN frame a gateway carried over ESP-NOW: the "modu" and "datr" of its record, and the reception's data rate.
LINK_RATE = "ESPNOW"


@dataclass(frozen=True)
class Reception:
    payload: bytes
    frequency_hz: int
    rssi: int
    snr: float | None
    data_rate: str | None
    timestamp_us: int | None
    gps_time_ms: int | None
    source_ip: str | None = None


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return float(value) if math.isfinite(value) else None
    except OverflowError:
        return None


def _decode_push(body: bytes, source_ip: str) -> list[Reception]:
    try:
        message = json.loads(body)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return []
    records = message.get("rxpk") if isinstance(message, dict) else None
    if not isinstance(records, list):
        return []
    receptions = []
    for record in records:
        if not isinstance(record, dict) or record.get("modu") not in ("LORA", LINK_RATE) or record.get("stat") != 1:
            continue
        link = record["modu"] == LINK_RATE
        encoded = record.get("data")
        channel = record.get("chan")
        if link and (type(channel) is not int or not 1 <= channel <= 14):
            continue
        frequency = 2407 + 5 * channel if link else _number(record.get("freq"))
        rssi = _number(record.get("rssi"))
        if not isinstance(encoded, str) or len(encoded) > 340 or frequency is None or not (link or 100 <= frequency <= 1000):
            continue
        if rssi is None or not -200 <= rssi <= 30:
            continue
        try:
            payload = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            continue
        if not payload or len(payload) != record.get("size"):
            continue
        data_rate = record.get("datr")
        timestamp = record.get("tmst")
        gps_time = record.get("tmms")
        if link:
            # Answered at once through the gateway's Wi-Fi radio, so the concentrator's clock plays no part.
            receptions.append(Reception(payload, frequency * 1_000_000, round(rssi), None, LINK_RATE, 0, None, source_ip))
            continue
        receptions.append(Reception(
            payload=payload, frequency_hz=round(frequency * 1e6), rssi=round(rssi),
            snr=_number(record.get("lsnr")),
            data_rate=data_rate if isinstance(data_rate, str) and len(data_rate) <= 16 and data_rate != LINK_RATE else None,
            timestamp_us=timestamp if type(timestamp) is int and 0 <= timestamp <= 0xFFFFFFFF else None,
            gps_time_ms=gps_time if type(gps_time) is int and 0 <= gps_time <= 2**53 - 1 else None,
            source_ip=source_ip,
        ))
    return receptions


_STAT_FIELDS = ("rxnb", "rxok", "rxfw", "ackr", "dwnb", "txnb", "temp")


def _decode_stat(body: bytes) -> dict | None:
    """The gateway's own counters for the interval since its last report."""
    if b'"stat":{' not in body.replace(b" ", b""):
        return None
    try:
        stat = json.loads(body).get("stat")
    except (UnicodeDecodeError, ValueError, RecursionError, AttributeError):
        return None
    if not isinstance(stat, dict):
        return None
    values = {name: _number(stat.get(name)) for name in _STAT_FIELDS}
    return {name: value for name, value in values.items() if value is not None and -100 <= value <= 1e9}


class PacketForwarder(asyncio.DatagramProtocol):
    """Acknowledge admitted gateway traffic and deliver validated RF receptions."""

    def __init__(
        self, gateway_euis: Collection[str], on_contact: Callable[[str], None],
        on_reception: Callable[[str, Reception], None],
        on_stat: Callable[[str, dict], None] | None = None,
        on_unknown: Callable[[str, str], None] | None = None,
    ) -> None:
        self.gateway_euis = frozenset(gateway_euis)
        self.on_unknown = on_unknown     # (EUI, address) of a gateway that is not admitted; it gets no answer
        self.on_contact = on_contact
        self.on_reception = on_reception
        self.on_stat = on_stat
        self.transport: asyncio.DatagramTransport | None = None
        self._pull: dict[str, tuple[tuple[str, int], float]] = {}
        self._tx: dict[tuple[str, bytes], tuple[tuple[str, int], asyncio.Future[str]]] = {}

    def set_gateways(self, gateway_euis: Collection[str]) -> None:
        """Admit exactly these gateways from now on."""
        self.gateway_euis = frozenset(gateway_euis)
        for eui in [eui for eui in self._pull if eui not in self.gateway_euis]:
            del self._pull[eui]

    def connection_made(self, transport: asyncio.DatagramTransport) -> None:
        self.transport = transport

    def connection_lost(self, exc: Exception | None) -> None:
        self.transport = None
        self._pull.clear()
        for _, result in self._tx.values():
            if not result.done():
                result.set_result("GATEWAY_UNAVAILABLE")

    async def async_transmit(self, eui: str, source_ip: str | None, packet: dict) -> str:
        """Queue a timestamped downlink and report the gateway's TX_ACK."""
        return await self._async_send(eui, source_ip, packet)

    async def async_transmit_link(self, eui: str, payload: bytes) -> str:
        """Send a LoRaWAN frame at once through the gateway's ESP-NOW radio."""
        return await self._async_send(eui, None, {
            "imme": True, "modu": LINK_RATE, "size": len(payload), "data": base64.b64encode(payload).decode()})

    async def _async_send(self, eui: str, source_ip: str | None, packet: dict) -> str:
        route = self._pull.get(eui)
        if self.transport is None or route is None or time.monotonic() - route[1] > 60:
            return "GATEWAY_UNAVAILABLE"
        addr = route[0]
        if packet.get("modu") != LINK_RATE and source_ip != addr[0]:
            return "GATEWAY_UNAVAILABLE"
        token = token_bytes(2)
        while (eui, token) in self._tx:
            token = token_bytes(2)
        key = (eui, token)
        result = asyncio.get_running_loop().create_future()
        self._tx[key] = (addr, result)
        try:
            body = json.dumps({"txpk": packet}, separators=(",", ":")).encode()
            self.transport.sendto(bytes([PROTOCOL_VERSION]) + token + bytes([PULL_RESP]) + body, addr)
            return await asyncio.wait_for(result, timeout=0.6)
        except TimeoutError:
            return "NO_TX_ACK"
        except OSError:
            return "GATEWAY_UNAVAILABLE"
        finally:
            self._tx.pop(key, None)

    def _tx_ack(self, eui: str, token: bytes, addr: tuple[str, int], body: bytes) -> None:
        entry = self._tx.get((eui, token))
        if entry is None or entry[0] != addr or entry[1].done():
            return
        status = "NONE"
        if body:
            try:
                ack = json.loads(body)["txpk_ack"]
                status = ack.get("error", "NONE")
                if not isinstance(status, str) or len(status) > 40:
                    return
            except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
                return
        entry[1].set_result(status)

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        if self.transport is None or not 12 <= len(data) <= 65507 or data[0] != PROTOCOL_VERSION:
            return
        eui = data[4:12].hex()
        command = data[3]
        if eui not in self.gateway_euis:
            if self.on_unknown is not None and command in (PUSH_DATA, PULL_DATA):
                self.on_unknown(eui, addr[0])
            return
        if command == PULL_DATA and len(data) == 12:
            self._pull[eui] = (addr, time.monotonic())
            self.transport.sendto(data[:3] + bytes([PULL_ACK]), addr)
            self.on_contact(eui)
        elif command == PUSH_DATA and len(data) > 12:
            self.transport.sendto(data[:3] + bytes([PUSH_ACK]), addr)
            self.on_contact(eui)
            for reception in _decode_push(data[12:], addr[0]):
                self.on_reception(eui, reception)
            if self.on_stat is not None and (stat := _decode_stat(data[12:])) is not None:
                self.on_stat(eui, stat)
        elif command == TX_ACK:
            self._tx_ack(eui, data[1:3], addr, data[12:])


def describe(payload: bytes) -> dict:
    """Identify visible LoRaWAN headers without interpreting encrypted data."""
    message_type = payload[0] >> 5
    if payload[0] & 3:
        return {"kind": "raw", "summary": "LoRaWAN radio packet"}
    if message_type == 0 and len(payload) == 23:
        return {"kind": "join_request", "summary": f"LoRaWAN join request · DevEUI {payload[9:17][::-1].hex().upper()}"}
    if message_type in (2, 4) and len(payload) >= 12:
        address = payload[1:5][::-1].hex().upper()
        counter = int.from_bytes(payload[6:8], "little")
        mode = "confirmed" if message_type == 4 else "unconfirmed"
        return {"kind": "uplink", "summary": f"LoRaWAN {mode} uplink · DevAddr {address} · FCnt16 {counter}"}
    return {"kind": "raw", "summary": "LoRaWAN radio packet"}
