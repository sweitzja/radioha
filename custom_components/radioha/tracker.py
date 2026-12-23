"""RadioHA state model: gateways, devices, signal by gateway, de-duplication. Pure Python, no Home Assistant imports."""
from __future__ import annotations

from collections import deque
from typing import Callable

from . import acurite, esphome_radio, fsk, lora, lorawan, makerfabs, ook, wirelesstag
from .const import KIND_LORAWAN, KIND_MAKERFABS_SOIL, KIND_SHADE, MAKERFABS_STALE_S
from .decoder import decode

DEDUP_AIR_S = 0.5      # same on-air packet (identical bytes) heard by another gateway
DEDUP_EVENT_S = 2.0    # Caseta: repeat copies of one logical event, counted from its first copy (a train lasts ~1 s)
SHADE_REPLY_S = 3.0    # Caseta: a shade answers a bridge command within about a second
DEDUP_WT_S = 20.0      # WirelessTag: a tag repeats an unacknowledged reading for several seconds
EWMA = 0.3

_PACKET_DECODERS = {"lutron_caseta": decode, "wirelesstag": wirelesstag.decode,
                    "makerfabs": makerfabs.decode, "lorawan": lorawan.describe, acurite.PROTOCOL: acurite.decode,
                    ook.PROTOCOL: ook.describe, fsk.PROTOCOL: fsk.describe, lora.PROTOCOL: lora.describe}


def describe_packet(protocol: str, data: bytes) -> dict:
    decoder = _PACKET_DECODERS.get(protocol)
    return decoder(data) if decoder else {"type": data[0], "kind": "raw", "summary": protocol}


def frame_decode(info: dict) -> dict:
    kind = info["kind"]
    if kind == "uplink":
        return {"ok": None, "message": "Checking the LoRaWAN session."}
    if kind == "join_request":
        return {"ok": True, "message": "LoRaWAN join request header decoded."}
    if kind == "tag_bad":
        return {"ok": False, "message": "WirelessTag packet checksum did not match."}
    if kind == "acurite_bad":
        return {"ok": False, "message": "AcuRite message checksum or parity did not match."}
    if kind in ("raw", "unknown", "device_unknown", "bridge_unknown") or (kind == "tag" and not info.get("values")):
        return {"ok": False, "message": "The radio decoder did not recognize this packet's contents."}
    return {"ok": True, "message": "Radio packet decoded."}


def packet_view(packet: dict) -> dict:
    """Expose the captured frame and outcome. Keep decrypted LoRaWAN bytes internal."""
    return {field: value for field, value in packet.items() if field != "_lorawan_application"}


ESPNOW_FLOOR_DBM = -95       # about where ESP-NOW stops
MAKERFABS_RATE = "SF9BW125"  # the stock Makerfabs soil sensor's fixed LoRa setting


def snr_floor(data_rate: str | None) -> float | None:
    """The lowest signal-to-noise ratio a LoRa receiver can still read at this data rate (SF7 -7.5 dB ... SF12 -20 dB)."""
    if not data_rate or not data_rate.startswith("SF"):
        return None
    try:
        sf = int(data_rate[2:data_rate.index("BW")] if "BW" in data_rate else data_rate[2:])
    except ValueError:
        return None
    return -7.5 - 2.5 * (sf - 7) if 6 <= sf <= 12 else None


def link_margin(rssi: int | None, snr: float | None, data_rate: str | None) -> float | None:
    """How far a reception was from being lost, in dB: SNR above the LoRa floor, or RSSI above the ESP-NOW floor."""
    if data_rate == "ESPNOW":
        return None if rssi is None else float(rssi - ESPNOW_FLOOR_DBM)
    floor = snr_floor(data_rate)
    if snr is None or floor is None:
        return None
    return round(snr - floor, 1)


