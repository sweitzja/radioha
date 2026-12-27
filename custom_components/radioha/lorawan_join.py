"""LoRaWAN 1.0.3 OTAA and join confirmation for US915 Class A devices."""
from __future__ import annotations

import asyncio
import base64
from collections import deque
from hashlib import sha256
from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import dataclass
from hmac import compare_digest
import logging
import re
from secrets import randbits
import time
from urllib.parse import quote
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.cmac import CMAC
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from . import battery, lorawan_codec, lorawan_configuration, lorawan_esphome, lorawan_ota, lorawan_sensecap, makerfabs, places
from .lorawan import LINK_RATE, Reception
from .lorawan_dragino import DRAGINO_CATALOG, DRAGINO_DECODER_REVISION
from .lorawan_milesight import MILESIGHT_CATALOG, MILESIGHT_CODEC_REVISION, MILESIGHT_TTN_CATALOG
from .lorawan_profiles import PROFILES, native_formatter_sources, qingping_interval_fields

_LOGGER = logging.getLogger(__name__)
UplinkInspection = Callable[[str | None, tuple[int, bytes] | None, dict], None]
_NET_ID = bytes(3)  # Private network (NetID 000000, DevAddr prefix 0000000).
YOLINK_OUI = "D88B4C"    # YoSmart (YoLink) DevEUI prefix: these devices are ABP and listened to on a single channel.
_PENDING_SECONDS = 3600
_MAX_PENDING_DEVICES = 128
_MAX_FCNT_GAP = 16384
_UPLINK_DR = {"SF10BW125": 0, "SF9BW125": 1, "SF8BW125": 2, "SF7BW125": 3, "SF8BW500": 4}
_DEMOD_SNR = {"SF10BW125": -15, "SF9BW125": -12.5, "SF8BW125": -10, "SF7BW125": -7.5, "SF8BW500": -10}
# Uplink MAC command payload sizes in LoRaWAN 1.0.3.
_MAC_LENGTH = {0x02: 0, 0x03: 1, 0x04: 0, 0x05: 1, 0x06: 2, 0x07: 1, 0x08: 0, 0x09: 0, 0x0A: 1, 0x0D: 0}
_ADR_MAX_DR = 3          # SF7BW125
_WIDE_DR = 4             # SF8BW500: half the time on air of DR3, on the one 500 kHz channel of each sub-band
_WIDE_STEP_DB = 4        # what DR4 costs: 6 dB more noise in the wider channel, 2.5 dB less signal-to-noise needed
_WIDE_RETRY_S = 86400    # after DR4 did not work for a device, how long before it is tried again
_ADR_HISTORY = 20        # uplinks remembered
_ADR_MIN_SAMPLES = 10    # uplinks heard before the first change
_ADR_MIN_SAMPLES_DR0 = 2 # at DR0 a device can send only 11 bytes, often too few for its readings: act sooner
_ADR_MARGIN_DB = 10      # kept in hand for fading
# US915 TXPower index: the device's power limit is 30 dBm less 2 dB a step. A radio that cannot reach the limit
# sends at its own maximum, so the first few steps often change nothing; the loop below simply keeps stepping.
_POWER_MAX_INDEX = 14
_POWER_DEFAULTS = {"mode": "auto", "reserve": 10, "second": False, "lowest": 10, "level": 0}
_POWER_RAISE_AFTER = 3   # uplinks short of the reserve before power is raised again
_POWER_HISTORY = 100     # transmit power changes kept for each device
_STATUS_INTERVAL_S = 86_400   # ask each device for its battery and link margin once a day (DevStatusReq)
_COMMAND_TRIES = 3            # sends of a command that needs the device's acknowledgement
_NODE_COUNTER_BLOCK = 32   # radioha_lorawan nodes save their uplink counter to flash once per this many
_EVENTS = 100              # history entries kept for each device, across restarts of Home Assistant
_FRAME_LOG = 200           # frames remembered for each device, until Home Assistant restarts
_DOWNLINK_QUEUE = 20       # commands that can wait for one device
_DOWNLINK_LOG = 20         # finished commands kept for each device
_RX2_HZ, _RX2_SF = 923_300_000, 12   # where a Class C device listens whenever it is not sending
_GPS_EPOCH = 315_964_800
_GPS_UTC_OFFSET = 18  # Leap seconds between UTC and GPS time as of December 2026.
# LoRaWAN messages carried by another packet radio (ESP-NOW): no channels, data rates or timed receive windows.
# Such a gateway is known by its RadioHA gateway name, a LoRaWAN gateway by its 16-digit EUI.
# The well-known key of devices whose owner does not need their readings kept private (the radioha_lorawan
# ESPHome component uses it when no app_key is set). Approving such a device needs no key to be typed.
OPEN_KEY = bytes(16)
# Key exchange for a device that joined with the open key (application port 203). The device sends 0x01 and its
# X25519 public key; the answer is 0x02, the server's public key and a 4-byte check. Both sides then hold the same
# private key, which never travels, and the device joins again with it. The open key is refused from then on.
KEY_PORT = 203
_LIST_ASK_GAP_S = 120      # between two requests for a node's sensor list
TROUBLE_PORT = 205         # a RadioHA node tells what went wrong, once it hears RadioHA again
_RECENT = 128              # uplink counters remembered for each session, with the gateway that heard each best
_RESTARTED = "The device restarted after a reset or a loss of power"
_RESET_REASONS = {1: "it was powered on or reset", 2: "its reset pin was pulled", 3: "its own software restarted it (after an update, for example)",
                  4: "it crashed", 5: "a watchdog restarted it: it hung", 6: "a watchdog restarted it: it hung",
                  7: "a watchdog restarted it: it hung", 9: "brownout: its supply voltage dropped too low"}
_KEY_LABEL = b"radioha-key-v1"


def exchanged_key(shared: bytes, device_public: bytes, server_public: bytes) -> tuple[bytes, bytes]:
    """(the agreed 16-byte key, the check both sides compute to be sure they agree)."""
    key = sha256(shared + device_public + server_public + _KEY_LABEL).digest()[:16]
    return key, _mic(key, b"RHK" + device_public + server_public)
_LINK_FLOOR_DBM = -95   # about where ESP-NOW stops; a link check reports the signal above this

_DEFAULT_PROFILE_METADATA = {}
for _model, _name, _folder, _tts, _description in DRAGINO_CATALOG:
    _slug = re.sub(r"[^a-z0-9]+", "-", _model.lower()).strip("-")
    _source = (f"https://github.com/dragino/dragino-end-node-decoder/tree/{DRAGINO_DECODER_REVISION}/{quote(_folder)}"
               if _folder else f"https://www.thethingsnetwork.org/device-repository/devices/dragino/{_tts}/")
    _DEFAULT_PROFILE_METADATA[f"dragino-{_slug}"] = {"manufacturer": "Dragino", "name": _name, "model": _model,
                                                     "source": _source, "description": _description}
for _model, _name, _description, _folder in MILESIGHT_CATALOG:
    _slug = re.sub(r"[^a-z0-9]+", "-", _model.lower()).strip("-")
    _DEFAULT_PROFILE_METADATA[f"milesight-{_slug}"] = {
        "manufacturer": "Milesight", "name": _name, "model": _model, "description": _description,
        "source": f"https://github.com/Milesight-IoT/SensorDecoders/tree/{MILESIGHT_CODEC_REVISION}/{quote(_folder)}",
    }
for _model, _name, _description in MILESIGHT_TTN_CATALOG:
    _slug = _model.lower()
    _DEFAULT_PROFILE_METADATA[f"milesight-{_slug}"] = {
        "manufacturer": "Milesight", "name": _name, "model": _model, "description": _description,
        "source": f"https://www.thethingsnetwork.org/device-repository/devices/milesight-iot/{_slug}/",
    }
_DEFAULT_PROFILE_METADATA.update(lorawan_sensecap.catalog())


def _catalog(key: str, profile) -> None:
    entry = _DEFAULT_PROFILE_METADATA.setdefault(key, {"manufacturer": profile.manufacturer, "name": profile.name,
                                                       "model": profile.model, "description": profile.description,
                                                       "deployment_notes": profile.deployment_notes})
    if profile.configuration:
        entry["configuration"] = profile.configuration
    if profile.interval:
        interval = profile.interval
        entry["report_interval"] = {"fport": interval.port, "fields": [
            {"name": "interval_minutes", "label": "Report interval (min)", "type": "integer",
             "min": interval.minimum_minutes, "max": interval.maximum_minutes},
        ]}


for _key, _profile in PROFILES.items():
    _catalog(_key, _profile)


def register_profiles(profiles: dict) -> None:
    """Add device plugins found at start-up. A plugin cannot replace a built-in profile."""
    for key, profile in profiles.items():
        if key in PROFILES or key in _DEFAULT_PROFILE_METADATA:
            raise ValueError(f"A profile called {key} already exists.")
    for key, profile in profiles.items():
        PROFILES[key] = profile
        _catalog(key, profile)


def _plain(readings: dict) -> dict:
    """Readings without the reserved ones (a scan, the device's settings), which are kept apart."""
    return {name: value for name, value in readings.items() if not name.startswith("_")}


def _setting_text(profile, name: str, value: object) -> str:
    field = next((field for field in profile.settings if field["name"] == name), None)
    if field is None:
        return str(value)
    if field["type"] == "select":
        return next((option["label"] for option in field["options"] if option["value"] == value), str(value))
    if field["type"] == "boolean":
        return "on" if value else "off"
    return f"{value} {field['unit']}" if field.get("unit") else str(value)


def _setting_label(profile, name: str) -> str:
    return next((field["label"] for field in profile.settings if field["name"] == name), name)


def _plugin_note(device: dict, at: float, text: str, warn: bool = False) -> None:
    """Add a line to the history of the device's own settings: every change asked for, and what came of it."""
    entry = {"at": at, "text": text}
    if warn:
        entry["warn"] = True
    history = device.setdefault("plugin", {}).setdefault("history", [])
    history.append(entry)
    del history[:-_POWER_HISTORY]


def _command_note(device: dict, profile, command: dict, at: float) -> None:
    """Record that the device acknowledged a settings command or a button's command, or never did."""
    failed = command["status"] == "failed"
    if command.get("settings") and profile:
        what = ", ".join(_setting_label(profile, name) for name in command["settings"])
    elif command.get("action") and profile:
        what = next((action["label"] for action in profile.actions if action["name"] == command["action"]), command["action"])
    else:
        return
    _plugin_note(device, at, f"The device did not acknowledge after {_COMMAND_TRIES} sends: {what}" if failed
                 else f"The device acknowledged: {what}", warn=failed)


def _mic(key: bytes, data: bytes) -> bytes:
    cmac = CMAC(algorithms.AES(key))
    cmac.update(data)
    return cmac.finalize()[:4]


@dataclass(frozen=True)
class JoinRequest:
    payload: bytes
    dev_eui: str
    join_eui: str
    nonce: int

    @classmethod
    def parse(cls, payload: bytes) -> JoinRequest | None:
        if len(payload) != 23 or payload[0] != 0:
            return None
        return cls(payload, payload[9:17][::-1].hex().upper(), payload[1:9][::-1].hex().upper(),
                   int.from_bytes(payload[17:19], "little"))

    def authentic(self, key: bytes) -> bool:
        return compare_digest(self.payload[-4:], _mic(key, self.payload[:-4]))


def _us915_channel(frequency: int) -> int | None:
    channel, offset = divmod(frequency - 902_300_000, 200_000)
    if 0 <= channel < 64 and offset == 0:
        return channel
    channel, offset = divmod(frequency - 903_000_000, 1_600_000)
    if 0 <= channel < 8 and offset == 0:
        return 64 + channel
    return None


def _bands(sub_band) -> list[int] | None:
    """Sub-bands as a sorted list; None means every channel. Accepts one number or several."""
    if sub_band is None:
        return None
    return sorted({sub_band} if isinstance(sub_band, int) else set(sub_band)) or None


def _join_accept(request: JoinRequest, key: bytes, nonce: int, address: int, sub_band) -> tuple[bytes, dict]:
    app_nonce = nonce.to_bytes(3, "little")
    # RX1 DR offset 0, RX2 DR8, data RX1 after one second.
    msg = b"\x20" + app_nonce + _NET_ID + address.to_bytes(4, "little") + b"\x08\x01"
    if (bands := _bands(sub_band)) is not None:
        mask = 0
        for bank in (band - 1 for band in bands):
            mask |= (0xFF << (bank * 8)) | (1 << (64 + bank))
        msg += mask.to_bytes(15, "little") + b"\x01"
    cipher = Cipher(algorithms.AES(key), modes.ECB())
    decryptor = cipher.decryptor()
    encrypted = decryptor.update(msg[1:] + _mic(key, msg)) + decryptor.finalize()
    seed = app_nonce + _NET_ID + request.nonce.to_bytes(2, "little") + bytes(7)
    encryptor = cipher.encryptor()
    keys = encryptor.update(b"\x01" + seed + b"\x02" + seed) + encryptor.finalize()
    return msg[:1] + encrypted, {"address": address, "nwk_key": keys[:16].hex(), "app_key": keys[16:].hex(), "fcnt": -1}


def _data_mic(key: bytes, body: bytes, counter: int, direction: int) -> bytes:
    block = b"\x49" + bytes(4) + bytes([direction]) + body[1:5] + counter.to_bytes(4, "little") + bytes([0, len(body)])
    return _mic(key, block + body)


