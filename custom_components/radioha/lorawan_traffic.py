"""Everything the LoRaWAN gateways heard and sent, in one place.

Keeps the most recent packets with their headers taken apart, and per-minute totals for a day. Frames from devices
that are not RadioHA's are kept too: they use the same air. Nothing here is saved; it starts empty with Home Assistant.
"""
from __future__ import annotations

import math
import re
import time
from collections import deque

PACKETS = 1000            # packets remembered
MINUTES = 24 * 60         # minutes of totals remembered
_SAME_AIR_S = 1.5         # the same bytes again within this long are another gateway's copy
LINK_RATE = "ESPNOW"

_TYPES = ("Join request", "Join accept", "Unconfirmed uplink", "Unconfirmed downlink", "Confirmed uplink",
          "Confirmed downlink", "Rejoin request", "Proprietary")
# MAC commands: name of the request, bytes when a device sends it, bytes when the network sends it.
_MAC = {0x02: ("LinkCheck", 0, 2), 0x03: ("LinkADR", 1, 4), 0x04: ("DutyCycle", 0, 1), 0x05: ("RXParamSetup", 1, 4),
        0x06: ("DevStatus", 2, 0), 0x07: ("NewChannel", 1, 5), 0x08: ("RXTimingSetup", 0, 1),
        0x09: ("TxParamSetup", 0, 1), 0x0A: ("DlChannel", 1, 4), 0x0D: ("DeviceTime", 0, 5)}
_FROM_DEVICE = {0x02: "Req", 0x0D: "Req"}     # the two commands a device starts; it answers all the others
_RATE = re.compile(r"^SF(\d+)BW(\d+)$")


def airtime_ms(size: int, data_rate: str | None, *, crc: bool = True) -> float:
    """Time on air of a LoRa packet with an explicit header, coding rate 4/5 and an eight-symbol preamble."""
    if data_rate == LINK_RATE:
        return round((192 + 8 * (size + 39)) / 1000, 2)       # 802.11 long preamble and an action frame at 1 Mbit/s
    match = _RATE.match(data_rate or "")
    if match is None:
        return 0.0
    sf, bandwidth = int(match[1]), int(match[2]) * 1000
    symbol = (1 << sf) / bandwidth * 1000
    low_rate = 1 if symbol >= 16 else 0
    symbols = 8 + max(math.ceil((8 * size - 4 * sf + 28 + (16 if crc else 0)) / (4 * (sf - 2 * low_rate))) * 5, 0)
    return round((12.25 + symbols) * symbol, 1)


def mac_commands(options: bytes, uplink: bool) -> list[dict]:
    """The MAC commands in a frame's options, by name. Stops at one it does not know, since its length is unknown."""
    found, at = [], 0
    while at < len(options):
        cid = options[at]
        known = _MAC.get(cid)
        if known is None:
            found.append({"name": f"Unknown 0x{cid:02X}", "data": options[at + 1:].hex()})
            break
        name, up_size, down_size = known
        size = up_size if uplink else down_size
        suffix = _FROM_DEVICE.get(cid, "Ans") if uplink else ("Ans" if cid in _FROM_DEVICE else "Req")
        found.append({"name": name + suffix, "data": options[at + 1:at + 1 + size].hex()})
        at += 1 + size
    return found


def parse(payload: bytes, uplink: bool | None = None) -> dict:
    """Take a LoRaWAN frame apart as far as it can be read without keys."""
    if not payload:
        return {"type": "Empty"}
    kind = payload[0] >> 5
    frame: dict = {"type": _TYPES[kind], "mhdr": f"{payload[0]:02X}"}
    if kind == 0 and len(payload) == 23:
        frame.update(join_eui=payload[1:9][::-1].hex().upper(), dev_eui=payload[9:17][::-1].hex().upper(),
                     dev_nonce=int.from_bytes(payload[17:19], "little"), mic=payload[19:].hex())
    elif kind == 1:
        frame["encrypted"] = len(payload) - 1
    elif kind in (2, 3, 4, 5) and len(payload) >= 12:
        up = kind in (2, 4)
        control = payload[5]
        options_size = control & 15
        body = payload[8 + options_size:-4]
        frame.update(dev_addr=payload[1:5][::-1].hex().upper(), fcnt=int.from_bytes(payload[6:8], "little"),
                     adr=bool(control & 0x80), ack=bool(control & 0x20), mic=payload[-4:].hex())
        if up:
            frame["adr_ack_req"] = bool(control & 0x40)
            frame["class_b"] = bool(control & 0x10)
        else:
            frame["pending"] = bool(control & 0x10)
        if options_size:
            frame["mac"] = mac_commands(payload[8:8 + options_size], up)
        if body:
            frame["fport"] = body[0]
            frame["frm_payload"] = body[1:].hex()       # still encrypted
    return frame