class Tracker:
    """Collects packets from any number of gateways."""

    def __init__(self) -> None:
        self.gateways: dict[str, dict] = {}
        self.devices: dict[str, dict] = {}
        self.packets: deque[dict] = deque(maxlen=300)
        self._air: dict[str, dict] = {}          # hex -> packet record (recent)
        self._events: dict[tuple, float] = {}    # logical event key -> time of its first copy
        self.esphome_radio = esphome_radio.Receiver()
        self._seq = 0
        self._shade_command: tuple[str, float, int] | None = None   # (device key, time, expected reply level)
        self.pico_groups: dict[str, dict[str, dict]] = {}          # Pico key -> member key -> group assignment
        # Set by the Home Assistant side: is this 4-byte radio ID a shade? (Bridge commands look the same for dimmers.)
        self.is_shade: Callable[[str], bool] = lambda target: False
        # Also set there: the device key for a dimmer, switch or fan control with this radio ID, or None if unknown.
        self.light_key: Callable[[str], str | None] = lambda target: None
        # callbacks, set by the Home Assistant side
        self.on_new_device: Callable[[dict], None] = lambda d: None              # also when a device gains a capability
        self.on_device_event: Callable[[dict, dict], None] = lambda d, p: None   # first copy of a logical event
        self.on_change: Callable[[str, str], None] = lambda what, key: None      # ("device"|"gateway"|"packet", key)

    # ---- gateways -------------------------------------------------------------------------------------------------
    def register_gateway(self, name: str, ha_device_id: str | None = None) -> dict:
        """Register a gateway independently of its first RF packet."""
        gw = self.gateways.setdefault(name, {"key": name, "name": name, "ha_device_id": None, "radios": {},
                                             "packets": 0, "first_seen": 0, "last_seen": 0, "last_rssi": None})
        if ha_device_id:
            gw["ha_device_id"] = ha_device_id
        return gw

    def _gateway(self, name: str, now: float, radio: str, protocol: str, frequency, ha_device_id) -> dict:
        gw = self.register_gateway(name, ha_device_id)
        if not gw["first_seen"]:
            gw["first_seen"] = now
        rad = gw["radios"].setdefault(radio or "radio", {"protocol": protocol, "frequency": frequency,
                                                         "packets": 0, "last_seen": now})
        rad.update(protocol=protocol, frequency=frequency, last_seen=now)
        rad["packets"] += 1
        gw["packets"] += 1
        gw["last_seen"] = now
        return gw

    # ---- devices --------------------------------------------------------------------------------------------------
    def _device(self, key: str, kind: str, now: float, protocol: str = "lutron_caseta") -> tuple[dict, bool]:
        dev = self.devices.get(key)
        new = dev is None
        if new:
            dev = self.devices[key] = {"key": key, "kind": kind, "protocol": protocol, "name": None,
                                       "area": None, "ha_device_id": None, "first_seen": now, "last_seen": now,
                                       "packets": 0, "events": 0, "state": {}, "signal": {}}
        elif dev["kind"] != kind and (dev["kind"] in ("unknown", "device_unknown", "wt_tag")
                                      or (dev["kind"] == "wt_climate" and kind in ("wt_pir", "wt_leak"))):
            if kind not in ("unknown", "device_unknown", "wt_tag"):
                dev["kind"] = kind
                new = True                # kind now known: let the entity platforms look at it again
        if not dev.get("first_seen"):
            dev["first_seen"] = now
        return dev, new

    @staticmethod
    def _signal(dev: dict, gw: str, rssi: int, now: float, relayed: bool) -> None:
        sig = dev["signal"].setdefault(gw, {"rssi": None, "avg": None, "last": None, "count": 0,
                                            "relay_rssi": None, "relay_last": None})
        if relayed:
            sig["relay_rssi"], sig["relay_last"] = rssi, now
            return
        sig["rssi"], sig["last"] = rssi, now
        if "base_packets" not in sig:
            # Where this gateway's capture rate starts counting: the device's packet total and this gateway's own
            # count just before this packet, so a gateway added later is not judged on packets sent before it.
            sig["base_packets"], sig["base_count"] = max(dev.get("packets", 0) - 1, 0), sig.get("count", 0)
        avg = sig.get("avg")
        sig["avg"] = rssi if avg is None else round(avg * (1 - EWMA) + rssi * EWMA, 1)
        sig["count"] = sig.get("count", 0) + 1

    @staticmethod
    def best_signal(dev: dict, now: float | None = None, max_age: float | None = None) -> tuple[str | None, int | None]:
        """Gateway that hears the device best (direct copies only)."""
        if max_age is None:
            max_age = MAKERFABS_STALE_S if dev["kind"] == KIND_MAKERFABS_SOIL else 3600
        best = (None, None)
        for gw, sig in dev["signal"].items():
            if sig.get("rssi") is None or (now is not None and now - (sig.get("last") or 0) > max_age):
                continue
            if best[1] is None or sig["rssi"] > best[1]:
                best = (gw, sig["rssi"])
        return best

    @staticmethod
    def best_margin(dev: dict, now: float | None = None, max_age: float | None = None) -> dict | None:
        """The link margin at the gateway with the most of it, from each gateway's latest direct reception."""
        if max_age is None:
            max_age = MAKERFABS_STALE_S if dev["kind"] == KIND_MAKERFABS_SOIL else 3600
        best = None
        for gateway, sig in dev["signal"].items():
            if sig.get("rssi") is None or (now is not None and now - (sig.get("last") or 0) > max_age):
                continue
            rate = sig.get("data_rate")
            if rate is None and (sig.get("frequency") or 0) > 2.4e9:
                rate = "ESPNOW"
            if rate is None and dev["kind"] == KIND_MAKERFABS_SOIL:
                rate = MAKERFABS_RATE
            margin = link_margin(sig["rssi"], sig.get("snr"), rate)
            if margin is not None and (best is None or margin > best["margin"]):
                best = {"margin": margin, "gateway": gateway, "rssi": sig["rssi"], "snr": sig.get("snr"),
                        "data_rate": rate, "floor": ESPNOW_FLOOR_DBM if rate == "ESPNOW" else snr_floor(rate)}
        return best

    # ---- protocol-specific attribution: returns (device, is_new, relayed, event_key, window, apply) or None --------
    def _attribute_caseta(self, data: bytes, info: dict, now: float):
        kind = info["kind"]
        if kind in ("motion", "pico", "device_unknown"):
            dev, new = self._device("lutron:" + info["device"], kind, now)
        elif kind == "level_report":
            dev, new = self._device(f"lutron_net:{info['network']}:{info['addr']}", "light", now)
        elif kind == "set_level":
            # The bridge names the device it is setting. The packet comes from the bridge, so it says where the device
            # was told to go but nothing about how well the device itself is heard (relayed = None: no signal entry).
            target = info["target"]
            if self.is_shade(target):
                key, is_shade = "lutron:" + target, True
            elif (key := self.light_key(target)) is not None:
                is_shade = False
            else:
                return None
            dev, new = self._device(key, KIND_SHADE if is_shade else "light", now)
            self._shade_command = (dev["key"], now, info["reply_level"])

            def apply_command() -> bool:
                st = dev["state"]
                if is_shade:
                    fresh = "position_pct" not in st
                    st.update(position_pct=info["level_pct"], at=now, confirmed=False)
                    return fresh
                level = round(info["level_pct"])
                st.update(level_pct=level, at=now, confirmed=False)
                if 0 < level < 100:
                    st["dimmable"] = True
                return False
            return dev, new, None, (dev["key"], data[0], bytes(data[3:])), DEDUP_EVENT_S, apply_command
        elif kind == "reply" and self._shade_command is not None:
            # A short reply carries no ID. It belongs to the device just commanded if it follows closely and repeats
            # the commanded level.
            key, sent, expected = self._shade_command
            dev = self.devices.get(key)
            if dev is None or now - sent > SHADE_REPLY_S or abs(info["level"] - expected) > 1:
                return None

            def apply_reply() -> bool:
                dev["state"].update(confirmed=True, confirmed_at=now)
                return False
            return dev, False, False, (key, "reply", expected), DEDUP_EVENT_S, apply_reply
        else:
            return None
        ekey = (dev["key"], data[0], bytes(data[3:] if data[0] & 0xFC == 0x80 else data[2:]))

        def apply() -> bool:
            st = dev["state"]
            if kind == "motion":
                st.update(occupied=info["occupied"], last_report="check-in" if info["checkin"] else "event",
                          changed=now if st.get("occupied") != info["occupied"] else st.get("changed", now))
                if info["checkin"]:
                    st["last_checkin"] = now
            elif kind == "pico":
                button = info["button"]
                follows_press = st.get("button") == button and st.get("action") == "press" and now - st["at"] < 10
                targets = self._pico_targets(dev["key"], button)
                if info["action"] == "press":
                    for key, group in targets.items():
                        self.devices[key]["state"]["last_pico_press"] = {
                            "pico": dev["key"], "button": button, "at": now, "preset": group["buttons"][button],
                        }
                if info["action"] == "press" or not follows_press:
                    self._record_group_command(targets, dev["key"], button, now, "pico")
                st.update(button=button, action=info["action"], at=now)
            elif kind == "level_report":
                st.update(level_pct=info["level_pct"], at=now)
                st.pop("confirmed", None)         # the device's own report, not a bridge command awaiting a reply
                st.pop("confirmed_at", None)
                if 0 < info["level_pct"] < 100:
                    st["dimmable"] = True
            return False
        return dev, new, not info["own"], ekey, DEDUP_EVENT_S, apply

    def _pico_targets(self, pico: str, button: str) -> dict:
        return {key: group for key, group in self.pico_groups.get(pico, {}).items() if button in group["buttons"]}

    def _record_group_command(self, targets: dict, pico: str, button: str, now: float, source: str) -> None:
        for key, group in targets.items():
            state = self.devices[key]["state"]
            previous = state.get("last_group_command") or {}
            if (source == "pico" and previous.get("source") == "bridge" and previous["pico"] == pico
                    and previous["button"] == button and now - previous["at"] <= DEDUP_EVENT_S):
                continue
            state["last_group_command"] = {"pico": pico, "button": button, "at": now,
                                           "preset": group["buttons"][button], "source": source}
            self.on_change("device", key)

    def _describe_group_packet(self, packet: dict, targets: dict, button: str) -> None:
        if not targets:
            return
        name = next(iter(targets.values()))["name"]
        shades = [key for key in targets if self.devices[key]["kind"] == KIND_SHADE]
        action = {"on": "open", "off": "close"}.get(button, button) if len(shades) == len(targets) else button
        packet.update(summary=f"{name} · group {action}", group_targets=list(targets))
        if shades:
            packet["shade_targets"] = shades

    def _handle_pico_group_broadcast(self, packet: dict, info: dict, now: float) -> None:
        pico, button = "lutron:" + info["pico"], info["scene"]
        targets = self._pico_targets(pico, button)
        if not targets:
            return
        self._describe_group_packet(packet, targets, button)
        event = (pico, "group_command", info["network"], info["type"], button)
        last = self._events.get(event)
        if last is not None and now - last <= DEDUP_EVENT_S:
            return
        self._events[event] = now
        self._record_group_command(targets, pico, button, now, "bridge")

    def _attribute_wirelesstag(self, data: bytes, info: dict, now: float, network: str):
        kind = info["kind"]
        net = network or "net"
        if kind == "tag":
            rtype = info["rtype"]
            dkind = "wt_pir" if rtype == 0x6C else "wt_leak" if rtype in (0x56, 0x8A) \
                else "wt_climate" if rtype in wirelesstag.CLIMATE_TYPES else "wt_tag"
            dev, new = self._device(f"wirelesstag:{net}:{info['slot']}", dkind, now, protocol="wirelesstag")
            ekey = (dev["key"], bytes(data[1:]))          # byte 0 is the retry counter

            def apply() -> bool:
                st = dev["state"]
                before = set(st)
                st.update(info["values"])
                st.update(retry=info["retry"], at=now, record=f"{rtype:02x}")
                return bool(set(st) - before)             # a new kind of value: entities may need to be added
            return dev, new, False, ekey, DEDUP_WT_S, apply
        if kind in ("hub_command", "hub_ack"):
            dev, new = self._device(f"wirelesstag:{net}:hub", "wt_hub", now, protocol="wirelesstag")
            ekey = (dev["key"], bytes(data))

            def apply_hub() -> bool:
                dev["state"].update(last=info["summary"], at=now)
                return False
            return dev, new, False, ekey, DEDUP_EVENT_S, apply_hub
        return None

    def _attribute_makerfabs(self, data: bytes, info: dict, now: float):
        if info["kind"] != "soil_report":
            return None
        dev, new = self._device(f"makerfabs:{info['device']}", KIND_MAKERFABS_SOIL, now, protocol="makerfabs")

        def apply() -> bool:
            st = dev["state"]
            before = set(st)
            st.update(info["values"], counter=info["counter"], at=now)
            makerfabs.update_soil_moisture(dev)
            return bool(st.keys() - before)

        return dev, new, False, (dev["key"], data), DEDUP_AIR_S, apply

    def _attribute_acurite(self, data: bytes, info: dict, now: float):
        if info["kind"] != "weather":
            return None
        dev, new = self._device(f"{acurite.PROTOCOL}:{info['device']}", acurite.KIND_5N1, now, protocol=acurite.PROTOCOL)

        def apply() -> bool:
            st = dev["state"]
            before = set(st)
            st.update(info["values"], channel=info["channel"], at=now)
            return bool(st.keys() - before)       # the two message types carry different readings

        # A transmission is three copies that differ only in a repeat counter: one event.
        return dev, new, False, (dev["key"], acurite.event_bytes(data)), DEDUP_EVENT_S, apply

    def _lorawan_signal(self, dev: dict, gateway: str, observation: dict) -> None:
        at = observation["at"]
        if at <= (dev["signal"].get(gateway, {}).get("last") or 0):
            return
        self._signal(dev, gateway, observation["rssi"], at, False)
        if observation.get("snr") is not None:
            dev["signal"][gateway]["snr"] = observation["snr"]
        else:
            dev["signal"][gateway].pop("snr", None)       # this radio reports none (ESP-NOW); drop another radio's
        if observation.get("data_rate"):
            dev["signal"][gateway]["data_rate"] = observation["data_rate"]
        if at >= dev["last_seen"]:
            dev["last_seen"] = at
            dev["last_frequency_hz"] = observation["frequency_hz"]
        if gateway in self.gateways:
            self.on_change("gateway", gateway)

    def restore_lorawan_device(self, dev_eui: str, dev_addr: int, observation: dict | None, uplinks: int) -> None:
        """Restore a confirmed device and any saved reception without fabricating a new packet."""
        dev, new = self._device(f"lorawan:{dev_eui}", KIND_LORAWAN, observation["at"] if observation else 0, "lorawan")
        dev["state"]["dev_addr"] = f"{dev_addr:08X}"
        if observation:
            self._lorawan_signal(dev, observation["gateway"], observation)
        for counter in ("packets", "events"):
            dev[counter] = max(dev[counter], uplinks)
        if new:
            self.on_new_device(dev)
        self.on_change("device", dev["key"])

    def attribute_lorawan_uplink(self, packet: dict, dev_eui: str, dev_addr: int) -> None:
        """Associate an authenticated uplink and its gateway copies with the stable DevEUI."""
        dev, new = self._device(f"lorawan:{dev_eui}", KIND_LORAWAN, packet["t"], "lorawan")
        dev["state"]["dev_addr"] = f"{dev_addr:08X}"
        if packet["device"] is None:
            dev["packets"] += 1
            dev["events"] += 1
            packet.update(device=dev["key"], relayed=False)
        for gateway, rx in packet["lorawan_rx"].items():
            self._lorawan_signal(dev, gateway, {**rx, "rssi": packet["heard"][gateway]})
        if new:
            self.on_new_device(dev)
        self.on_device_event(dev, {"kind": "uplink"})
        self.on_change("device", dev["key"])
        self.on_change("packet", str(packet["seq"]))

    def _handle_esphome_radio(self, data, rec, now, gateway, rssi, snr, frequency, merged) -> None:
        accepted_now = False
        if merged and rec["device"]:
            dev = self.devices[rec["device"]]
        elif merged and rec["decode"]["ok"] is not None:
            return
        else:
            accepted, ok, message = self.esphome_radio.accept(data, now, self.devices)
            rec["decode"] = {"ok": ok, "message": message}
            if accepted is None:
                return
            accepted_now = True
            dev, new = self._device(f"{esphome_radio.PROTOCOL}:{accepted.identity}", esphome_radio.PROTOCOL,
                                    now, esphome_radio.PROTOCOL)
            dev["esphome_counter"] = list(accepted.counter)
            if accepted.catalog:
                name, interval, sensors = accepted.catalog
                changed = accepted.schema != dev.get("esphome_schema")
                dev.update(esphome_name=name, esphome_schema=accepted.schema, esphome_sensors=sensors)
                dev["state"]["report_interval_s"] = interval
                if changed:
                    dev.pop("esphome_report_at", None)
                    dev["state"].pop("readings", None)
                    dev["state"].pop("battery_pct", None)
            else:
                changed = False
                dev["state"]["readings"] = accepted.readings
                dev["esphome_report_at"] = now
                battery = next((value for key, value in accepted.readings.items()
                                if type(value) in (int, float) and 0 <= value <= 100
                                and dev["esphome_sensors"][key]["kind"] == esphome_radio.NUMERIC
                                and dev["esphome_sensors"][key]["device_class"] == "battery"
                                and dev["esphome_sensors"][key]["unit"] == "%"), None)
                if battery is None:
                    dev["state"].pop("battery_pct", None)
                else:
                    dev["state"]["battery_pct"] = battery
            dev["packets"] += 1
            dev["events"] += 1
            rec.update(device=dev["key"], summary=message, relayed=False)
        dev["last_seen"] = now
        if rssi is not None:
            self._signal(dev, gateway, rssi, now, False)
            if snr is not None:
                dev["signal"][gateway]["snr"] = snr
        if frequency:
            dev["signal"].setdefault(gateway, {})["frequency"] = frequency
        if accepted_now:
            if new or changed:
                self.on_new_device(dev)
            self.on_device_event(dev, {"kind": rec["kind"]})
        self.on_change("device", dev["key"])

    # ---- packets --------------------------------------------------------------------------------------------------
    def handle(self, now: float, gateway: str, hex_data: str, rssi: int | None, lqi: int | None = None,
               radio: str = "radio1", protocol: str = "lutron_caseta", frequency=None, ha_device_id=None,
               network: str | None = None, snr: float | None = None) -> dict | None:
        """Feed one packet as reported by one gateway. Returns the (possibly merged) packet record."""
        try:
            data = bytes.fromhex(hex_data)
        except ValueError:
            return None
        if not data:
            return None
        gw = self._gateway(gateway, now, radio, protocol, frequency, ha_device_id)
        is_esphome = protocol == esphome_radio.PROTOCOL or (protocol == "makerfabs" and esphome_radio.is_frame(data))
        if is_esphome:
            protocol = esphome_radio.PROTOCOL
        gw["last_rssi"] = rssi
        gw["radios"][radio or "radio"]["last_rssi"] = rssi
        self.on_change("gateway", gateway)
        if is_esphome:
            kind = "esphome_setup" if len(data) > 2 and data[2] == esphome_radio.SETUP else "esphome_report"
            info = {"kind": kind, "summary": "ESPHome radio fragment"}
        else:
            info = describe_packet(protocol, data)
        norm = f"{protocol}:{network or ''}:{data.hex(' ')}"

        # 1. the same on-air packet heard by a second gateway: merge
        rec = self._air.get(norm)
        merged = rec is not None and now - rec["t"] <= DEDUP_AIR_S
        if merged:
            rec["heard"][gateway] = rssi
            if snr is not None:
                rec.setdefault("snr", {})[gateway] = snr
        else:
            self._seq += 1
            rec = {"seq": self._seq, "t": now, "hex": data.hex(" "), "protocol": protocol, "radio": radio,
                   "heard": {gateway: rssi}, "kind": info["kind"], "summary": info["summary"], "device": None,
                   "relayed": None, "decode": {"ok": None, "message": "Checking ESPHome radio frame."}
                   if is_esphome else frame_decode(info)}
            if snr is not None:
                rec["snr"] = {gateway: snr}
            self._air[norm] = rec
            self.packets.append(rec)
            if len(self._air) > 600:
                for k in [k for k, v in self._air.items() if now - v["t"] > 5]:
                    del self._air[k]
        if is_esphome:
            self._handle_esphome_radio(data, rec, now, gateway, rssi, snr, frequency, merged)
        pico_group = protocol == "lutron_caseta" and info["kind"] == "broadcast" and "pico" in info
        if pico_group:
            self._handle_pico_group_broadcast(rec, info, now)
        elif protocol == "lutron_caseta" and info["kind"] == "pico":
            self._describe_group_packet(rec, self._pico_targets("lutron:" + info["device"], info["button"]),
                                        info["button"])
        self.on_change("packet", str(rec["seq"]))
        if is_esphome or pico_group:
            return rec

        # 2. attribute to a device
        if protocol == "lutron_caseta":
            found = self._attribute_caseta(data, info, now)
        elif protocol == "wirelesstag":
            found = self._attribute_wirelesstag(data, info, now, network or "")
        elif protocol == "makerfabs":
            found = self._attribute_makerfabs(data, info, now)
        elif protocol == acurite.PROTOCOL:
            found = self._attribute_acurite(data, info, now)
        else:
            found = None
        if found is None:
            return rec
        dev, new, relayed, ekey, window, apply = found
        rec["device"], rec["relayed"] = dev["key"], relayed
        if new:
            self.on_new_device(dev)
        dev["last_seen"] = now
        if not relayed and frequency and frequency > 0:
            dev["last_frequency_hz"] = frequency
        if not merged:
            dev["packets"] += 1
        if rssi is not None and relayed is not None:
            self._signal(dev, gateway, rssi, now, relayed)
            if snr is not None:
                dev["signal"][gateway]["snr"] = snr
        if protocol == "wirelesstag" and info["kind"] == "tag":
            observation = dev["signal"].setdefault(gateway, {})
            observation["wirelesstag_last"] = now
            observation["wirelesstag_frequency"] = frequency

        # 3. first copy of a logical event updates state
        last = self._events.get(ekey)
        if last is None or now - last > window:
            self._events[ekey] = now          # window starts at the first copy and does not slide
            if len(self._events) > 2000:
                for k in [k for k, v in self._events.items() if now - v > 60]:
                    del self._events[k]
            dev["events"] += 1
            if apply():
                self.on_new_device(dev)
            self.on_device_event(dev, info)
        self.on_change("device", dev["key"])
        return rec