def _crypt_data(key: bytes, payload: bytes, address: bytes, counter: int, direction: int) -> bytes:
    if not payload:
        return b""
    prefix = b"\x01" + bytes(4) + bytes([direction]) + address + counter.to_bytes(4, "little") + b"\x00"
    blocks = b"".join(prefix + bytes([index]) for index in range(1, (len(payload) + 15) // 16 + 1))
    cipher = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    stream = cipher.update(blocks) + cipher.finalize()
    return bytes(value ^ mask for value, mask in zip(payload, stream))


def _application_payload(payload: bytes, session: dict, counter: int) -> tuple[int, bytes] | None:
    start = 8 + (payload[5] & 15)
    if start + 1 >= len(payload) - 4 or payload[start] == 0:
        return None
    return payload[start], _crypt_data(bytes.fromhex(session["app_key"]), payload[start + 1:-4], payload[1:5], counter, 0)


def _mac_answers(reception: Reception, session: dict, counter: int, received_at: float, gateways: int = 1) -> bytes:
    frame = reception.payload
    end = 8 + (frame[5] & 15)
    commands = frame[8:end]
    if end < len(frame) - 4 and frame[end] == 0:
        if commands:
            return b""
        commands = _crypt_data(bytes.fromhex(session["nwk_key"]), frame[end + 1:-4], frame[1:5], counter, 0)

    answers = {}
    adr_status: list[int] = []
    offset = 0
    while offset < len(commands):
        cid = commands[offset]
        length = _MAC_LENGTH.get(cid)
        if length is None or offset + 1 + length > len(commands):
            break
        if cid == 0x03:
            adr_status.append(commands[offset + 1] & 7)
        elif cid == 0x06:
            # DevStatusAns: battery 0 = external power, 1-254 = level, 255 = unknown; margin is a signed 6-bit dB value.
            margin = commands[offset + 2] & 0x3F
            session["status"] = {"battery": commands[offset + 1], "margin": margin - 64 if margin & 0x20 else margin,
                                 "at": received_at}
        elif cid == 0x02 and reception.data_rate == LINK_RATE:
            answers[cid] = bytes([cid, max(0, min(254, reception.rssi - _LINK_FLOOR_DBM)), max(1, min(255, gateways))])
        elif cid == 0x02 and reception.data_rate in _DEMOD_SNR:
            snr = reception.snr if reception.snr is not None else _DEMOD_SNR[reception.data_rate]
            margin = max(0, min(254, int(snr - _DEMOD_SNR[reception.data_rate])))
            answers[cid] = bytes([cid, margin, max(1, min(255, gateways))])  # best copy's margin, gateways that heard it
        elif cid == 0x0D:
            gps_ms = reception.gps_time_ms
            if not gps_ms:
                gps_ms = int((received_at - _GPS_EPOCH + _GPS_UTC_OFFSET) * 1000)
            seconds, millis = divmod(gps_ms, 1000)
            if 0 <= seconds <= 0xFFFFFFFF:
                answers[cid] = bytes([cid]) + seconds.to_bytes(4, "little") + bytes([millis * 256 // 1000])
        offset += 1 + length
    adr = session.get("adr", {})
    if adr_status and (pending := adr.pop("pending", None)) is not None:
        # The device answers every LinkADRReq of the block; all three bits must be set in each.
        if all(status == 7 for status in adr_status):
            if pending["dr"] != adr.get("dr") and _WIDE_DR in (pending["dr"], adr.get("dr")):
                adr["snr"], adr["snr2"] = [], []                  # a 500 kHz channel reads 6 dB lower: measure afresh
            adr["dr"] = pending["dr"]
            if "power" in pending and pending["power"] != adr.get("power", 0):
                adr["power"] = pending["power"]
                adr["power_why"] = pending.get("why", "")
                # Readings taken at the old power say nothing about the link at the new one.
                adr["snr"], adr["snr2"] = [], []
        elif pending.get("what") == "power":
            adr["power_refused"] = True
        elif pending["dr"] == _WIDE_DR:
            adr["wide_failed"] = received_at                      # it does not do the 500 kHz rate: the rest goes on
        else:
            adr["refused"] = True
    return b"".join(answers.values())


def power_settings(stored: dict | None) -> dict:
    """A device's transmit power settings with the defaults filled in."""
    return {**_POWER_DEFAULTS, **{key: value for key, value in (stored or {}).items() if key in _POWER_DEFAULTS}}


def _power_target(adr: dict, stored: dict | None, data_rate: str) -> tuple[int, str] | None:
    """The TXPower index the device should be at and why, or None to leave it alone.

    Automatic mode is a closed loop on the signal-to-noise ratio above the floor for the data rate: power comes down
    2 dB a step while even the worst recent uplink keeps the reserve, and goes back up when the reserve is lost.
    """
    if adr.get("power_refused"):
        return None
    settings = power_settings(stored)
    level = adr.get("power", 0)
    if settings["mode"] == "off":
        return 0, "power management was switched off"
    if settings["mode"] == "fixed":
        return max(0, min(_POWER_MAX_INDEX, settings["level"])), "a fixed limit is set"
    lowest = max(0, min(_POWER_MAX_INDEX, settings["lowest"]))
    where = "second-strongest gateway" if settings["second"] else "strongest gateway"
    if level > lowest:
        return lowest, "the lowest limit allowed was raised"
    readings = adr.get("snr2" if settings["second"] else "snr", [])
    # A gateway that did not hear the uplink at all counts as right at the floor.
    spare = [(_DEMOD_SNR[data_rate] if reading is None else reading) - _DEMOD_SNR[data_rate] - settings["reserve"]
             for reading in readings]
    if len(spare) >= _POWER_RAISE_AFTER:
        # The middle one of the last three, so a single bad or missed uplink changes nothing.
        short = sorted(spare[-_POWER_RAISE_AFTER:])[_POWER_RAISE_AFTER // 2]
        if short <= -2 and level:
            return max(0, level - int(-short // 2)), (
                f"the last {_POWER_RAISE_AFTER} reports were {round(-short, 1)} dB short of the {settings['reserve']} dB"
                f" reserve at the {where}")
    if len(spare) >= _ADR_MIN_SAMPLES and (room := min(spare[-_ADR_MIN_SAMPLES:])) >= 2 and level < lowest:
        return min(lowest, level + int(room // 2)), (
            f"the weakest of the last {_ADR_MIN_SAMPLES} reports was {round(room, 1)} dB above the {settings['reserve']} dB"
            f" reserve at the {where}")
    return None


def _link_adr(dr: int, power: int, sub_band) -> bytes:
    """LinkADRReq commands that set a data rate and TXPower index and keep the network's channels on."""
    rate = bytes([dr << 4 | power])
    everything = b"\x03" + rate + b"\xff\x00\x61"                 # every 125 kHz channel on, all eight 500 kHz ones
    bands = _bands(sub_band)
    if bands is None:
        return everything
    # First switch every 125 kHz channel off and pick the 500 kHz ones, then enable each sub-band's eight channels.
    # The gateways' sub-bands are all kept on, so a change never takes a device away from a gateway.
    banks = [band - 1 for band in bands]
    blocks = b"\x03" + rate + sum(1 << bank for bank in banks).to_bytes(2, "little") + b"\x71"
    for group in sorted({bank // 2 for bank in banks}):
        narrow = sum(0xFF << (8 * (bank % 2)) for bank in banks if bank // 2 == group)
        blocks += b"\x03" + rate + narrow.to_bytes(2, "little") + bytes([(group << 4) | 1])
    return blocks if len(blocks) <= 15 else everything            # MAC commands in a frame header are limited to 15 bytes


def _adr_request(reception: Reception, session: dict, sub_band, power: dict | None = None,
                 second_snr: float | None = None, wide: bool = False, at: float = 0) -> bytes:
    """LinkADRReq commands that raise the device's data rate when its signal has room to spare, and after that
    set its transmit power as the device's power settings ask.

    The data rate is only raised: to DR3, the fastest 125 kHz rate in US915, and on to DR4 (SF8 at 500 kHz) when wide
    says a gateway is known to hear that channel and the signal keeps its reserve there. A device lowers it again by
    itself if it stops hearing answers, after first going back to full power. Transmit power stays at the regional
    default unless the device's settings say otherwise. second_snr is the second-best gateway's reading.
    """
    frame = reception.payload
    current = _UPLINK_DR.get(reception.data_rate)
    if not frame[5] & 0x80 or current is None or current > _WIDE_DR or reception.snr is None:
        return b""
    adr = session.setdefault("adr", {})
    history = adr.setdefault("snr", [])
    history.append(round(reception.snr, 1))
    del history[:-_ADR_HISTORY]
    others = adr.setdefault("snr2", [])
    others.append(None if second_snr is None else round(second_snr, 1))
    del others[:-_ADR_HISTORY]
    adr["needed"] = _ADR_MIN_SAMPLES_DR0 if current == 0 else _ADR_MIN_SAMPLES
    if adr.get("refused"):
        return b""
    pending = adr.get("pending")
    if (pending is None or pending.get("what") == "power") and current < adr.get("dr", 0):
        # The device went slower by itself: it stopped hearing answers. Measure afresh before raising it again.
        pending = adr.pop("pending", None) and None               # a power request it never heard is void
        if adr.get("dr") == _WIDE_DR:
            adr["wide_failed"] = at
        adr["dr"] = current
        adr["lowered"] = adr.get("lowered", 0) + 1
        adr["lowered_dr"] = current
        adr.pop("power", None)                                    # it went back to full power before slowing
        del history[:-1]
        del others[:-1]
    if pending is not None:
        only_power = pending.get("what") == "power"
        if not only_power and current >= pending["dr"]:
            adr["dr"] = adr.pop("pending")["dr"]
            pending = None
        else:
            pending["waited"] += 1
            if pending["waited"] < 3:
                return b""
            if not only_power and pending["dr"] == _WIDE_DR:
                # Still heard at the old rate: it never took DR4 up, or tried it and nothing heard it there.
                del adr["pending"]
                adr["wide_failed"] = at
                return b""
            if pending["tries"] >= 3:
                del adr["pending"]
                adr["power_refused" if only_power else "refused"] = True
                return b""
    needed = adr["needed"] = _ADR_MIN_SAMPLES_DR0 if current == 0 else _ADR_MIN_SAMPLES
    level = adr.get("power", 0)
    tries = pending["tries"] + 1 if pending else 1
    target = current
    if len(history) >= needed:
        # With a full history the best reading is used; with only a few, the worst, so one lucky packet decides nothing.
        basis = max(history) if len(history) >= _ADR_MIN_SAMPLES else min(history)
        margin = basis - _DEMOD_SNR[reception.data_rate] - _ADR_MARGIN_DB
        target = max(current, min(_ADR_MAX_DR, current + int(margin // 3)))
    if (wide and current == _ADR_MAX_DR and len(history) >= _ADR_MIN_SAMPLES
            and at - adr.get("wide_failed", -_WIDE_RETRY_S) >= _WIDE_RETRY_S):
        # DR4 only when even the weakest recent report keeps the reserve there, so power need not go back up for it.
        settings = power_settings(power)
        reserve = max(_ADR_MARGIN_DB, settings["reserve"] if settings["mode"] == "auto" else 0)
        if min(history[-_ADR_MIN_SAMPLES:]) - _DEMOD_SNR[reception.data_rate] - reserve >= _WIDE_STEP_DB:
            target = _WIDE_DR
    if target > current:
        adr["pending"] = {"dr": target, "waited": 0, "tries": tries}
        return _link_adr(target, level, sub_band)
    wanted, why = (_power_target(adr, power, reception.data_rate) if current >= _ADR_MAX_DR else None) or (None, "")
    if wanted is None or wanted == level:
        if pending is not None and pending.get("what") == "power":
            del adr["pending"]                                    # no longer wanted
        return b""
    adr["pending"] = {"dr": current, "power": wanted, "what": "power", "why": why, "waited": 0, "tries": tries}
    return _link_adr(current, wanted, sub_band)


def _power_note(device: dict, at: float, text: str, dbm: int | None = None, was_dbm: int | None = None,
                warn: bool = False) -> None:
    """Add a line to the device's transmit power history: every change, with its reason, and every settings change."""
    entry = {"at": at, "text": text}
    if dbm is not None:
        entry.update(dbm=dbm, was_dbm=was_dbm)
    if warn:
        entry["warn"] = True
    history = device.setdefault("tx_history", [])
    history.append(entry)
    del history[:-_POWER_HISTORY]


def _rate_name(dr: int) -> str:
    return f"DR{dr} (SF{10 - dr})" if 0 <= dr <= 3 else "DR4 (SF8, 500 kHz)" if dr == _WIDE_DR else f"DR{dr}"


def _span(seconds: float) -> str:
    if seconds < 90:
        return f"{round(seconds)} s"
    if seconds < 5400:
        return f"{round(seconds / 60)} min"
    return f"{round(seconds / 3600)} h" if seconds < 172800 else f"{round(seconds / 86400)} days"


def _event(device: dict, dev_eui: str, text: str, *, warn: bool = False, at: float | None = None) -> None:
    """Add a line to the device's history. The caller saves the device."""
    entry = {"at": at or time.time(), "text": text}
    if warn:
        entry["warn"] = True
    events = device.setdefault("events", [])
    events.append(entry)
    del events[:-_EVENTS]
    _LOGGER.log(logging.WARNING if warn else logging.INFO, "LoRaWAN device %s: %s", dev_eui, text)


def _last_words(last: dict | None) -> str:
    """What a session's last message asked for and whether RadioHA answered it, for the line about joining again."""
    if not last:
        return ""
    asked = [text for flag, text in ((last.get("confirmed"), "asked for an acknowledgement"),
                                     (last.get("wants_answer"), "asked for any answer to keep its data rate"),
                                     (last.get("mac"), f"carried network commands {last.get('mac')}")) if flag]
    return (f". Its last message {' and '.join(asked) if asked else 'asked for nothing'};"
            f" RadioHA {'answered it' if last.get('answered') else 'sent no answer'}")


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def power_given_up(told: bytes, adr: dict) -> int | None:
    """Correct the recorded transmit power when a node reports a missed check in this session; return the old step.

    A node that keeps missing answers goes back to full power before it slows. When that was enough its data rate
    never changes, so this report is the only sign: the signal is then measured afresh and the power stepped down
    again. Newer firmware ends the report with the power step it is at (it first asks once more as it was); older
    firmware went to full power at the first miss.
    """
    if len(told) < 20 or not told[3] or told[19]:
        return None
    before, now = adr.get("power", 0), told[20] if len(told) > 20 else 0
    if before == now:
        return None
    adr["power"] = now
    if not now:
        del adr["power"]
    if adr.get("pending", {}).get("what") == "power":
        del adr["pending"]
    for series in ("snr", "snr2"):
        del adr.get(series, [])[:-1]
    return before


def trouble_texts(body: bytes, *, at: float, recent: list, gateway: str, started: float,
                  gateway_info: Callable[[str], tuple[str, float | None]] | None = None) -> list[str]:
    """History lines for what a node says went wrong, joined with what RadioHA saw of it.

    recent: [uplink counter, gateway] of the session the trouble was in. gateway: the one that hears the node now.
    """
    if len(body) < 20 or body[0] != 1:
        return []
    lora, restart, missed, was, now, joins = body[1] & 1, body[2], body[3], body[4], body[5], body[6]
    sent, since, gap = int.from_bytes(body[7:9], "little"), int.from_bytes(body[9:13], "little"), int.from_bytes(body[13:17], "little")
    rssi, snr = int.from_bytes(body[17:18], "little", signed=True), int.from_bytes(body[18:19], "little", signed=True)
    rejoin = body[19]

    def name(key: str) -> str:
        return gateway_info(key)[0] if gateway_info else key

    lines = []
    if restart:
        lines.append(f"The device says it restarted: {_RESET_REASONS.get(restart, f'reason {restart}')}")
    if not missed and not rejoin:
        return lines
    known = gap != 0xFFFFFFFF
    parts = [f"Back in contact after {_span(gap)} without an answer" if known else "Back in contact after missed answers"]
    told = []
    if missed:
        told.append(f"{_plural(missed, 'check')} went unanswered")
    if lora and missed and was != now and 1 <= was <= _WIDE_DR and 1 <= now <= _WIDE_DR:
        rates = {_WIDE_DR: "SF8 at 500 kHz"}
        told.append(f"it {'slowed' if now < was else 'went'} from {rates.get(was, f'SF{10 - was}')}"
                    f" to {rates.get(now, f'SF{10 - now}')}")
    if rejoin:
        told.append(f"it joined again after {_plural(max(1, joins), 'request')}"
                    + (" because its key was dropped" if rejoin == 2 else ""))
    if rssi != -128:
        told.append(f"it now hears the gateway at {rssi} dBm, SNR {snr} dB")
    parts.append("The device says: " + ", ".join(told))
    if sent and sent <= _RECENT:
        heard = sum(1 for counter, _ in recent if since <= counter < since + sent)
        down = known and started > at - gap
        meaning = (f": Home Assistant was down or starting then (it came up {_span(at - started)} ago)" if down and heard < sent
                   else ": nothing from the device reached a gateway" if heard == 0
                   else ": they arrived, so it was the answers that did not get back to it" if heard == sent else "")
        parts.append(f"RadioHA heard {heard} of the {_plural(sent, 'message')} it sent in that time{meaning}")
    before = next((seen for counter, seen in reversed(recent) if counter < since), None)
    if before and before != gateway:
        last = gateway_info(before)[1] if gateway_info else None
        state = "" if last is None else (f" {name(before)} is online" if at - last < 180
                                         else f" {name(before)} was last heard from {_span(at - last)} ago")
        parts.append(f"Before, it was heard best through {name(before)}; now through {name(gateway)}.{state}".rstrip("."))
    elif before:
        parts.append(f"Heard through {name(gateway)} before and after")
    lines.append(". ".join(parts))
    return lines


def _data_downlink(session: dict, counter: int, ack: bool, application: tuple[int, bytes] | None,
                   options: bytes = b"", *, confirmed: bool = False, adr: bool = False) -> bytes:
    address = session["address"].to_bytes(4, "little")
    control = (0x80 if adr else 0) | (0x20 if ack else 0) | len(options)
    header = b"\xa0" if confirmed else b"\x60"
    body = header + address + bytes([control]) + (counter & 0xFFFF).to_bytes(2, "little") + options
    if application is not None:
        port, payload = application
        body += bytes([port]) + _crypt_data(bytes.fromhex(session["app_key"]), payload, address, counter, 1)
    return body + _data_mic(bytes.fromhex(session["nwk_key"]), body, counter, 1)


def _uplink_counter(payload: bytes, session: dict) -> int | None:
    last = session["fcnt"]
    low = int.from_bytes(payload[6:8], "little")
    counter = low if last < 0 else ((last & ~0xFFFF) | low)
    if last >= 0 and counter < last:
        counter += 65536
    repeat = counter == last and payload[0] == 0x80 and payload[-4:].hex() == session.get("last_mic")
    if (counter <= last and not repeat) or counter - last > _MAX_FCNT_GAP or counter > 0xFFFFFFFF:
        return None
    body = payload[:-4]
    if 8 + (payload[5] & 15) > len(body):
        return None
    if session.get("lorawan11"):
        # LoRaWAN 1.1 uplink: the metadata-free MIC half is cmacF = AES-CMAC(FNwkSIntKey, B0 | msg)[0:2],
        # carried in MIC bytes [2:4]. _data_mic already builds exactly that B0 block, so its first two bytes
        # are cmacF. (A listen-only device never needs the cmacS half, which would require TxDr/TxCh.)
        cmac_f = _data_mic(bytes.fromhex(session["fnwksint_key"]), body, counter, 0)
        return counter if compare_digest(payload[-2:], cmac_f[:2]) else None
    expected = _data_mic(bytes.fromhex(session["nwk_key"]), body, counter, 0)
    return counter if compare_digest(payload[-4:], expected) else None


@dataclass(frozen=True)
class HeardJoin:
    request: JoinRequest
    eui: str
    reception: Reception
    seen_at: float
    received: float
    sub_band: int | None


_COLLECT_S = 0.2          # wait this long for other gateways' copies of an uplink before answering it
_SAME_AIR_S = 1.5         # a device cannot repeat a frame sooner than this, so the same bytes are the same transmission
_COPY_KEEP_S = 10


def _plan_sub_band(plan: str):
    """(valid, sub-band) for a gateway's channel plan."""
    match = re.fullmatch(r"US915(?: sub-band ([1-8]))?", plan or "", flags=re.I)
    return match is not None, int(match[1]) if match and match[1] else None


def _class_a_windows(reception: Reception, delay: int):
    channel = _us915_channel(reception.frequency_hz)
    rate = _UPLINK_DR.get(reception.data_rate)
    if channel is not None and rate is not None:
        yield delay, 923_300_000 + (channel % 8) * 600_000, max(7, 10 - rate)
    yield delay + 1, 923_300_000, 12


class JoinManager:
    """Keep RF sightings ephemeral and persist approvals and session keys privately."""

    def __init__(self, gateways: dict, state: dict, save: Callable[[dict], Awaitable[None]],
                 transmit: Callable[[str, str | None, dict], Awaitable[str]], changed: Callable[[], None]) -> None:
        self._plans = {eui: settings["channel_plan"] for eui, settings in gateways.items()}
        self._power = {eui: settings.get("tx_power", 14) for eui, settings in gateways.items()}
        self._save = save
        self._transmit = transmit
        self._changed = changed
        self._data = state
        self._links: set[str] = set()      # gateways heard carrying LoRaWAN over another radio
        self._wide_heard: dict[str, float] = {}   # gateways seen to hear the 500 kHz uplink channel, and when
        self._heard: dict[str, HeardJoin] = {}
        # One radio transmission as each gateway received it: payload -> [(gateway EUI, reception, arrival)].
        self._copies: dict[bytes, list[tuple[str, Reception, float]]] = {}
        self._progress: dict[str, tuple[str, str | None]] = {}
        self._joining: set[str] = set()
        self._downlinks: set[str] = set()
        self._frames: dict[str, deque] = {}
        # Where each device was last heard best: DevEUI -> (gateway EUI, the gateway's address).
        self._routes: dict[str, tuple[str, str | None]] = {}
        self._signals: dict[str, float | None] = {}
        self._tasks: set[asyncio.Task] = set()
        self._lock = asyncio.Lock()
        self._closed = False
        self.updates = None                # firmware updates over the radio (lorawan_ota.Updates)
        self.node_schema = None            # DevEUI -> fingerprint of the sensor list RadioHA holds for it, set by the hub
        self._list_asked: dict[str, float] = {}   # nodes asked to send their sensor list again, and when
        self.gateway_info = None           # gateway key -> (name, when it was last heard from), set by the hub
        self._started = time.time()

    def set_gateway(self, eui: str, channel_plan: str, tx_power: int = 14) -> None:
        """Add a packet-forwarder gateway, or change its channel plan, while running."""
        self._plans[eui] = channel_plan
        self._power[eui] = tx_power

    def remove_gateway(self, eui: str) -> None:
        self._plans.pop(eui, None)
        self._power.pop(eui, None)

    @staticmethod
    def _is_link(eui: str) -> bool:
        return re.fullmatch(r"[0-9a-f]{16}", eui) is None

    def _key(self, eui: str) -> str:
        """The gateway's key in the rest of RadioHA."""
        return eui if self._is_link(eui) else f"lorawan-{eui}"

    def _usable(self, eui: str) -> bool:
        return self._is_link(eui) or _plan_sub_band(self._plans.get(eui, ""))[0]

    def view(self) -> list[dict]:
        cutoff = time.time() - _PENDING_SECONDS
        devices = self._data.get("devices", {})
        visible = {eui: heard for eui, heard in self._heard.items() if heard.seen_at >= cutoff}
        rows = []
        for eui in visible.keys() | devices.keys():
            heard = visible.get(eui)
            device = devices.get(eui, {})
            status, error = self._progress.get(eui, ("", None))
            session = device.get("active")
            best = self._heard_copies(heard)[0] if heard else None
            gateway = best[0] if best else device["gateway"]
            rows.append({"dev_eui": eui, "join_eui": device.get("join_eui") or (heard.request.join_eui if heard else None),
                         "manufacturer_hint": lorawan_sensecap.manufacturer_hint(eui),
                         "profile": device.get("profile"),
                         "open_key": device.get("root_key") == OPEN_KEY.hex() if device
                         else heard.request.authentic(OPEN_KEY),
                         "key_origin": device.get("key_origin"),
                         "gateway": self._key(gateway), "seen_at": heard.seen_at if heard else None,
                         "rssi": best[1].rssi if best else None,
                         "status": status or ("joined" if session else "ready" if device else "pending"),
                         "dev_addr": f"{session['address']:08X}" if session else None,
                         "error": error})
        return sorted(rows, key=lambda row: row["seen_at"] or 0, reverse=True)

    async def async_approve(self, dev_eui: str, gateway: str, app_key: str | None, profile: str | None = None) -> None:
        if not app_key:
            # No key given: allowed only for a device that proves it uses the open key.
            heard = self._heard.get(dev_eui)
            if heard is not None and not heard.request.authentic(OPEN_KEY):
                raise ValueError("This device does not use the open key. Enter its AppKey.")
            app_key = OPEN_KEY.hex()
        if re.fullmatch(r"[0-9a-fA-F]{32}", app_key) is None:
            raise ValueError("Enter the 32 hexadecimal characters of the AppKey.")
        async with self._lock:
            heard = self._heard.get(dev_eui)
            devices = self._data.get("devices", {})
            if dev_eui in devices:
                return
            heard_by = {self._key(eui) for eui, _, _ in self._heard_copies(heard)} if heard else set()
            if heard is None or gateway not in heard_by or time.time() - heard.seen_at > _PENDING_SECONDS:
                raise ValueError("Press the sensor’s User button to capture a fresh join request.")
            if not heard.request.authentic(bytes.fromhex(app_key)):
                raise ValueError("The AppKey does not match the captured join request.")
            if profile is not None and profile not in self._profile_catalog():
                raise ValueError("Unknown LoRaWAN device profile.")
            data = deepcopy(self._data)
            data.setdefault("devices", {})[dev_eui] = {
                "join_eui": heard.request.join_eui, "root_key": app_key.lower(), "gateway": heard.eui, "nonces": [],
            }
            if profile is not None:
                data["devices"][dev_eui]["profile"] = profile
            await self._commit(data)
        self._changed()
        self._queue_join(self._heard.get(dev_eui, heard))

    async def async_register(self, dev_eui: str, app_key: str, join_eui: str | None = None,
                             profile: str | None = None) -> None:
        """Add a device from its label before it has been heard. It joins the first time it asks."""
        dev_eui = re.sub(r"[\s:-]", "", dev_eui).upper()
        join_eui = re.sub(r"[\s:-]", "", join_eui).upper() if join_eui else None
        app_key = re.sub(r"[\s:-]", "", app_key or "").lower()
        if re.fullmatch(r"[0-9A-F]{16}", dev_eui) is None:
            raise ValueError("Enter the 16 hexadecimal characters of the DevEUI.")
        if join_eui is not None and re.fullmatch(r"[0-9A-F]{16}", join_eui) is None:
            raise ValueError("Enter the 16 hexadecimal characters of the JoinEUI, or leave it empty.")
        if re.fullmatch(r"[0-9a-f]{32}", app_key) is None:
            raise ValueError("Enter the 32 hexadecimal characters of the AppKey.")
        if profile is not None and profile not in self._profile_catalog():
            raise ValueError("Unknown LoRaWAN device profile.")
        async with self._lock:
            if dev_eui in self._data.get("devices", {}):
                raise ValueError("This device is already added.")
            data = deepcopy(self._data)
            device = data.setdefault("devices", {})[dev_eui] = {
                "join_eui": join_eui, "root_key": app_key, "gateway": "", "nonces": []}
            if profile is not None:
                device["profile"] = profile
            await self._commit(data)
        self._changed()
        if (heard := self._heard.get(dev_eui)) is not None:
            self._queue_join(heard)

    async def async_register_abp(self, dev_eui: str, dev_addr: str, nwk_key: str, app_key: str,
                                 join_eui: str | None = None, profile: str | None = None, *,
                                 fnwksint_key: str | None = None, snwksint_key: str | None = None,
                                 lorawan11: bool = False, model: str | None = None) -> None:
        """Add a device by its ABP session keys. It never joins: RadioHA seeds the session now and decrypts the
        device's uplinks from the first one it hears. Marked listen-only, so RadioHA never answers it or asks it to
        change rate or channel - the match for a single-channel "lite" gateway and for devices (YoLink) that only
        ever use ABP. For a 1.0.x device the NwkSKey and AppSKey are both the AppKey.

        A LoRaWAN 1.1 device (YoLink) uses derived split session keys: pass lorawan11=True with fnwksint_key
        (FNwkSIntKey, which authenticates the uplink MIC), the NwkSEncKey as nwk_key, and the AppSKey as app_key;
        snwksint_key (SNwkSIntKey) is stored for completeness but unused while listen-only. When model is given and
        profile is not, the decoder is selected from the model number automatically."""
        dev_eui = re.sub(r"[\s:-]", "", dev_eui).upper()
        dev_addr = re.sub(r"[\s:-]", "", dev_addr or "").upper()
        join_eui = re.sub(r"[\s:-]", "", join_eui).upper() if join_eui else None
        nwk_key = re.sub(r"[\s:-]", "", nwk_key or "").lower()
        app_key = re.sub(r"[\s:-]", "", app_key or "").lower()
        fnwksint_key = re.sub(r"[\s:-]", "", fnwksint_key or "").lower()
        snwksint_key = re.sub(r"[\s:-]", "", snwksint_key or "").lower()
        if re.fullmatch(r"[0-9A-F]{16}", dev_eui) is None:
            raise ValueError("Enter the 16 hexadecimal characters of the DevEUI.")
        if re.fullmatch(r"[0-9A-F]{8}", dev_addr) is None:
            raise ValueError("Enter the 8 hexadecimal characters of the DevAddr.")
        if re.fullmatch(r"[0-9a-f]{32}", nwk_key) is None:
            raise ValueError("Enter the 32 hexadecimal characters of the NwkSKey.")
        if re.fullmatch(r"[0-9a-f]{32}", app_key) is None:
            raise ValueError("Enter the 32 hexadecimal characters of the AppSKey.")
        if lorawan11 and re.fullmatch(r"[0-9a-f]{32}", fnwksint_key) is None:
            raise ValueError("Enter the 32 hexadecimal characters of the FNwkSIntKey.")
        if snwksint_key and re.fullmatch(r"[0-9a-f]{32}", snwksint_key) is None:
            raise ValueError("Enter the 32 hexadecimal characters of the SNwkSIntKey.")
        if join_eui is not None and re.fullmatch(r"[0-9A-F]{16}", join_eui) is None:
            raise ValueError("Enter the 16 hexadecimal characters of the JoinEUI, or leave it empty.")
        if profile is None and model:
            profile = self._profile_for_model(model)
        if profile is not None and profile not in self._profile_catalog():
            raise ValueError("Unknown LoRaWAN device profile.")
        async with self._lock:
            if dev_eui in self._data.get("devices", {}):
                raise ValueError("This device is already added.")
            data = deepcopy(self._data)
            active = {"address": int(dev_addr, 16), "nwk_key": nwk_key, "app_key": app_key, "fcnt": -1}
            if lorawan11:
                active["lorawan11"] = True
                active["fnwksint_key"] = fnwksint_key
                if snwksint_key:
                    active["snwksint_key"] = snwksint_key
            device = data.setdefault("devices", {})[dev_eui] = {
                "join_eui": join_eui, "root_key": app_key, "gateway": "", "nonces": [],
                "abp": True, "listen_only": True, "active": active}
            if dev_eui.startswith(YOLINK_OUI):
                device["vendor"] = "yolink"
            if profile is not None:
                device["profile"] = profile
            if model:
                device["device_type"] = str(model)
            await self._commit(data)
        self._changed()

    def unadopted_candidates(self, frames) -> list[dict]:
        """Heard uplink DevAddrs that match no adopted (or offered) session, newest first, capped at 50.

        An ABP device (YoLink) never joins, so RadioHA hears its DevAddr in the clear but holds no keys for it.
        The onboarding panel lists these so such a device can be adopted by its AppKey (adopt_by_key). 'frames' is
        the heard-traffic pool (lorawan_traffic packet dicts); the manager stays decoupled from the hub.

        A heard data uplink carries only a DevAddr, never the DevEUI whose OUI names the maker, so 'vendor' is
        always None here and the panel shows these as "Unknown LoRaWAN". A device earns the YoLink tag only once
        it is adopted and its DevEUI OUI is known (async_register_abp sets vendor="yolink").

        Each row also carries the limited, undecrypted detail the panel's details drawer shows for an unknown
        device: the newest frame's envelope ('last_frame': type/port/counter/flags/MIC and the still-encrypted
        'frm_payload' plus the raw 'data' hex), its data rate, size and airtime, and 'heard', the per-gateway
        RSSI/SNR of that frame. 'gateways' stays the count of distinct gateways across all of its frames.
        """
        known = {session["address"] for device in self._data.get("devices", {}).values()
                 for stage in ("active", "offered") if (session := device.get(stage)) is not None}
        groups: dict[str, dict] = {}
        for packet in frames or ():
            if packet.get("dir") != "up":
                continue
            frame = packet.get("frame") or {}
            dev_addr = frame.get("dev_addr")
            if not dev_addr or "fcnt" not in frame:
                continue
            try:
                address = int(dev_addr, 16)
            except ValueError:
                continue
            if address in known:
                continue
            at = packet.get("at") or 0
            seen = [copy.get("gateway") for copy in packet.get("gateways", []) if copy.get("gateway")]
            group = groups.get(dev_addr)
            if group is None:
                group = groups[dev_addr] = {"dev_addr": dev_addr, "fcnt": frame["fcnt"], "frames": 0,
                                            "rssi": None, "snr": None, "gateways": set(), "last_seen": 0,
                                            "first_seen": at, "frequency_hz": None, "data_rate": None,
                                            "size": None, "airtime_ms": None, "heard": [], "last_frame": None,
                                            "vendor": None}
            group["frames"] += 1
            group["gateways"].update(seen)
            group["first_seen"] = min(group["first_seen"] or at, at)
            if at >= group["last_seen"]:
                copies = packet.get("gateways") or []
                group.update(fcnt=frame["fcnt"], last_seen=at, frequency_hz=packet.get("frequency_hz"),
                             rssi=copies[0].get("rssi") if copies else None,
                             snr=copies[0].get("snr") if copies else None,
                             data_rate=packet.get("data_rate"), size=packet.get("size"),
                             airtime_ms=packet.get("airtime_ms"),
                             heard=[{"gateway": copy.get("gateway"), "rssi": copy.get("rssi"),
                                     "snr": copy.get("snr")} for copy in copies],
                             last_frame={"type": frame.get("type"), "mhdr": frame.get("mhdr"),
                                         "confirmed": "Confirmed" in (frame.get("type") or ""),
                                         "fport": frame.get("fport"), "adr": frame.get("adr"),
                                         "ack": frame.get("ack"), "mic": frame.get("mic"),
                                         "frm_payload": frame.get("frm_payload"), "data": packet.get("data")})
        rows = sorted(groups.values(), key=lambda row: row["last_seen"], reverse=True)[:50]
        for row in rows:
            row["gateways"] = len(row["gateways"])
        return rows

    async def adopt_by_key(self, dev_eui: str, app_key: str, *, device_type: str | None = None,
                           join_eui: str | None = None, model: str | None = None, frames=None) -> dict:
        """Adopt an ABP device (YoLink) that RadioHA has heard but cannot tie to a DevEUI.

        RadioHA hears the device's uplinks in the clear (DevAddr visible) but holds no keys, so it cannot decrypt
        them. The user retrieves the AppKey with an external tool; this scans the heard-traffic pool for an uplink
        whose MIC that key authenticates, which reveals the DevAddr, then registers the device ABP with it. For
        YoLink the NwkSKey and AppSKey are both the AppKey. 'frames' is the heard-traffic pool (an iterable of
        lorawan_traffic packet dicts), passed in so the manager stays decoupled from the hub. Only the low 16 bits
        of the frame counter are on the air; the full counter is reconstructed by trying high halves in turn. The
        AppKey hex is never logged or returned.
        """
        dev_eui = re.sub(r"[\s:-]", "", dev_eui or "").upper()
        app_key = re.sub(r"[\s:-]", "", app_key or "").lower()
        join_eui = re.sub(r"[\s:-]", "", join_eui).upper() if join_eui else None
        if (re.fullmatch(r"[0-9A-F]{16}", dev_eui) is None or re.fullmatch(r"[0-9a-f]{32}", app_key) is None
                or (join_eui is not None and re.fullmatch(r"[0-9A-F]{16}", join_eui) is None)):
            return {"adopted": False, "dev_eui": dev_eui, "reason": "bad_key"}
        if dev_eui in self._data.get("devices", {}):
            return {"adopted": False, "dev_eui": dev_eui, "reason": "already_added"}
        key = bytes.fromhex(app_key)
        known = {session["address"] for device in self._data.get("devices", {}).values()
                 for stage in ("active", "offered") if (session := device.get(stage)) is not None}
        matched: dict[str, int] = {}
        had_uplinks = False
        groups: dict[str, list] = {}
        for packet in frames or ():
            if packet.get("dir") != "up":
                continue
            frame = packet.get("frame") or {}
            dev_addr = frame.get("dev_addr")
            if not dev_addr or "fcnt" not in frame:
                continue
            try:
                address = int(dev_addr, 16)
                payload = bytes.fromhex(packet["data"])
            except (KeyError, ValueError):
                continue
            if len(payload) < 12 or address in known:
                continue
            # A frame from a testable, not-yet-adopted address. (Frames from already-adopted addresses are
            # skipped above and do not count, so a pool holding only those yields "no_frames", not "no_match".)
            had_uplinks = True
            groups.setdefault(dev_addr, []).append((payload[:-4], payload[-4:], frame["fcnt"]))
        for dev_addr, uplinks in groups.items():
            # Only the low 16 bits of the counter are on the air; _data_mic needs the full 32. A device
            # power-cycled during the key read restarts its counter low, so the high half is 0 — try that for
            # every heard frame first (one CMAC each). Only if none match does a device with a high lifetime
            # counter need the full 16-bit high-half search, done once on its newest frame and short-circuited
            # on the first hit. _data_mic is called directly to bypass _uplink_counter's FCnt-gap guard.
            hits = sum(1 for body, mic, fcnt16 in uplinks
                       if compare_digest(mic, _data_mic(key, body, fcnt16, 0)))
            if not hits:
                body, mic, fcnt16 = uplinks[-1]
                if any(compare_digest(mic, _data_mic(key, body, fcnt16 + (high << 16), 0))
                       for high in range(1, 0x10000)):
                    hits = 1
            if hits:
                matched[dev_addr] = hits
        if not had_uplinks:
            return {"adopted": False, "dev_eui": dev_eui, "reason": "no_frames"}
        if not matched:
            return {"adopted": False, "dev_eui": dev_eui, "reason": "no_match"}
        if len(matched) > 1:
            return {"adopted": False, "dev_eui": dev_eui, "reason": "multiple_matches"}
        dev_addr, frames_matched = next(iter(matched.items()))
        # device_type is a free label from the key tool (e.g. "YS7804 YoLink"); its model token auto-selects a
        # decoder when the catalog has one (async_register_abp -> _profile_for_model), and it is kept for display.
        # (This 1.0.x-MIC adoption path matches only single-key devices; a 1.1 YoLink is registered with its
        # derived keys via async_register_abp(lorawan11=True) instead.)
        await self.async_register_abp(dev_eui, dev_addr, nwk_key=app_key, app_key=app_key, join_eui=join_eui,
                                      model=model or (device_type.split()[0] if device_type else None))
        if device_type:
            async with self._lock:
                data = deepcopy(self._data)
                device = data.get("devices", {}).get(dev_eui)
                if device is not None:
                    device["device_type"] = str(device_type)
                    await self._commit(data)
        return {"adopted": True, "dev_eui": dev_eui, "dev_addr": dev_addr, "frames_matched": frames_matched}

    def _log(self, dev_eui: str, kind: str, **fields) -> None:
        """Remember a frame for the device's frame log."""
        log = self._frames.get(dev_eui)
        if log is None:
            log = self._frames[dev_eui] = deque(maxlen=_FRAME_LOG)
        log.append({"at": time.time(), "kind": kind, **{name: value for name, value in fields.items() if value is not None}})

    def frames(self, dev_eui: str) -> list[dict]:
        """The device's recent frames, newest first."""
        return list(reversed(self._frames.get(dev_eui, ())))

    @staticmethod
    def _command_view(command: dict) -> dict:
        view = {key: command[key] for key in ("id", "fport", "payload", "confirm", "status", "error", "tries",
                                              "queued_at", "synced_at", "finished_at") if key in command}
        view["id"] = str(view["id"])     # too large for a JavaScript number
        return view

    def downlink_view(self, dev_eui: str) -> dict | None:
        """Commands waiting for a device, the one in hand, and those finished."""
        device = self._data.get("devices", {}).get(dev_eui)
        if device is None or "active" not in device:
            return None
        session = device["active"]
        current = device.get("formatter_request")
        return {"current": self._command_view(current) if current else None,
                "queue": [self._command_view(command) for command in device.get("downlinks", [])],
                "log": [self._command_view(command) for command in reversed(device.get("downlink_log", []))],
                "class_c": bool(device.get("class_c")), "max_bytes": lorawan_codec.MAX_DOWNLINK,
                "uplink_counter": session["fcnt"], "downlink_counter": session.get("next_down_counter", 0),
                "dev_addr": f"{session['address']:08X}", "join_eui": device.get("join_eui"),
                "joins": len(device.get("nonces", [])),
                "reset_seen": device.get("reset_seen"),
                "reprovision_mode": self._reprovision_mode(device)}

    @staticmethod
    def _command_done(command: dict) -> bool:
        return command["status"] in ("acknowledged", "failed") or (command["status"] == "sent" and not command.get("confirm"))

    def _promote(self, device: dict) -> dict | None:
        """Take the next waiting command once the one in hand is finished. Returns the command in hand."""
        current = device.get("formatter_request")
        waiting = device.get("downlinks")
        if waiting and (current is None or self._command_done(current)):
            if current is not None:
                log = device.setdefault("downlink_log", [])
                log.append({**current, "finished_at": current.get("synced_at", time.time())})
                del log[:-_DOWNLINK_LOG]
            current = device["formatter_request"] = waiting.pop(0)
            if not waiting:
                del device["downlinks"]
        return current

    async def async_queue_downlink(self, dev_eui: str, fport: int, payload: str, confirm: bool) -> None:
        """Queue application bytes for a device. They go out after its next uplink, or at once to a Class C device."""
        text = re.sub(r"[\s:,-]|0x", "", payload or "")
        if re.fullmatch(r"(?:[0-9a-fA-F]{2})*", text) is None:
            raise ValueError("Enter the payload as hexadecimal bytes, such as 01 0A FF.")
        body = bytes.fromhex(text)
        if not 1 <= fport <= 223:
            raise ValueError("Choose a port from 1 to 223.")
        if len(body) > lorawan_codec.MAX_DOWNLINK:
            raise ValueError(f"A downlink carries at most {lorawan_codec.MAX_DOWNLINK} bytes.")
        async with self._lock:
            data = deepcopy(self._data)
            device = data.get("devices", {}).get(dev_eui)
            if device is None or "active" not in device:
                raise ValueError("This device has no active LoRaWAN session.")
            waiting = device.setdefault("downlinks", [])
            if len(waiting) >= _DOWNLINK_QUEUE:
                raise ValueError(f"{_DOWNLINK_QUEUE} commands are already waiting for this device.")
            self._last_id = max(time.time_ns(), getattr(self, "_last_id", 0) + 1)   # unique within a burst
            waiting.append({"fport": fport, "payload": body.hex(), "status": "queued", "id": self._last_id,
                            "confirm": bool(confirm), "queued_at": time.time()})
            self._promote(device)
            await self._commit(data)
            class_c = bool(device.get("class_c"))
        if class_c:
            self._spawn(self._send_class_c(dev_eui))

    async def async_cancel_downlink(self, dev_eui: str, command_id: str) -> None:
        """Drop a command that has not been sent."""
        async with self._lock:
            data = deepcopy(self._data)
            device = data.get("devices", {}).get(dev_eui)
            if device is None:
                raise ValueError("Unknown LoRaWAN device.")
            waiting = device.get("downlinks", [])
            kept = [command for command in waiting if str(command["id"]) != command_id]
            current = device.get("formatter_request")
            if len(kept) != len(waiting):
                device["downlinks"] = kept
                if not kept:
                    del device["downlinks"]
            elif current and str(current["id"]) == command_id and current["status"] == "queued":
                del device["formatter_request"]
                self._promote(device)
            else:
                raise ValueError("That command has already been sent.")
            await self._commit(data)

    async def async_set_class_c(self, dev_eui: str, class_c: bool) -> None:
        """Mark a mains-powered device that listens all the time, so commands reach it without waiting for an uplink."""
        async with self._lock:
            data = deepcopy(self._data)
            device = data.get("devices", {}).get(dev_eui)
            if device is None or "active" not in device:
                raise ValueError("This device has no active LoRaWAN session.")
            if class_c:
                device["class_c"] = True
            else:
                device.pop("class_c", None)
            await self._commit(data)
        if class_c:
            self._spawn(self._send_class_c(dev_eui))

    async def async_reset_counters(self, dev_eui: str) -> None:
        """Accept the device's next uplink whatever its counter: for a device that lost its counters but kept its keys."""
        async with self._lock:
            data = deepcopy(self._data)
            device = data.get("devices", {}).get(dev_eui)
            if device is None or "active" not in device:
                raise ValueError("This device has no active LoRaWAN session.")
            device["active"]["fcnt"] = -1
            device["active"].pop("last_mic", None)
            await self._commit(data)
        self._log(dev_eui, "counters_reset")

    async def _note_reset_seen(self, dev_eui: str, request: JoinRequest, eui: str) -> None:
        """Record that a private device was heard re-joining on the open key, so its card can offer a reset. This is
        only a hint, never an action: the open key is public, so the join could be anyone who knows the DevEUI."""
        async with self._lock:
            data = deepcopy(self._data)
            device = data.get("devices", {}).get(dev_eui)
            if device is None or device["root_key"] == OPEN_KEY.hex():
                return
            previous = device.get("reset_seen")
            device["reset_seen"] = {"at": time.time(), "gateway": self._key(eui), "nonce": request.nonce}
            if not previous or time.time() - previous.get("at", 0) > 300:
                _event(device, dev_eui, "Heard a join on the open key for this device, which holds a private key. If "
                       "you reset or reflashed it, re-provision it; otherwise ignore this - the open key is public.",
                       warn=True)
            await self._commit(data)
        self._changed()
        self._log(dev_eui, "reset_seen", gateway=self._key(eui), nonce=request.nonce)

    async def async_reprovision(self, dev_eui: str) -> None:
        """Accept that this device was reset: drop its private key back to the open key and clear its join nonces,
        keeping its history and entities. It agrees a new key over the air on its next join. Do this only for a
        device you reset yourself - the open key is public, so a device re-joining on it could be anyone who knows
        the DevEUI."""
        async with self._lock:
            data = deepcopy(self._data)
            device = data.get("devices", {}).get(dev_eui)
            if device is None:
                raise ValueError("Unknown LoRaWAN device.")
            device["root_key"] = OPEN_KEY.hex()
            device.pop("key_origin", None)
            device.pop("key_exchange", None)
            device["nonces"] = []
            device.pop("reset_seen", None)
            _event(device, dev_eui, "Re-provisioned after a reset: back on the open key to agree a new key")
            await self._commit(data)
        self._heard.pop(dev_eui, None)
        self._changed()
        self._log(dev_eui, "reprovisioned")

    async def async_set_reprovision_mode(self, dev_eui: str, mode: str) -> None:
        """Choose how a reset of this device is handled: 'manual' (secure, the default: a reset is a button the user
        presses) or 'auto' (insecure: RadioHA re-provisions it by itself)."""
        if mode not in ("manual", "auto"):
            raise ValueError("Choose manual or automatic re-provisioning.")
        async with self._lock:
            data = deepcopy(self._data)
            device = data.get("devices", {}).get(dev_eui)
            if device is None:
                raise ValueError("Unknown LoRaWAN device.")
            if mode == "auto":
                device["reprovision_mode"] = "auto"
            else:
                device.pop("reprovision_mode", None)
            await self._commit(data)
        self._changed()

    async def _send_class_c(self, dev_eui: str) -> None:
        """Send the command in hand now, in the window a Class C device keeps open."""
        try:
            route = self._routes.get(dev_eui)
            async with self._lock:
                data = deepcopy(self._data)
                device = data.get("devices", {}).get(dev_eui)
                session = device.get("active") if device else None
                command = self._promote(device) if session and device.get("class_c") else None
                if command is None or command["status"] != "queued" or dev_eui in self._downlinks:
                    return
                if route is None:
                    command["error"] = "Waiting for the device's next uplink to learn which gateway reaches it."
                    await self._commit(data)
                    return
                counter = session.get("next_down_counter", 0)
                if counter > 0xFFFFFFFF:
                    return
                address = session["address"]
                confirmed = bool(command.get("confirm"))
                payload = _data_downlink(session, counter, False, (command["fport"], bytes.fromhex(command["payload"])),
                                         confirmed=confirmed)
                session["next_down_counter"] = counter + 1
                self._downlinks.add(dev_eui)
                await self._commit(data)
            try:
                eui, source_ip = route
                if self._is_link(eui):
                    result = await self._transmit(eui, None, {"link": payload})
                else:
                    result = await self._transmit(eui, source_ip, {
                        "imme": True, "freq": _RX2_HZ / 1e6, "rfch": 0, "powe": self.power(eui), "modu": "LORA",
                        "datr": f"SF{_RX2_SF}BW500", "codr": "4/5", "ipol": True, "ncrc": True,
                        "size": len(payload), "data": base64.b64encode(payload).decode()})
                self._log(dev_eui, "downlink", counter=counter, fport=command["fport"], size=len(payload),
                          confirmed=confirmed, gateway=self._key(eui), result=result, window="class C")
                await self._mark_request_result(dev_eui, address, "formatter_request", command["id"], result)
                self._changed()
            finally:
                self._downlinks.discard(dev_eui)
        except Exception:
            _LOGGER.exception("Could not send the Class C downlink for %s", dev_eui)

    def joined_devices(self):
        """Yield confirmed sessions with only the metadata needed by the device tracker."""
        for dev_eui, device in self._data.get("devices", {}).items():
            if (session := device.get("active")) is not None:
                yield dev_eui, session["address"], session.get("last_reception"), session.get("uplinks", 0)

    @staticmethod
    def _readings(device: dict) -> dict:
        profile_key = device.get("profile")
        profile = PROFILES.get(profile_key)
        sample = device.get("sample")
        readings = battery.formatter_readings(device.get("formatter_values", {}), profile_key)
        readings.update(device.get("formatter_battery", {}))
        if profile and profile.reports_partial and "profile_readings" in device:
            readings.update(device["profile_readings"])
        elif profile and sample:
            readings.update(_plain(profile.decode(sample["port"], bytes.fromhex(sample["payload"]))))
        if room := device.get("room", {}).get("name"):
            readings["room"] = room
        return readings

    def _profile_catalog(self) -> dict[str, dict]:
        catalog = _DEFAULT_PROFILE_METADATA.copy()
        for key, change in self._data.get("profile_overrides", {}).items():
            if change is None:
                catalog.pop(key, None)
            else:
                catalog[key] = {**catalog.get(key, {}), **change}
        return catalog

    def _profile_for_model(self, model: str | None) -> str | None:
        """The catalog profile key whose model matches (case-insensitively), preferring one with a built-in
        decoder. The key is not derivable from the model (each vendor names its keys its own way), so the
        catalog's model field is scanned. This lets a device's reported model number auto-select its decoder
        at adoption."""
        if not model:
            return None
        want = model.strip().casefold()
        matches = [key for key, entry in self._profile_catalog().items()
                   if (entry.get("model") or "").casefold() == want]
        native = [key for key in matches if key in PROFILES]
        return (native or matches or [None])[0]

    def profile_library(self) -> list[dict]:
        entries = []
        for key, entry in self._profile_catalog().items():
            codec = self._data.get("profile_codecs", {}).get(key, {})
            entries.append({"id": key, "description": "", "deployment_notes": "", **entry, "native": key in PROFILES,
                            "decoder": key in PROFILES or codec.get("decoder", False),
                            "encoder": bool(PROFILES[key].interval or PROFILES[key].encode_command)
                            if key in PROFILES else codec.get("encoder", False),
                            "has_formatter": bool(codec)})
        return sorted(entries, key=lambda entry: (entry["manufacturer"].casefold(), entry["name"].casefold(), entry["model"]))

    def profile_formatter(self, key: str) -> str:
        if key not in self._profile_catalog():
            raise ValueError("The profile does not exist.")
        return self._data.get("profile_codecs", {}).get(key, {}).get("source", "")

    async def async_profile_formatter_sources(self, key: str) -> dict:
        formatter = self.profile_formatter(key)
        native = PROFILES.get(key)
        if native:
            uplink, downlink = await asyncio.to_thread(native_formatter_sources, native)
        else:
            uplink, downlink = lorawan_codec.formatter_sources(formatter)
        return {"formatter": formatter, "uplink": uplink, "downlink": downlink}

    async def async_manage_profile(self, action: str, key: str | None, *, manufacturer: str = "", name: str = "",
                                   model: str = "", description: str | None = None, formatter: str | None = None,
                                   deployment_notes: str | None = None, configuration: str | None = None) -> list[dict]:
        if formatter and key in PROFILES:
            raise ValueError("Create a profile to use a formatter in place of a built-in decoder.")
        if configuration is not None and key in PROFILES:
            raise ValueError("This profile includes built-in configuration fields.")
        definition = lorawan_configuration.parse_definition(configuration) if configuration is not None else None
        codec = await asyncio.to_thread(lorawan_codec.inspect_formatter, formatter) if formatter else None
        async with self._lock:
            catalog = self._profile_catalog()
            if action != "create" and key not in catalog:
                raise ValueError("The profile does not exist.")
            data = deepcopy(self._data)
            changes = data.setdefault("profile_overrides", {})
            if action == "delete":
                if any(device.get("profile") == key for device in data.get("devices", {}).values()):
                    raise ValueError("Choose a different profile for the devices using this profile before deleting it.")
                if key in _DEFAULT_PROFILE_METADATA:
                    changes[key] = None
                else:
                    changes.pop(key)
                data.get("profile_codecs", {}).pop(key, None)
            else:
                metadata = {"manufacturer": manufacturer.strip(), "name": name.strip(), "model": model.strip()}
                if any(not value or len(value) > 100 for value in metadata.values()):
                    raise ValueError("Enter a manufacturer, device name, and model number, up to 100 characters each.")
                if action == "create":
                    key = f"custom-{uuid4().hex}"
                saved = changes.get(key) or {}
                for field, value, label in (("description", description, "Device descriptions"),
                                            ("deployment_notes", deployment_notes, "Deployment notes")):
                    if value is None:
                        if field in saved:
                            metadata[field] = saved[field]
                    else:
                        if len(value) > 1000:
                            raise ValueError(f"{label} can contain up to 1,000 characters.")
                        metadata[field] = value.strip()
                if configuration is not None:
                    metadata["configuration"] = definition
                elif "configuration" in saved:
                    metadata["configuration"] = saved["configuration"]
                changes[key] = metadata
                existing_formatter = data.get("profile_codecs", {}).get(key, {}).get("source", "")
                if formatter is not None and formatter != existing_formatter:
                    codecs = data.setdefault("profile_codecs", {})
                    if codec:
                        codecs[key] = {"source": formatter, **codec}
                    else:
                        codecs.pop(key, None)
                    for device in data.get("devices", {}).values():
                        if device.get("profile") == key:
                            device.pop("formatter_values", None)
                            device.pop("formatter_battery", None)
                            device.pop("formatter_error", None)
                            device.pop("formatter_request", None)
            await self._commit(data)
        return self.profile_library()

    async def async_test_profile(self, key: str | None, formatter: str | None, direction: str, text: str, fport: int,
                                 encoding: str, dry_adc: int | None = None, wet_adc: int | None = None) -> dict:
        source = formatter if formatter is not None else self.profile_formatter(key) if key else ""
        profile = PROFILES.get(key)
        if direction == "decode":
            fport, payload = lorawan_codec.test_uplink(text, fport, encoding)
            if source:
                values = await asyncio.to_thread(lorawan_codec.decode, source, fport, payload)
            elif profile:
                values = profile.decode(fport, payload)
                if not values:
                    raise ValueError("This payload does not match the profile's supported uplink format.")
            else:
                raise ValueError("Choose a profile or import an uplink decoder first.")
            if dry_adc is not None or wet_adc is not None:
                calibration = makerfabs.check_moisture_calibration(dry_adc, wet_adc)
                if type(values.get("soil_adc")) in (int, float):
                    values["soil_moisture_pct"] = makerfabs.moisture_percentage(values["soil_adc"], calibration)
            return {"fPort": fport, "values": values}

        contents = lorawan_codec.test_downlink_data(text)
        if source:
            fport, payload = await asyncio.to_thread(lorawan_codec.encode, source, fport, contents)
        elif profile and profile.encode_command:
            fport, payload = profile.encode_command(contents)
        elif profile and profile.interval:
            setting = profile.interval
            minutes = contents.get("minutes")
            if type(minutes) is not int or not setting.minimum_minutes <= minutes <= setting.maximum_minutes:
                raise ValueError(f"Enter a whole number of minutes between {setting.minimum_minutes} and {setting.maximum_minutes}.")
            fport, payload = setting.port, setting.encode(minutes)
        else:
            raise ValueError("Choose a profile or import a downlink encoder first.")
        return {"fPort": fport, "bytes": list(payload), "hex": payload.hex(" ").upper(),
                "base64": base64.b64encode(payload).decode()}

    def app_view(self, dev_eui: str) -> dict | None:
        device = self._data.get("devices", {}).get(dev_eui)
        if device is None or "active" not in device:
            return None
        profile_id = device.get("profile")
        selected = PROFILES.get(profile_id)
        interval = selected.interval if selected else None
        request = device.get("interval_request")
        readings = self._readings(device)
        interval_request = None
        if request:
            interval_request = {key: request[key] for key in ("minutes", "status", "error", "synced_at") if key in request}
            if (request["status"] == "confirmed" and "synced_at" not in request
                    and readings.get("report_interval_s") == request["minutes"] * 60):
                if sample_at := device.get("sample", {}).get("at"):
                    interval_request["synced_at"] = sample_at
        formatter = self._data.get("profile_codecs", {}).get(device.get("profile"), {})
        command = device.get("formatter_request")
        has_encoder = bool(selected and selected.encode_command) or formatter.get("encoder", False)
        catalog = self.profile_library()
        profile_entry = next((entry for entry in catalog if entry["id"] == profile_id), {})
        definition = profile_entry.get("configuration") if has_encoder else None
        command_view = None
        command_values = None
        if command:
            command_view = {key: command[key] for key in ("fport", "status", "error", "synced_at", "tries") if key in command}
            command_view["max_tries"] = _COMMAND_TRIES if command.get("confirm") else 1
            command_values = command.get("values")
            if profile_id == "qingping_cgp22lh" and command["fport"] == 10:
                interval_values = qingping_interval_fields(bytes.fromhex(command["payload"]))
                command_view.update(interval_values)
                command_values = command_values or interval_values
        return {"profile": profile_id, "profiles": {
                    entry["id"]: f"{entry['manufacturer']} {entry['name']} ({entry['model']})" for entry in catalog
                }, "deployment_notes": profile_entry.get("deployment_notes", ""),
                "model": profile_entry.get("model") or device.get("device_type"),
                "decoded": device.get("formatter_values", {}), "formatter_error": device.get("formatter_error"),
                "formatter_encoder": has_encoder,
                "formatter_request": command_view,
                "configuration": {**definition, "request": {**command_view, "values": command_values} if command_values else None}
                if definition else None,
                "data_rate": self._rate_view(device["active"]),
                "tx_power": self._power_view(device),
                "plugin": self._plugin_view(device, selected, readings),
                "location": self._location_view(device),
                "events": device.get("events", [])[::-1],
                "device_status": self.device_status(dev_eui),
                "reset_seen": device.get("reset_seen"),
                "reprovision_mode": self._reprovision_mode(device),
                "readings": readings, "interval": {
                    "min": interval.minimum_minutes, "max": interval.maximum_minutes,
                    "request": interval_request,
                } if interval else None}

    @staticmethod
    def _plugin_view(device: dict, profile, readings: dict) -> dict | None:
        """The device's own settings and buttons, as its plugin declares them, and where each change stands."""
        if profile is None or not (profile.settings or profile.actions):
            return None
        plugin = device.get("plugin", {})
        reported, told_at = plugin.get("reported", {}), plugin.get("told_at", {})
        current = device.get("formatter_request")
        open_commands = [*reversed(device.get("downlinks", [])), *([current] if current else [])]
        commands = [*open_commands, *reversed(device.get("downlink_log", []))]
        wanted = {}
        for name, value in plugin.get("wanted", {}).items():
            command = next((command for command in commands
                            if name in command.get("settings", {}) and command["settings"][name] == value), None)
            state = command["status"] if command else "queued"
            if state == "acknowledged" and told_at.get(name, 0) > command.get("synced_at", 0):
                state = "differs"       # the device has reported since, and still says something else
            wanted[name] = {"value": value, "state": state, "tries": command.get("tries", 1) if command else 1}
        busy = {command["action"] for command in open_commands
                if command.get("action") and command["status"] in ("queued", "sent")}
        return {"fields": list(profile.settings), "editable": profile.encode_settings is not None,
                "actions": [{"name": action["name"], "label": action["label"], "help": action.get("help", ""),
                             "pending": action["name"] in busy} for action in profile.actions],
                "reported": reported, "reported_at": plugin.get("reported_at"), "wanted": wanted,
                "max_tries": _COMMAND_TRIES, "wait_s": readings.get("report_interval_s"),
                "history": plugin.get("history", [])[::-1]}

    def _location_view(self, device: dict) -> dict | None:
        """The room a tracker is in, the transmitters it last heard, and every transmitter the user has named."""
        scan, room = device.get("scan"), device.get("room")
        if not scan and not room:
            return None
        named = self._data.get("places", {})
        return {"room": {key: room[key] for key in ("name", "since", "seen_at", "pending") if key in room} if room else None,
                "scan": {"at": scan["at"], "seen": [{**entry, "name": named.get(entry["mac"], {}).get("name"),
                                                      "offset": named.get(entry["mac"], {}).get("offset", 0)}
                                                     for entry in scan["seen"]]} if scan else None,
                "history": room.get("history", [])[::-1] if room else [],
                "places": sorted(({"mac": mac, "name": place["name"], "offset": place.get("offset", 0)}
                                  for mac, place in named.items()), key=lambda place: (place["name"].casefold(), place["mac"]))}

    def _enqueue(self, device: dict, fport: int, body: bytes, **tags) -> None:
        waiting = device.setdefault("downlinks", [])
        if len(waiting) >= _DOWNLINK_QUEUE:
            raise ValueError(f"{_DOWNLINK_QUEUE} commands are already waiting for this device.")
        self._last_id = max(time.time_ns(), getattr(self, "_last_id", 0) + 1)
        waiting.append({"fport": fport, "payload": body.hex(), "status": "queued", "id": self._last_id,
                        "confirm": True, "queued_at": time.time(), **tags})

    def _queue_settings(self, device: dict, profile) -> None:
        """Replace the settings commands not yet sent with ones for everything still wanted."""
        def unsent(command: dict) -> bool:
            return command["status"] == "queued" and bool(command.get("settings") or command.get("refresh"))

        current = device.get("formatter_request")
        if current and unsent(current):
            del device["formatter_request"]
            current = None
        device["downlinks"] = [command for command in device.get("downlinks", []) if not unsent(command)]
        plugin = device.setdefault("plugin", {})
        flying = current.get("settings", {}) if current and current["status"] == "sent" else {}
        todo = {name: value for name, value in plugin.get("wanted", {}).items() if flying.get(name, object()) != value}
        if todo:
            for fport, body, names in profile.encode_settings(todo, {**plugin.get("reported", {}), **plugin["wanted"]}):
                self._enqueue(device, fport, body, settings={name: todo[name] for name in names})
            if profile.refresh:
                self._enqueue(device, *profile.refresh, refresh=True)
        if not device["downlinks"]:
            del device["downlinks"]
        self._promote(device)

    async def async_set_plugin_settings(self, dev_eui: str, values: dict) -> None:
        """Ask a device to change settings its plugin declares. Each stays wanted until the device reports it."""
        async with self._lock:
            data = deepcopy(self._data)
            device = data.get("devices", {}).get(dev_eui)
            if device is None or "active" not in device:
                raise ValueError("This device has no active LoRaWAN session.")
            profile = PROFILES.get(device.get("profile"))
            if profile is None or profile.encode_settings is None:
                raise ValueError("This device's profile has no settings to change.")
            fields = {field["name"]: field for field in profile.settings}
            if not values or values.keys() - fields.keys():
                raise ValueError("Choose settings this device has.")
            for name, value in values.items():
                if not lorawan_configuration._valid_value(fields[name], value):
                    raise ValueError(f"Enter a valid value for {fields[name]['label']}.")
            plugin = device.setdefault("plugin", {})
            reported, wanted = plugin.get("reported", {}), plugin.setdefault("wanted", {})
            at = time.time()
            for name, value in values.items():
                label = fields[name]["label"]
                if name in reported and reported[name] == value:
                    if wanted.pop(name, None) is not None:
                        _plugin_note(device, at, f"Change withdrawn. {label} stays: {_setting_text(profile, name, value)}")
                elif wanted.get(name, object()) != value:
                    before = _setting_text(profile, name, reported[name]) if name in reported else "not known"
                    wanted[name] = value
                    _plugin_note(device, at, f"Asked for {label}: {before} → {_setting_text(profile, name, value)}")
            self._queue_settings(device, profile)
            await self._commit(data)
            class_c = bool(device.get("class_c"))
        if class_c:
            self._spawn(self._send_class_c(dev_eui))

    async def async_run_action(self, dev_eui: str, name: str) -> None:
        """Queue the command behind one of the buttons a device's plugin declares."""
        async with self._lock:
            data = deepcopy(self._data)
            device = data.get("devices", {}).get(dev_eui)
            if device is None or "active" not in device:
                raise ValueError("This device has no active LoRaWAN session.")
            profile = PROFILES.get(device.get("profile"))
            action = next((action for action in profile.actions if action["name"] == name), None) if profile else None
            if action is None:
                raise ValueError("This device has no such command.")
            current = device.get("formatter_request")
            if any(command.get("action") == name and command["status"] in ("queued", "sent")
                   for command in [*device.get("downlinks", []), *([current] if current else [])]):
                raise ValueError("That is already waiting for the device.")
            self._enqueue(device, action["port"], bytes.fromhex(action["payload"]), action=name)
            self._promote(device)
            _plugin_note(device, time.time(), f"Asked: {action['label']}")
            await self._commit(data)
            class_c = bool(device.get("class_c"))
        if class_c:
            self._spawn(self._send_class_c(dev_eui))

    def _settings_told(self, device: dict, profile, told: dict, at: float) -> None:
        """Take in the settings a device reported: confirm what was asked, and note what changed by itself."""
        plugin = device.setdefault("plugin", {})
        reported, wanted = plugin.setdefault("reported", {}), plugin.get("wanted", {})
        for name, value in told.items():
            text = _setting_text(profile, name, value)
            if name in wanted:
                if wanted[name] == value:
                    del wanted[name]
                    _plugin_note(device, at, f"Confirmed by the device. {_setting_label(profile, name)}: {text}")
            elif name in reported and reported[name] != value:
                _plugin_note(device, at, f"Changed on the device itself. {_setting_label(profile, name)}: "
                                         f"{_setting_text(profile, name, reported[name])} → {text}", warn=True)
            reported[name] = value
            plugin.setdefault("told_at", {})[name] = at
        plugin["reported_at"] = at

    @staticmethod
    def _located(data: dict, device: dict, dev_eui: str, seen: list[dict] | None, at: float) -> None:
        """Take in a tracker's position report: keep the scan, and work out the room from the named transmitters."""
        named = data.get("places", {})
        if seen is not None:
            device["scan"] = {"at": at, "seen": seen}
        if "room" not in device and (not named or seen is None):
            return
        if line := places.update(device.setdefault("room", {}), seen or [], named, at):
            _event(device, dev_eui, line, at=at)

    async def async_set_place(self, mac: str, name: str, offset: int = 0) -> list[str]:
        """Name the place a beacon or access point sits in, or forget it with an empty name. Returns the trackers affected."""
        mac, name = places.address(mac), (name or "").strip()
        if len(name) > 40 or name.casefold() == places.AWAY.casefold():
            raise ValueError("Give the place a name of up to 40 characters, other than Away.")
        if not -30 <= offset <= 30:
            raise ValueError("Correct a transmitter's signal by at most 30 dB either way.")
        async with self._lock:
            data = deepcopy(self._data)
            named = data.setdefault("places", {})
            if name:
                named[mac] = {"name": name, **({"offset": offset} if offset else {})}
            elif named.pop(mac, None) is None:
                raise ValueError("That transmitter has no name.")
            affected = []
            at = time.time()
            for dev_eui, device in data.get("devices", {}).items():
                if (scan := device.get("scan")) is None:
                    continue
                affected.append(dev_eui)
                if not named:
                    device.pop("room", None)
                elif line := places.update(device.setdefault("room", {}), scan["seen"], named, at, settle=False):
                    _event(device, dev_eui, line, at=at)
            await self._commit(data)
        return affected

    def power(self, eui: str) -> int:
        """Downlink power asked of a gateway, in dBm: the value set in the panel, else the configured one."""
        return self._data.get("gateway_power", {}).get(eui, self._power.get(eui, 14))

    async def async_set_power(self, eui: str, dbm: int) -> None:
        if eui not in self._plans or not 0 <= dbm <= 27:
            raise ValueError("Choose a transmit power from 0 to 27 dBm for a configured gateway.")
        async with self._lock:
            data = deepcopy(self._data)
            data.setdefault("gateway_power", {})[eui] = dbm
            await self._commit(data)

    def device_status(self, dev_eui: str) -> dict | None:
        """Battery and link margin as the device's own radio stack last reported them."""
        status = self._data.get("devices", {}).get(dev_eui, {}).get("active", {}).get("status")
        if not status:
            return None
        level = status["battery"]
        return {"power": "external" if level == 0 else "unknown" if level == 255 else "battery",
                "battery_percent": round((level - 1) * 100 / 253) if 1 <= level <= 254 else None,
                "margin_db": status["margin"], "at": status["at"]}

    async def async_remove(self, dev_eui: str) -> bool:
        """Forget a device: its root key, sessions and pending request. It must be approved again to rejoin."""
        async with self._lock:
            if dev_eui not in self._data.get("devices", {}):
                return False
            data = deepcopy(self._data)
            del data["devices"][dev_eui]
            await self._commit(data)
        self._heard.pop(dev_eui, None)
        self._progress.pop(dev_eui, None)
        self._changed()
        return True

    @staticmethod
    def _rate_view(session: dict) -> dict | None:
        """What automatic data-rate control has done for this session, for the device drawer."""
        adr = session.get("adr")
        if not adr:
            return None
        if adr.get("refused"):
            state = "refused"
        elif adr.get("pending", {}).get("what", "rate") == "rate" and "pending" in adr:
            state = "requested"                                   # a request that only changes power is not one
        elif "dr" in adr and adr.get("lowered_dr") == adr["dr"]:
            state = "lowered"
        elif "dr" in adr:
            state = "raised"
        else:
            state = "measuring"
        history = adr.get("snr", [])
        return {"state": state, "dr": adr.get("pending", adr).get("dr"), "samples": len(history),
                "needed": adr.get("needed", _ADR_MIN_SAMPLES), "best_snr": max(history) if history else None}

    @staticmethod
    def _power_view(device: dict) -> dict:
        """The device's transmit power settings and what has come of them, for the device drawer."""
        settings = power_settings(device.get("tx_power"))
        adr = device["active"].get("adr", {})
        pending = adr.get("pending", {})
        index = adr.get("power", 0)
        if adr.get("power_refused"):
            state = "refused"
        elif pending.get("what") == "power":
            state = "requested"
        elif settings["mode"] == "off" and not index:
            state = "off"
        elif settings["mode"] == "auto" and "snr" not in adr:
            state = "waiting"                                     # no uplink with adaptive data rate on yet
        else:
            state = "set"
        readings = adr.get("snr2" if settings["second"] else "snr", [])
        return {**settings, "lowest_dbm": 30 - 2 * settings["lowest"], "level_dbm": 30 - 2 * settings["level"],
                "state": state, "index": index, "dbm": 30 - 2 * index,
                "requested_dbm": 30 - 2 * pending["power"] if pending.get("what") == "power" else None,
                "samples": len(readings), "needed": _ADR_MIN_SAMPLES,
                "worst_snr": min((r for r in readings if r is not None), default=None),
                "history": device.get("tx_history", [])[::-1]}

    async def async_set_tx_power(self, dev_eui: str, mode: str, reserve: int, second: bool, lowest_dbm: int,
                                 level_dbm: int) -> None:
        """Save how RadioHA manages a device's transmit power. Limits are in dBm: 30 less 2 dB a step, down to 2."""
        if mode not in ("off", "auto", "fixed") or not 3 <= reserve <= 25:
            raise ValueError("Choose a mode and a reserve from 3 to 25 dB.")
        if any(dbm % 2 or not 2 <= dbm <= 30 for dbm in (lowest_dbm, level_dbm)):
            raise ValueError("Power limits are even numbers from 2 to 30 dBm.")
        async with self._lock:
            data = deepcopy(self._data)
            device = data.get("devices", {}).get(dev_eui)
            if device is None or "active" not in device:
                raise ValueError("This device has no active LoRaWAN session.")
            device["tx_power"] = {"mode": mode, "reserve": reserve, "second": bool(second),
                                  "lowest": (30 - lowest_dbm) // 2, "level": (30 - level_dbm) // 2}
            saved = device["tx_power"]
            _power_note(device, time.time(), "Settings saved: " + (
                "full power, not managed" if mode == "off" else f"fixed limit of {level_dbm} dBm" if mode == "fixed" else
                f"automatic, {reserve} dB reserve at the {'second-' if saved['second'] else ''}strongest gateway,"
                f" never under {lowest_dbm} dBm"))
            adr = device["active"].get("adr", {})
            adr.pop("power_refused", None)                        # new settings are worth asking the device again
            if adr.get("pending", {}).get("what") == "power":
                del adr["pending"]
            await self._commit(data)
        self._changed()

    async def async_configure(self, dev_eui: str, profile_key: str | None, interval_minutes: int | None) -> None:
        async with self._lock:
            data = deepcopy(self._data)
            device = data.get("devices", {}).get(dev_eui)
            if device is None or "active" not in device:
                raise ValueError("This device has no active LoRaWAN session.")
            if interval_minutes is None:
                if profile_key is not None and profile_key not in self._profile_catalog():
                    raise ValueError("Unknown LoRaWAN device profile.")
                if profile_key != device.get("profile"):
                    device["profile"] = profile_key
                    device.pop("interval_request", None)
                    device.pop("formatter_request", None)
                    device.pop("formatter_values", None)
                    device.pop("formatter_battery", None)
                    device.pop("formatter_error", None)
                    device.pop("profile_readings", None)
                    device.pop("plugin", None)
                if (sample := device.get("sample")) is not None:
                    profile = PROFILES.get(profile_key)
                    if profile and profile.reports_partial and "profile_readings" not in device:
                        device["profile_readings"] = _plain(profile.decode(sample["port"], bytes.fromhex(sample["payload"])))
                    await self._decode_formatter(device, sample["port"], bytes.fromhex(sample["payload"]))
            else:
                profile = PROFILES.get(device.get("profile"))
                setting = profile.interval if profile else None
                if setting is None or not setting.minimum_minutes <= interval_minutes <= setting.maximum_minutes:
                    raise ValueError("The profile does not support that report interval.")
                device["interval_request"] = {"minutes": interval_minutes, "status": "queued", "id": time.time_ns()}
            await self._commit(data)

    async def _decode_formatter(self, device: dict, port: int, payload: bytes) -> None:
        profile = device.get("profile")
        codec = self._data.get("profile_codecs", {}).get(profile, {})
        if not codec.get("decoder"):
            return
        try:
            values = await asyncio.to_thread(lorawan_codec.decode, codec["source"], port, payload)
        except ValueError as err:
            device["formatter_error"] = str(err)
        else:
            previous = device.get("formatter_values", {})
            readings = device.setdefault("formatter_battery", battery.formatter_readings(previous, profile))
            readings.update(battery.formatter_readings(values, profile))
            device["formatter_values"] = values
            device.pop("formatter_error", None)

    async def async_queue_formatter(self, dev_eui: str, fport: int, text: str) -> None:
        await self._async_queue_command(dev_eui, lorawan_codec.test_downlink_data(text), fport=fport)

    async def async_queue_configuration(self, dev_eui: str, profile_id: str, values: dict) -> None:
        await self._async_queue_command(dev_eui, values, expected_profile=profile_id)

    async def _async_queue_command(self, dev_eui: str, contents: dict, *, fport: int | None = None,
                                   expected_profile: str | None = None) -> None:
        async with self._lock:
            data = deepcopy(self._data)
            device = data.get("devices", {}).get(dev_eui)
            if device is None or "active" not in device:
                raise ValueError("This device has no active LoRaWAN session.")
            profile_key = device.get("profile")
            if expected_profile is not None:
                if expected_profile != profile_key:
                    raise ValueError("The device profile changed. Reload the configuration before queuing.")
                definition = self._profile_catalog().get(profile_key, {}).get("configuration")
                if not definition:
                    raise ValueError("The profile has no configuration fields.")
                fport = definition["fport"]
                contents = lorawan_configuration.validate_values(definition, contents)
            codec = data.get("profile_codecs", {}).get(profile_key, {})
            profile = PROFILES.get(profile_key)
            native = bool(profile and profile.encode_command)
            if native:
                fport, payload = profile.encode_command(contents)
            elif codec.get("encoder"):
                fport, payload = await asyncio.to_thread(lorawan_codec.encode, codec["source"], fport, contents)
            else:
                raise ValueError("Select a profile with a downlink encoder.")
            command = {"fport": fport, "payload": payload.hex(), "status": "queued",
                       "id": time.time_ns(), "confirm": native or expected_profile is not None}
            if expected_profile is not None:
                command["values"] = contents.copy()
            device["formatter_request"] = command
            await self._commit(data)

    async def async_inspect_application(self, dev_eui: str, port: int, body: bytes) -> dict:
        """Retest a captured application payload without transmitting or updating the device."""
        device = self._data.get("devices", {}).get(dev_eui, {})
        try:
            result = await self.async_test_profile(device.get("profile"), None, "decode", body.hex(), port, "hex")
        except ValueError as err:
            return {"ok": False, "message": str(err), "fport": port}
        if not result["values"]:
            return {"ok": False, "message": "The profile returned no decoded values.", "fport": port}
        return {"ok": True, "message": "LoRaWAN application payload decoded.", "fport": port, "values": result["values"]}

    def _inspection(self, device: dict, report: tuple[int, bytes] | None, native_readings: dict) -> dict:
        if report is None:
            return {"ok": True, "message": "Authenticated LoRaWAN network packet without an application payload."}
        profile = device.get("profile")
        formatter = self._data.get("profile_codecs", {}).get(profile, {})
        if formatter.get("decoder"):
            decoded = bool(device.get("formatter_values")) and not device.get("formatter_error")
        elif profile in PROFILES:
            decoded = bool(native_readings)
        else:
            return {"ok": False, "message": "LoRaWAN packet authenticated. No application decoder is configured.", "fport": report[0]}
        message = "LoRaWAN application payload decoded." if decoded else "The profile did not decode this LoRaWAN application payload."
        return {"ok": decoded, "message": message, "fport": report[0]}

    def observe(self, eui: str, reception: Reception, *, received_at: float | None = None,
                on_uplink: Callable[[str, int], None] | None = None,
                on_decode: UplinkInspection | None = None) -> bool:
        """Process a reception and report whether an authenticated uplink was queued."""
        if self._closed:
            return False
        link = self._is_link(eui)
        if link:
            self._links.add(eui)
        valid, sub_band = (True, None) if link else _plan_sub_band(self._plans.get(eui, ""))
        if not valid or reception.timestamp_us is None:
            return False
        if self._another_copy(eui, reception):
            return reception.payload[0] in (0x40, 0x80)
        if (request := JoinRequest.parse(reception.payload)) is not None:
            if not link and (_us915_channel(reception.frequency_hz) is None or reception.data_rate not in _UPLINK_DR):
                return False
            device = self._data.get("devices", {}).get(request.dev_eui)
            if device:
                disposition = self._join_disposition(device, request)
                if disposition == "reject":
                    return False
                if disposition == "reprovision" and self._reprovision_mode(device) != "auto":
                    # Back on the public open key: the device was reset and lost its agreed key. Never act on this by
                    # itself (anyone who knows the DevEUI could send it) - surface a reset button for the user instead.
                    self._spawn(self._note_reset_seen(request.dev_eui, request, eui))
                    return False
            heard = HeardJoin(request, eui, reception, time.time(), time.monotonic(), sub_band)
            if device:
                self._log(request.dev_eui, "join_request", gateway=self._key(eui), rssi=reception.rssi, snr=reception.snr,
                          data_rate=reception.data_rate, frequency_hz=reception.frequency_hz, nonce=request.nonce)
            self._heard.pop(request.dev_eui, None)
            if len(self._heard) >= _MAX_PENDING_DEVICES:
                del self._heard[next(iter(self._heard))]
            self._heard[request.dev_eui] = heard
            self._changed()
            self._queue_join(heard)
        elif 12 <= len(reception.payload) <= 255 and reception.payload[0] in (0x40, 0x80):
            observation = {"gateway": self._key(eui), "at": received_at if received_at is not None else time.time(),
                           "rssi": reception.rssi, "snr": reception.snr, "frequency_hz": reception.frequency_hz}
            return self._confirm_uplink(eui, reception, time.monotonic(), observation, on_uplink, on_decode)
        return False

    @staticmethod
    def _rank(copies: list[tuple[str, Reception, float]]) -> list[tuple[str, Reception, float]]:
        return sorted(copies, key=lambda copy: (copy[1].snr if copy[1].snr is not None else -99, copy[1].rssi), reverse=True)

    def _heard_copies(self, heard: HeardJoin) -> list[tuple[str, Reception, float]]:
        """Every gateway's copy of a join request, best signal first."""
        copies = self._copies.get(heard.reception.payload) or []
        if all(seen != heard.eui for seen, _, _ in copies):
            copies = [(heard.eui, heard.reception, heard.received), *copies]
        return self._rank(copies)

    def _network_bands(self) -> list[int] | None:
        """Sub-bands of every configured gateway; None when any of them listens to all channels."""
        bands = [_plan_sub_band(plan) for plan in self._plans.values()]
        found = [band for valid, band in bands if valid]
        return None if not found or None in found else sorted(set(found))

    def _another_copy(self, eui: str, reception: Reception) -> bool:
        """Remember this reception. True when it is a further gateway's copy of a transmission already in hand."""
        now = time.monotonic()
        for payload in [key for key, copies in self._copies.items() if now - copies[0][2] > _COPY_KEEP_S]:
            del self._copies[payload]
        copies = self._copies.get(reception.payload)
        # The same bytes from the same gateway, or later than this, are the device sending again.
        if copies and now - copies[0][2] <= _SAME_AIR_S and all(seen != eui for seen, _, _ in copies):
            copies.append((eui, reception, now))
            return True
        self._copies[reception.payload] = [(eui, reception, now)]
        return False

    def note_copy(self, eui: str, reception: Reception) -> None:
        """Take a copy of an uplink that was already matched to its device elsewhere."""
        if self._is_link(eui):
            self._links.add(eui)
        if not self._closed and self._usable(eui) and reception.timestamp_us is not None:
            copies = self._copies.get(reception.payload)
            if copies and all(seen != eui for seen, _, _ in copies):
                copies.append((eui, reception, time.monotonic()))

    async def _ranked_copies(self, eui: str, reception: Reception, received: float) -> list[tuple[str, Reception, float]]:
        """Every gateway's copy of this transmission, best signal first."""
        # Wait for other gateways' copies only when another gateway of the same kind could have heard it.
        if len(self._links if self._is_link(eui) else self._plans) > 1:
            await asyncio.sleep(max(0.0, _COLLECT_S - (time.monotonic() - received)))
        copies = self._copies.get(reception.payload) or [(eui, reception, received)]
        if all(seen != eui for seen, _, _ in copies):
            copies = [(eui, reception, received), *copies]
        return self._rank(copies)

    async def _send_ranked(self, copies: list[tuple[str, Reception, float]], payload: bytes, delay: int) -> tuple[str, str]:
        """Send through the best gateway; if it cannot transmit, try the next. Returns (result, gateway EUI)."""
        result, used = "WINDOWS_CLOSED", copies[0][0]
        for eui, reception, received in copies:
            result, used = await self._send_class_a(eui, reception, received, payload, delay), eui
            if result == "NONE":
                break
        return result, used

    @staticmethod
    def _join_key(device: dict, request: JoinRequest) -> bytes | None:
        """The key this join request was made with: the device's own, or one agreed over the air and not yet used."""
        candidates = [device["root_key"]]
        if "key_exchange" in device:
            candidates.append(device["key_exchange"]["key"])
        for candidate in candidates:
            if request.authentic(bytes.fromhex(candidate)):
                return bytes.fromhex(candidate)
        return None

    @staticmethod
    def _reprovision_mode(device: dict) -> str:
        """How a device that was reset (lost its agreed key) is let back in. 'manual' (default, secure): a reset is
        only ever a button the user presses. 'auto' (insecure): RadioHA re-provisions it by itself - convenient, but
        the open key is public, so anyone who knows the DevEUI could trigger it."""
        return "auto" if device.get("reprovision_mode") == "auto" else "manual"

    def _join_disposition(self, device: dict, request: JoinRequest) -> str:
        """How to treat a join request from a device RadioHA already holds.

        'ok'          - its current key and a nonce not seen before: a normal join.
        'nonce_heal'  - its current key, but a nonce older than the highest it has used: the device kept its key but
                        its join counter went backwards (it lost the counter in a reset). Safe to accept: a replay
                        only forces a fresh session, never reuses keys, so the worst case is a nuisance. Healed
                        silently. A repeat of the latest nonce is a plain resend, not this, and is left to 'reject'.
        'reprovision' - no current key matches, but the public open key does, and the device is on a private key.
                        It was reset and lost the key it had agreed over the air. The open key proves nothing (it is
                        public), so this is never automatic unless reprovision_mode is 'auto'.
        'reject'      - a different network, or a key or nonce that is none of the above.
        """
        if device["join_eui"] not in (None, request.join_eui):
            return "reject"
        if self._join_key(device, request) is not None:
            if request.nonce not in device["nonces"]:
                return "ok"
            return "nonce_heal" if device["nonces"] and request.nonce < max(device["nonces"]) else "reject"
        if device["root_key"] != OPEN_KEY.hex() and request.authentic(OPEN_KEY):
            return "reprovision"
        return "reject"

    def _join_allowed(self, device: dict, request: JoinRequest) -> bool:
        """Whether a join request should be answered now, given how the device handles a reset."""
        disposition = self._join_disposition(device, request)
        return disposition in ("ok", "nonce_heal") or (disposition == "reprovision"
                                                        and self._reprovision_mode(device) == "auto")

    @staticmethod
    def _key_exchange(device: dict, body: bytes) -> bytes | None:
        """Answer a device's key-exchange request. Only a device still on the open key may ask."""
        if device["root_key"] != OPEN_KEY.hex() or len(body) != 33 or body[0] != 0x01:
            return None
        device_public = body[1:]
        pending = device.get("key_exchange")
        if pending and pending["device_public"] == device_public.hex():
            return bytes.fromhex(pending["answer"])                # asked again: the same answer, the same key
        private = X25519PrivateKey.generate()
        server_public = private.public_key().public_bytes_raw()
        try:
            shared = private.exchange(X25519PublicKey.from_public_bytes(device_public))
        except ValueError:
            return None                                             # a degenerate public key
        key, check = exchanged_key(shared, device_public, server_public)
        answer = b"\x02" + server_public + check
        device["key_exchange"] = {"device_public": device_public.hex(), "key": key.hex(), "answer": answer.hex()}
        return answer

    def _queue_join(self, heard: HeardJoin) -> None:
        request = heard.request
        dev_eui = request.dev_eui
        device = self._data.get("devices", {}).get(dev_eui)
        if (self._closed or dev_eui in self._joining or not device
                or time.monotonic() - heard.received >= 5.75 or not self._join_allowed(device, request)):
            return
        self._joining.add(dev_eui)
        self._spawn(self._send_accept(heard))

    def _spawn(self, work: Awaitable[None]) -> asyncio.Task:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    spawn = _spawn

    def route(self, dev_eui: str) -> tuple[str, str | None] | None:
        return self._routes.get(dev_eui)

    def is_link(self, eui: str) -> bool:
        return self._is_link(eui)

    def signal(self, dev_eui: str) -> float | None:
        """Signal-to-noise ratio of the node's last message at the gateway that answers it."""
        return self._signals.get(dev_eui)

    def firmware(self, dev_eui: str) -> dict | None:
        return self._data.get("devices", {}).get(dev_eui, {}).get("firmware")

    async def async_note_firmware(self, dev_eui: str, firmware: dict) -> None:
        async with self._lock:
            data = deepcopy(self._data)
            if (device := data.get("devices", {}).get(dev_eui)) is not None:
                device["firmware"] = firmware
                await self._commit(data)

    def note_event(self, dev_eui: str, text: str, warn: bool = False) -> None:
        """Add a line to the device's history from outside an uplink (firmware updates)."""
        self._spawn(self._async_note_event(dev_eui, text, warn, time.time()))

    async def _async_note_event(self, dev_eui: str, text: str, warn: bool, at: float) -> None:
        async with self._lock:
            data = deepcopy(self._data)
            if (device := data.get("devices", {}).get(dev_eui)) is not None:
                _event(device, dev_eui, text, warn=warn, at=at)
                await self._commit(data)
        self._changed()

    async def async_reserve_downlinks(self, dev_eui: str, count: int) -> tuple[int, int] | None:
        """Set aside downlink counters for messages sent outside the usual answer to an uplink."""
        async with self._lock:
            data = deepcopy(self._data)
            session = data.get("devices", {}).get(dev_eui, {}).get("active")
            if session is None:
                return None
            first = session.get("next_down_counter", 0)
            session["next_down_counter"] = first + count
            await self._commit(data)
            return first, count

    async def async_send_now(self, dev_eui: str, counter: int, fport: int, body: bytes, frequency_hz: int, sf: int) -> str:
        """Send one application message at once: to a node that is listening without pause on this channel."""
        session = self._data.get("devices", {}).get(dev_eui, {}).get("active")
        route = self._routes.get(dev_eui)
        if session is None or route is None:
            return "GATEWAY_UNAVAILABLE"
        payload = _data_downlink(session, counter, False, (fport, body))
        eui, source_ip = route
        if self._is_link(eui):
            return await self._transmit(eui, None, {"link": payload})
        return await self._transmit(eui, source_ip, {
            "imme": True, "freq": frequency_hz / 1e6, "rfch": 0, "powe": self.power(eui), "modu": "LORA",
            "datr": f"SF{sf}BW500", "codr": "4/5", "ipol": True, "ncrc": True,
            "size": len(payload), "data": base64.b64encode(payload).decode()})

    async def _commit(self, data: dict) -> None:
        await self._save(data)
        self._data = data

    def _status(self, dev_eui: str, status: str, reason: str | None = None) -> None:
        self._progress[dev_eui] = (status, reason)
        self._changed()

    async def _send_class_a(self, eui: str, reception: Reception, received: float, payload: bytes, delay: int) -> str:
        if self._is_link(eui):
            # The node listens right after it sends: answer at once, through the gateway that heard it.
            if time.monotonic() - received >= delay + 1:
                return "WINDOWS_CLOSED"
            return await self._transmit(eui, None, {"link": payload})
        result = "WINDOWS_CLOSED"
        for seconds, frequency, sf in _class_a_windows(reception, delay):
            if time.monotonic() - received >= seconds - 0.25:
                continue
            timestamp = (reception.timestamp_us + seconds * 1_000_000) & 0xFFFFFFFF
            result = await self._transmit(eui, reception.source_ip, {
                "imme": False, "tmst": timestamp, "freq": frequency / 1e6, "rfch": 0, "powe": self.power(eui),
                "modu": "LORA", "datr": f"SF{sf}BW500", "codr": "4/5", "ipol": True, "ncrc": True,
                "size": len(payload), "data": base64.b64encode(payload).decode(),
            })
            if result in ("NONE", "GATEWAY_UNAVAILABLE", "NO_TX_ACK"):
                break
        return result

    async def _send_accept(self, heard: HeardJoin) -> None:
        request = heard.request
        dev_eui = request.dev_eui
        try:
            copies = await self._ranked_copies(heard.eui, heard.reception, heard.received)
            best = copies[0][0]
            async with self._lock:
                if time.monotonic() - heard.received >= 5.75:
                    return
                data = deepcopy(self._data)
                device = data["devices"][dev_eui]
                disposition = self._join_disposition(device, request)
                if not (disposition in ("ok", "nonce_heal")
                        or (disposition == "reprovision" and self._reprovision_mode(device) == "auto")):
                    return
                if disposition == "reprovision":
                    # Insecure auto-heal: the device was reset, so drop it back to the open key and let it agree a
                    # new one. The user turned this on for this device, knowing the open key is public.
                    device["root_key"] = OPEN_KEY.hex()
                    device.pop("key_origin", None)
                    device.pop("key_exchange", None)
                    device["nonces"] = []
                    device.pop("reset_seen", None)
                    _event(device, dev_eui, "Re-provisioned automatically after a reset: back on the open key to "
                           "agree a new key", warn=True)
                elif disposition == "nonce_heal":
                    device["nonces"] = []
                    device.pop("reset_seen", None)
                    _event(device, dev_eui, f"Accepted a join with a reused nonce ({request.nonce}): the device kept "
                           "its key but lost its join counter", warn=True)
                nonce = data.get("next_join_nonce", 0)
                if nonce >= 1 << 24:
                    self._status(dev_eui, "ready", "Network join nonce space is exhausted.")
                    return
                assigned = {info[stage]["address"] for info in data["devices"].values()
                            for stage in ("active", "offered") if stage in info}
                address = randbits(25)
                while not address or address in assigned:
                    address = randbits(25)
                key = self._join_key(device, request)
                if key is None:
                    return
                if key.hex() != device["root_key"]:
                    # The device has started using the key agreed over the air: it replaces the open key for good.
                    device["root_key"] = key.hex()
                    device["key_origin"] = "exchange"
                    _event(device, dev_eui, "Started using the private key agreed over the air")
                if key != OPEN_KEY:
                    device.pop("key_exchange", None)
                packet, device["offered"] = _join_accept(request, key, nonce, address,
                                                          None if self._is_link(best) else self._network_bands())
                device["gateway"] = best
                device["join_eui"] = request.join_eui      # learned here for a device registered without one
                device["nonces"].append(request.nonce)
                data["next_join_nonce"] = nonce + 1
                await self._commit(data)

            ack, used = await self._send_ranked(copies, packet, 5)
            self._log(dev_eui, "join_accept", gateway=self._key(used), result=ack, size=len(packet))
            if ack == "NONE":
                self._status(dev_eui, "waiting_uplink")
            else:
                reason = "Receive windows closed." if ack == "WINDOWS_CLOSED" else f"Gateway reported {ack}."
                self._status(dev_eui, "ready", f"{reason} Press the User button again.")
        except Exception:
            _LOGGER.exception("Could not process the LoRaWAN join for %s", dev_eui)
            self._status(dev_eui, "ready", "Could not save or send the join. Check the RadioHA log.")
        finally:
            self._joining.discard(dev_eui)

    def _confirm_uplink(self, eui: str, reception: Reception, received: float, observation: dict,
                        on_uplink: Callable[[str, int], None] | None, on_decode: UplinkInspection | None) -> bool:
        payload = reception.payload
        address = int.from_bytes(payload[1:5], "little")
        for dev_eui, device in self._data.get("devices", {}).items():
            for stage in ("offered", "active"):
                session = device.get(stage)
                if session and session["address"] == address and _uplink_counter(payload, session) is not None:
                    self._spawn(self._record_uplink(dev_eui, stage, address, eui, reception, received, observation, on_uplink, on_decode))
                    return True
        return False

    async def _record_uplink(self, dev_eui: str, stage: str, address: int, eui: str, reception: Reception,
                             received: float, observation: dict,
                             on_uplink: Callable[[str, int], None] | None, on_decode: UplinkInspection | None) -> None:
        payload = reception.payload
        downlink = None
        request_id = None
        request_key = "interval_request"
        inspected = False
        try:
            # Answer, and judge the signal, by the gateway that heard this uplink best.
            copies = await self._ranked_copies(eui, reception, received)
            if copies[0][0] != eui:
                eui, reception, received = copies[0]
                observation = {**observation, "gateway": self._key(eui), "rssi": reception.rssi, "snr": reception.snr,
                               "frequency_hz": reception.frequency_hz}
            async with self._lock:
                data = deepcopy(self._data)
                device = data["devices"][dev_eui]
                session = device.get(stage)
                if stage == "offered" and not session:
                    # A previous in-flight uplink may have promoted the same session.
                    stage = "active"
                    session = device.get(stage)
                if not session or session["address"] != address or (counter := _uplink_counter(payload, session)) is None:
                    if on_decode is not None:
                        on_decode(None, None, {"ok": False, "message": "This LoRaWAN packet could not be validated against its session."})
                    return
                repeat = counter == session["fcnt"]
                at = observation["at"]
                if reception.data_rate == "SF8BW500":
                    for seen, _, _ in copies:
                        self._wide_heard[self._key(seen)] = at
                updating = self.updates is not None and self.updates.busy(dev_eui)
                if not repeat:
                    if session.get("uplinks") and session["fcnt"] >= 0 and not updating and (missed := counter - session["fcnt"] - 1) > 0:
                        # A RadioHA node that lost its memory carries on at the next multiple of 32, which it keeps in flash.
                        own = device.get("key_origin") == "exchange" or device.get("root_key") == OPEN_KEY.hex()
                        if own and counter % _NODE_COUNTER_BLOCK == 0 and missed < _NODE_COUNTER_BLOCK:
                            _event(device, dev_eui, f"{_RESTARTED} "
                                   f"(its counter skipped from {session['fcnt']} to {counter})", warn=True, at=at)
                        else:
                            _event(device, dev_eui, f"{missed} message{'s' if missed > 1 else ''} from the device not heard "
                                   f"(counter {session['fcnt']} to {counter})", warn=True, at=at)
                    session["fcnt"] = counter
                    recent = session.setdefault("recent", [])
                    recent.append([counter, self._key(eui)])
                    del recent[:-_RECENT]
                    session["last_mic"] = payload[-4:].hex()
                    session["last_reception"] = observation
                    session["uplinks"] = session.get("uplinks", 0) + 1
                    session["last_up"] = {"confirmed": payload[0] == 0x80, "wants_answer": bool(payload[5] & 0x40),
                                          "mac": payload[8:8 + (payload[5] & 15)].hex(), "answered": False}
                if stage == "offered":
                    old = device.get("active")
                    device["active"] = device.pop("offered")
                    if old is not None:
                        device["previous"] = {"recent": old.get("recent", [])}
                    rate = f" at {reception.data_rate}" if reception.data_rate else ""
                    if old is None:
                        _event(device, dev_eui, f"Joined{rate} through {self._key(eui)}", at=at)
                    else:
                        last = old.get("last_reception", {}).get("at")
                        quiet = f", last heard {_span(at - last)} before" if last else ""
                        _event(device, dev_eui, f"Joined again{rate}: the device gave up its session after "
                               f"{old.get('uplinks', 0)} messages{quiet}{_last_words(old.get('last_up'))}", warn=True, at=at)
                report = _application_payload(payload, session, counter)
                profile_key = device.get("profile")
                profile = PROFILES.get(profile_key)
                native_readings = profile.decode(*report) if profile and report and (not repeat or on_decode is not None) else {}
                told, seen = native_readings.pop("_settings", None), native_readings.pop("_scan", None)
                if not repeat and report is not None:
                    port, body = report
                    readings = native_readings
                    if told:
                        self._settings_told(device, profile, told, at)
                    if seen is not None or "latitude" in readings:
                        self._located(data, device, dev_eui, seen, at)
                    if (profile_key == "qingping_cgp22lh" and readings and body[3] == 0
                            and readings["device_time"] < self._readings(device).get("device_time", 0)):
                        readings = {}
                    if not profile or readings:
                        device["sample"] = {"port": port, "payload": body.hex(), "at": observation["at"]}
                    if profile and profile.reports_partial and readings:
                        device.setdefault("profile_readings", {}).update(readings)
                    await self._decode_formatter(device, port, body)
                    request = device.get("interval_request")
                    if request and readings.get("report_interval_s") == request["minutes"] * 60:
                        request.update(status="confirmed", synced_at=observation["at"])
                        request.pop("error", None)

                request = device.get("interval_request")
                application = None
                confirmed = False
                formatter_request = device.get("formatter_request")
                self._routes[dev_eui] = (eui, reception.source_ip)
                self._signals[dev_eui] = reception.snr
                if formatter_request:
                    if (not repeat and payload[5] & 0x20 and formatter_request.get("sent_to") == address
                            and formatter_request["status"] == "sent"):
                        formatter_request.update(status="acknowledged", synced_at=observation["at"])
                        _command_note(device, profile, formatter_request, at)
                    elif (not repeat and formatter_request["status"] == "sent" and formatter_request.get("confirm")
                          and formatter_request.get("sent_to") == address):
                        # The uplink after a confirmed command carries no acknowledgement: the device missed it.
                        tries = formatter_request.get("tries", 1)
                        if tries < _COMMAND_TRIES:
                            formatter_request.update(status="queued", tries=tries + 1)
                        else:
                            formatter_request.update(status="failed",
                                                     error=f"The device did not acknowledge after {_COMMAND_TRIES} sends.")
                            _command_note(device, profile, formatter_request, at)
                formatter_request = self._promote(device)
                if formatter_request and formatter_request["status"] == "queued":
                    fport = formatter_request["fport"]
                    confirmed = formatter_request.get("confirm", False)
                    # Qingping sends one-byte probes before its application is ready.
                    if profile_key != "qingping_cgp22lh" or (report and report[0] == fport and len(report[1]) >= 5 and report[1][0] == 1):
                        application = (fport, bytes.fromhex(formatter_request["payload"]))
                        request_id = formatter_request["id"]
                        request_key = "formatter_request"
                if application is None and request and request["status"] == "queued":
                    setting = PROFILES[device["profile"]].interval
                    application = (setting.port, setting.encode(request["minutes"]))
                    request_id = request["id"]
                    confirmed = False
                if not repeat and report is not None and report[0] == KEY_PORT:
                    if (answer := self._key_exchange(device, report[1])) is not None:
                        application, request_id, confirmed = (KEY_PORT, answer), None, False
                if (not repeat and application is None and not updating and report is not None and self.node_schema is not None
                        and lorawan_esphome.list_unknown(*report, self.node_schema(dev_eui))
                        and not 0 <= at - self._list_asked.get(dev_eui, 0) < _LIST_ASK_GAP_S):
                    # The node sends its sensor list only at a start, a change and once a day: ask for the one missed.
                    application, request_id, confirmed = (lorawan_esphome.CATALOG_PORT, lorawan_esphome.LIST_REQUEST), None, False
                    self._list_asked[dev_eui] = at
                    _LOGGER.info("Asking %s for its sensor list: its report does not match the one RadioHA holds", dev_eui)
                if not repeat and report is not None and report[0] == TROUBLE_PORT and len(report[1]) >= 20:
                    told = report[1]
                    where = device.get("previous", {}) if told[19] else session
                    lines = trouble_texts(told, at=at, recent=where.get("recent", []), gateway=self._key(eui),
                                          started=self._started, gateway_info=self.gateway_info)
                    if (before := power_given_up(told, session.get("adr", {}))) is not None:
                        index = session["adr"].get("power", 0)
                        _power_note(device, at, "The device went back to full power by itself after missing answers" if not index
                                    else f"The device says it sends at a limit of {30 - 2 * index} dBm",
                                    30 - 2 * index, 30 - 2 * before, warn=True)
                    if told[2]:
                        # The node says why it restarted: that replaces RadioHA's own guess from the counter.
                        device["events"] = [event for event in device.get("events", [])
                                            if not (event["text"].startswith(_RESTARTED) and at - event["at"] < 600)]
                    for line in lines:
                        # Around a firmware update the node misses answers by design; only a restart is worth a line.
                        if not updating or line.startswith("The device says it restarted"):
                            _event(device, dev_eui, line, warn=True, at=at)
                if self.updates is not None:
                    if not repeat and report is not None and report[0] == lorawan_ota.PORT:
                        self.updates.heard(dev_eui, report[1])
                    if application is None and (offer := self.updates.offer(dev_eui)) is not None:
                        application, request_id, confirmed = (lorawan_ota.PORT, offer), None, False
                ack = payload[0] == 0x80
                was = dict(session.get("adr", {}))
                options = _mac_answers(reception, session, counter, observation["at"], len(copies))
                if application is not None and len(application[1]) + len(options) > lorawan_codec.MAX_DOWNLINK:
                    application = None
                    request_id = None
                uses_adr = bool(payload[5] & 0x80)
                # A listen-only device (a single-channel "lite" gateway, or an ABP device such as YoLink that only ever
                # transmits) is never answered: no acknowledgement, no MAC options, no ADR or power change. RadioHA
                # listens where the device already talks and never asks it to change rate or channel.
                can_send = (dev_eui not in self._downlinks and time.monotonic() - received < 1.75
                            and not device.get("listen_only"))
                if not repeat and can_send:
                    if observation["at"] - session.get("status_asked", 0) >= _STATUS_INTERVAL_S and len(options) < 15:
                        options += b"\x06"
                        session["status_asked"] = observation["at"]
                    heard_snr = sorted((copy.snr for _, copy, _ in copies if copy.snr is not None), reverse=True)
                    # DR4 for a RadioHA node, which finds its own way back when nothing hears it there; for any other
                    # device only once its best gateway has been seen to hear the 500 kHz channel.
                    own = device.get("key_origin") == "exchange" or device.get("root_key") == OPEN_KEY.hex()
                    rate_change = _adr_request(reception, session, self._network_bands(), device.get("tx_power"),
                                               heard_snr[1] if len(heard_snr) > 1 else None,
                                               wide=own or self._key(eui) in self._wide_heard, at=observation["at"])
                    room = lorawan_codec.MAX_DOWNLINK - (len(application[1]) if application else 0)
                    if rate_change and len(options) + len(rate_change) <= min(15, room):
                        options += rate_change
                    elif rate_change:
                        del session["adr"]["pending"]              # no room this time; try on a later uplink
                # A device that sets ADRACKReq lowers its data rate unless any downlink arrives.
                wants_answer = uses_adr and bool(payload[5] & 0x40)
                if (ack or application is not None or options or wants_answer) and can_send:
                    down_counter = session.get("next_down_counter", 0)
                    if down_counter <= 0xFFFFFFFF:
                        downlink = _data_downlink(session, down_counter, ack, application, options,
                                                  confirmed=confirmed and application is not None, adr=uses_adr)
                        session["next_down_counter"] = down_counter + 1
                        self._downlinks.add(dev_eui)
                        session.setdefault("last_up", {})["answered"] = True
                if not repeat or downlink is not None:
                    now_adr = session.get("adr", {})
                    if now_adr.get("lowered", 0) > was.get("lowered", 0):
                        _event(device, dev_eui, f"The device slowed to {_rate_name(now_adr['dr'])} by itself"
                               f"{' from ' + _rate_name(was['dr']) if 'dr' in was else ''}: it missed an answer", warn=True, at=at)
                    elif "dr" in now_adr and now_adr["dr"] != was.get("dr"):
                        best = max(now_adr.get("snr") or [0])
                        _event(device, dev_eui, f"Data rate raised to {_rate_name(now_adr['dr'])}"
                               f"{' from ' + _rate_name(was['dr']) if 'dr' in was else ''}: best signal-to-noise {best} dB", at=at)
                    index, before = now_adr.get("power", 0), was.get("power", 0)
                    if index != before and now_adr.get("lowered", 0) == was.get("lowered", 0):
                        why = now_adr.get("power_why", "")
                        text = (f"Transmit power {'lowered' if index > before else 'raised'} to "
                                + (f"a limit of {30 - 2 * index} dBm" if index else "full power") + (f": {why}" if why else ""))
                        _event(device, dev_eui, text, at=at)
                        _power_note(device, at, text, 30 - 2 * index, 30 - 2 * before)
                    elif index != before:
                        _power_note(device, at, "The device went back to full power by itself after missing answers",
                                    30, 30 - 2 * before, warn=True)
                    if now_adr.get("power_refused") and not was.get("power_refused"):
                        _event(device, dev_eui, "The device did not accept a transmit power change. RadioHA stops asking",
                               warn=True, at=at)
                        _power_note(device, at, "The device did not accept a transmit power change. RadioHA stops asking"
                                    " until the settings are saved again", warn=True)
                    if now_adr.get("refused") and not was.get("refused"):
                        _event(device, dev_eui, "The device did not take up a faster data rate. RadioHA stops asking",
                               warn=True, at=at)
                    await self._commit(data)
                self._log(dev_eui, "uplink", counter=counter, fport=report[0] if report else None,
                          payload=report[1].hex() if report else None, size=len(payload), confirmed=ack,
                          adr=uses_adr, repeat=repeat or None, data_rate=reception.data_rate,
                          frequency_hz=reception.frequency_hz, mac=payload[8:8 + (payload[5] & 15)].hex() or None,
                          gateways=[{"gateway": self._key(seen), "rssi": copy.rssi, "snr": copy.snr}
                                    for seen, copy, _ in copies])
                down_view = None
                if downlink is not None:
                    down_view = {"counter": down_counter, "fport": application[0] if application else None,
                                 "payload": application[1].hex() if application else None, "size": len(downlink),
                                 "confirmed": (confirmed and application is not None) or None, "ack": ack or None,
                                 "mac": options.hex() or None}
            if stage == "offered":
                self._status(dev_eui, "joined")
            if on_decode is not None:
                on_decode(dev_eui, report, self._inspection(device, report, native_readings))
                inspected = True
            if not repeat and on_uplink is not None:
                on_uplink(dev_eui, address)
            if downlink is not None:
                result, used = await self._send_ranked(copies, downlink, 1)
                self._log(dev_eui, "downlink", gateway=self._key(used), result=result, **down_view)
                if options:
                    _LOGGER.debug("LoRaWAN MAC response for %s via %s returned %s", dev_eui, used, result)
                if request_id is not None:
                    await self._mark_request_result(dev_eui, address, request_key, request_id, result)
                    if not repeat and on_uplink is not None:
                        on_uplink(dev_eui, address)
        except Exception:
            _LOGGER.exception("Could not save the LoRaWAN session for %s", dev_eui)
            if on_decode is not None and not inspected:
                on_decode(None, None, {"ok": False, "message": "RadioHA could not process the LoRaWAN packet."})
        finally:
            if downlink is not None:
                self._downlinks.discard(dev_eui)

    async def _mark_request_result(self, dev_eui: str, address: int, request_key: str, request_id: int, result: str) -> None:
        async with self._lock:
            data = deepcopy(self._data)
            device = data["devices"][dev_eui]
            request = device.get(request_key)
            if device["active"]["address"] != address or not request or request["id"] != request_id or request["status"] != "queued":
                return
            if result == "NONE":
                request["status"] = "sent"
                if request.get("confirm"):
                    request["sent_to"] = address
                request.pop("error", None)
            else:
                request["error"] = result
            await self._commit(data)

    async def async_stop(self) -> None:
        self._closed = True
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