class Traffic:
    """The packet log and the per-minute totals."""

    def __init__(self) -> None:
        self.packets: deque[dict] = deque(maxlen=PACKETS)
        self._minutes: dict[int, dict] = {}
        self._recent: dict[bytes, dict] = {}
        self._next_id = 1

    def _count(self, at: float, direction: str, packet: dict) -> None:
        minute = int(at // 60)
        bucket = self._minutes.get(minute)
        if bucket is None:
            bucket = self._minutes[minute] = {"up": {}, "down": {}, "ch": {}, "dev": {}, "snr": {}, "rssi": {}}
            for old in [m for m in self._minutes if m <= minute - MINUTES]:
                del self._minutes[old]
        air = packet["airtime_ms"]
        who = packet["frame"].get("dev_addr") or packet["frame"].get("dev_eui")
        places = [(bucket[direction], packet.get("data_rate") or "?")]
        if direction == "up":
            if packet.get("frequency_hz"):
                places.append((bucket["ch"], str(packet["frequency_hz"])))
            if who:
                places.append((bucket["dev"], who))
        for group, name in places:
            total = group.setdefault(name, [0, 0.0])
            total[0] += 1
            total[1] = round(total[1] + air, 1)

    def _add(self, at: float, direction: str, payload: bytes, data_rate: str | None, frequency_hz: int | None,
             crc: bool) -> dict:
        packet = {"id": self._next_id, "at": at, "dir": direction, "size": len(payload), "data": payload.hex(),
                  "data_rate": data_rate, "frequency_hz": frequency_hz or None,
                  "airtime_ms": airtime_ms(len(payload), data_rate, crc=crc),
                  "frame": parse(payload, direction == "up"), "gateways": []}
        self._next_id += 1
        self.packets.append(packet)
        self._count(at, direction, packet)
        return packet

    def uplink(self, gateway: str, payload: bytes, *, rssi: int | None, snr: float | None, data_rate: str | None,
               frequency_hz: int | None, at: float | None = None) -> dict:
        """A gateway heard a frame. A copy of one already logged adds that gateway to it."""
        at = time.time() if at is None else at
        for known in [key for key, seen in self._recent.items() if at - seen["at"] > _SAME_AIR_S * 4]:
            del self._recent[known]
        packet = self._recent.get(payload)
        if packet is None or at - packet["at"] > _SAME_AIR_S:
            packet = self._recent[payload] = self._add(at, "up", payload, data_rate, frequency_hz, True)
        if not any(seen["gateway"] == gateway for seen in packet["gateways"]):
            packet["gateways"].append({"gateway": gateway, "rssi": rssi, "snr": snr})
            if data_rate != LINK_RATE:
                # Signal histograms count every LoRa reception, one for each gateway that heard the packet.
                bucket = self._minutes.get(int(packet["at"] // 60))
                for name, value in (("snr", snr), ("rssi", rssi)):
                    if bucket is not None and value is not None:
                        level = str(round(value))
                        bucket[name][level] = bucket[name].get(level, 0) + 1
            packet["gateways"].sort(key=lambda seen: seen["rssi"] if seen["rssi"] is not None else -999, reverse=True)
        return packet

    def downlink(self, gateway: str, payload: bytes, *, data_rate: str | None, frequency_hz: int | None,
                 result: str, power: int | None = None, at: float | None = None) -> dict:
        """A frame was handed to a gateway to send; result is the gateway's answer ("NONE" means it accepted)."""
        packet = self._add(time.time() if at is None else at, "down", payload, data_rate, frequency_hz, False)
        packet["gateways"].append({"gateway": gateway})
        packet["result"] = result
        if power is not None:
            packet["power"] = power
        return packet

    def view(self, span_s: int = 3600, limit: int = 300, now: float | None = None) -> dict:
        """Totals for each minute of the span, the load per channel and per device over it, and the newest packets."""
        now = time.time() if now is None else now
        first = int((now - span_s) // 60) + 1
        series, channels, devices, snr, rssi = [], {}, {}, {}, {}
        for minute in sorted(self._minutes):
            if minute < first:
                continue
            bucket = self._minutes[minute]
            series.append([minute * 60, bucket["up"], bucket["down"]])
            for source, total in ((bucket["ch"], channels), (bucket["dev"], devices)):
                for name, (count, air) in source.items():
                    entry = total.setdefault(name, [0, 0.0])
                    entry[0] += count
                    entry[1] = round(entry[1] + air, 1)
            for source, total in ((bucket["snr"], snr), (bucket["rssi"], rssi)):
                for level, count in source.items():
                    total[level] = total.get(level, 0) + count
        packets = list(self.packets)[-limit:] if limit > 0 else []
        return {"now": now, "span": span_s, "series": series, "channels": channels, "devices": devices,
                "snr": snr, "rssi": rssi,
                "packets": packets[::-1], "remembered": len(self.packets)}
