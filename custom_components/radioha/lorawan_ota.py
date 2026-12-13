"""Firmware updates for ESPHome nodes that joined over LoRaWAN (LoRa or ESP-NOW): cut the image into pieces, send them
while the node listens without pause, resend what it reports missing. The node checks the SHA-256 and restarts."""
from __future__ import annotations

import asyncio
import base64
from hashlib import sha256
import logging
import math
import time

_LOGGER = logging.getLogger(__name__)

PORT = 204
MAX_IMAGE = 4 * 1024 * 1024
_BURST_HZ = 923_300_000
_FASTEST_SF, _SLOWEST_SF = 7, 10
# Each step slower takes about twice as long and reaches about 2.5 dB further. Least signal-to-noise each one needs at 500 kHz:
_NEEDED_SNR = {7: -7.5, 8: -10.0, 9: -12.5, 10: -15.0}
_SPARE_DB = 5.0           # headroom wanted when choosing a speed from the node's signal
_WIDER_DB = 6.0           # pieces go out 500 kHz wide, the node's messages arrive 125 kHz wide: four times the noise
_SLOW_DOWN_BELOW = 0.7    # share of a pass that must arrive, or the rest goes out one step slower
_SLOW_DOWN_AFTER = 24     # pieces sent before a pass is judged
_LORA_PIECE = 200
_LINK_PIECE = 180
_LINK_INTERVAL = 0.04
_LORA_DUTY = 3            # one piece per this many of its own time on air, so the gateway still hears other sensors
_SILENCE_S = 120          # no word from a node that should be answering
_RESTART_S = 180
ACTIVE = ("waiting", "sending", "checking", "restarting")


def image_id(image: bytes) -> str:
    """What the node reports for the firmware it runs: the hash ESP-IDF appends to an app image, first 8 bytes."""
    appended = len(image) > 56 and image[23] == 1
    return (image[-32:] if appended else sha256(image).digest())[:8].hex()


def _airtime(size: int, spreading_factor: int) -> float:
    symbols = 20.25 + max(math.ceil((8 * size - 4 * spreading_factor + 28) / (4 * spreading_factor)) * 5, 0)
    return symbols * (1 << spreading_factor) / 500_000


def speed_for(snr: float | None) -> int:
    """The fastest speed with headroom to spare for a node heard at this signal-to-noise ratio."""
    if snr is None:
        return _FASTEST_SF
    for sf in range(_FASTEST_SF, _SLOWEST_SF):
        if snr - _WIDER_DB >= _NEEDED_SNR[sf] + _SPARE_DB:
            return sf
    return _SLOWEST_SF


class _Session:
    def __init__(self, image: bytes, name: str, link: bool, sf: int = _FASTEST_SF, automatic: bool = True) -> None:
        self.image = image
        self.name = name
        self.link = link
        self.piece = _LINK_PIECE if link else _LORA_PIECE
        self.total = math.ceil(len(image) / self.piece)
        self.hash = sha256(image).digest()
        self.id = image_id(image)
        self.state = "waiting"
        self.error: str | None = None
        self.queue: list[int] = []
        self.confirmed = 0            # pieces the node said it holds
        self.sent_since = 0           # pieces sent since it last said
        self.sent = 0
        self.passes = 0
        self.created = self.heard = time.time()
        self.started: float | None = None
        self.finished: float | None = None
        self.automatic = automatic    # RadioHA may slow down when pieces are lost
        self.slowed = 0               # times it did
        self.node_sf = sf             # what the node last said it listens at
        self.tells_speed = False      # older node firmware does not say, and cannot change speed part-way
        self.set_speed(sf)
        self.task: asyncio.Task | None = None

    dev_eui = ""

    def set_speed(self, sf: int) -> None:
        self.sf = max(_FASTEST_SF, min(_SLOWEST_SF, sf))
        self.interval = _LINK_INTERVAL if self.link else max(0.2, _LORA_DUTY * _airtime(self.piece + 16, self.sf))

    def offer(self) -> bytes:
        return (b"\x01" + len(self.image).to_bytes(4, "little") + self.piece.to_bytes(2, "little")
                + bytes([self.sf]) + self.hash)

    def view(self) -> dict:
        held = min(self.total, self.confirmed + self.sent_since)
        remaining = None
        if self.state in ("sending", "checking"):
            remaining = round(len(self.queue) * self.interval + (6 if self.state == "sending" or self.queue else 3))
        elif self.state == "waiting":
            remaining = round(self.total * self.interval)
        return {"state": self.state, "error": self.error, "name": self.name, "size": len(self.image), "image_id": self.id,
                "pieces": self.total, "held": held, "confirmed": self.confirmed, "sent": self.sent, "passes": self.passes,
                "radio": "ESP-NOW" if self.link else "LoRa", "sf": None if self.link else self.sf,
                "automatic": self.automatic, "slowed": self.slowed, "can_change": self.tells_speed and not self.link,
                "created": self.created, "started": self.started,
                "finished": self.finished, "remaining_s": remaining, "now": time.time()}


class Updates:
    def __init__(self, joins) -> None:
        self._joins = joins
        self._sessions: dict[str, _Session] = {}
        self._running: dict[str, dict] = {}
        joins.updates = self

    def view(self, dev_eui: str) -> dict:
        session = self._sessions.get(dev_eui)
        self._expire(session)
        return {"running": self._running.get(dev_eui) or self._joins.firmware(dev_eui),
                "update": session.view() if session else None,
                "speeds": None if (route := self._joins.route(dev_eui)) is None or self._joins.is_link(route[0])
                else self.speeds(dev_eui)}

    def speeds(self, dev_eui: str, size: int = 0) -> dict:
        """What can be chosen for a LoRa node, and what its signal suggests."""
        snr = self._joins.signal(dev_eui)
        pieces = math.ceil(size / _LORA_PIECE)
        return {"snr": snr, "suggested": speed_for(snr),
                "choices": [{"sf": sf, "reach_db": round((sf - _FASTEST_SF) * 2.5, 1),
                             "seconds": round(pieces * max(0.2, _LORA_DUTY * _airtime(_LORA_PIECE + 16, sf))) if size else None,
                             "per_100kb_s": round(100_000 / _LORA_PIECE * max(0.2, _LORA_DUTY * _airtime(_LORA_PIECE + 16, sf)))}
                            for sf in range(_FASTEST_SF, _SLOWEST_SF + 1)]}

    def start(self, dev_eui: str, data: str, name: str, speed: int | None = None) -> None:
        try:
            image = base64.b64decode(data, validate=True)
        except ValueError as err:
            raise ValueError("The firmware file did not arrive whole.") from err
        if len(image) < 1024 or image[0] != 0xE9:
            raise ValueError("This is not an ESP32 firmware image. Choose the .ota.bin (or firmware.bin) file, not the factory one.")
        if len(image) > MAX_IMAGE:
            raise ValueError("The firmware is larger than 4 MB.")
        if (current := self._sessions.get(dev_eui)) is not None and current.state in ACTIVE:
            raise ValueError("An update is already under way for this node.")
        route = self._joins.route(dev_eui)
        if route is None:
            raise ValueError("Wait for the node's next message, so RadioHA knows which gateway reaches it.")
        if speed is not None and not _FASTEST_SF <= speed <= _SLOWEST_SF:
            raise ValueError("That speed is not offered.")
        chosen = speed if speed is not None else speed_for(self._joins.signal(dev_eui))
        session = self._sessions[dev_eui] = _Session(image, name[:80], self._joins.is_link(route[0]), chosen, speed is None)
        session.dev_eui = dev_eui
        how = "ESP-NOW" if session.link else f"LoRa at SF{chosen}{' (chosen from the signal)' if speed is None else ''}"
        self._note(dev_eui, f"Firmware update queued: {session.name or 'firmware'}, {len(image) // 1024} KB, over {how}")

    def change_speed(self, dev_eui: str, speed: int | None) -> None:
        """Another speed for a transfer under way. None hands the choice back to RadioHA."""
        session = self._sessions.get(dev_eui)
        if session is None or session.state not in ACTIVE or session.link:
            raise ValueError("No update over LoRa is under way for this node.")
        session.automatic = speed is None
        if speed is None or speed == session.sf:
            return
        if not _FASTEST_SF <= speed <= _SLOWEST_SF:
            raise ValueError("That speed is not offered.")
        if session.state != "waiting" and not session.tells_speed:
            raise ValueError("The firmware on this node cannot change speed part-way. Cancel and start again at the speed you want.")
        self._note(dev_eui, f"Firmware update speed changed by hand: SF{speed} (was SF{session.sf})")
        session.set_speed(speed)

    def cancel(self, dev_eui: str) -> None:
        session = self._sessions.get(dev_eui)
        if session is None or session.state not in ACTIVE:
            return
        was = session.state
        self._finish(session, "cancelled", None)
        if was in ("sending", "checking"):
            self._joins.spawn(self._send(dev_eui, session, [b"\x04"] * 3, session.node_sf))

    def busy(self, dev_eui: str, within: float = 300.0) -> bool:
        """An update is being sent, or ended moments ago: lost status messages and trial checks are not trouble."""
        session = self._sessions.get(dev_eui)
        return session is not None and (session.state in ("sending", "checking", "restarting")
                                        or time.time() - (session.finished or 0) < within)

    def offer(self, dev_eui: str) -> bytes | None:
        """The offer rides on the answer to the node's next message until the node takes it up."""
        session = self._sessions.get(dev_eui)
        return session.offer() if session is not None and session.state == "waiting" else None

    def heard(self, dev_eui: str, body: bytes) -> None:
        """A firmware message from the node (port 204)."""
        if len(body) >= 10 and body[0] == 0x82:
            state = {1: "on trial", 2: "went back to the previous firmware"}.get(body[9], "")
            before = self._running.get(dev_eui) or self._joins.firmware(dev_eui) or {}
            if (before.get("image_id"), before.get("state")) != (body[1:9].hex(), state):
                self._note(dev_eui, f"The device runs firmware {body[1:9].hex()[:8]}" + (f": {state}" if state else ""), body[9] == 2)
            self._running[dev_eui] = {"image_id": body[1:9].hex(), "state": state, "at": time.time()}
            self._joins.spawn(self._joins.async_note_firmware(dev_eui, self._running[dev_eui]))
            session = self._sessions.get(dev_eui)
            if session is not None and session.state in ("restarting", "checking", "sending"):
                if body[1:9].hex() == session.id:
                    self._finish(session, "done", None)
                else:
                    self._finish(session, "failed", "The node restarted with its old firmware.")
            return
        session = self._sessions.get(dev_eui)
        if session is None or len(body) < 6 or body[0] != 0x81 or session.state not in ACTIVE:
            return
        session.heard = time.time()
        state, held, total = body[1], int.from_bytes(body[2:4], "little"), int.from_bytes(body[4:6], "little")
        if state == 3:
            self._finish(session, "failed", "The node refused the firmware or its check of the whole image failed.")
            return
        if state == 2:
            session.state, session.confirmed, session.sent_since, session.queue = "restarting", session.total, 0, []
            took = f" in {round(time.time() - session.started)} s" if session.started else ""
            self._note(dev_eui, f"Firmware update: all {session.total} pieces arrived and checked{took}. The device restarts into it")
            return
        if total != session.total:
            return
        if len(body) % 4 == 3:             # the speed the node listens at follows the list of what is missing
            session.node_sf, session.tells_speed = body[-1], True
        if session.task is not None and not session.task.done():
            session.confirmed, session.sent_since = held, 0
            return                         # still sending the last list; the node asks again when it goes quiet
        arrived, sent = held - session.confirmed, session.sent_since
        session.confirmed, session.sent_since = held, 0
        if (session.automatic and session.tells_speed and not session.link and session.sf < _SLOWEST_SF
                and session.node_sf == session.sf
                and sent >= _SLOW_DOWN_AFTER and arrived < sent * _SLOW_DOWN_BELOW):
            # Too much was lost: twice as slow reaches further, and four times as slow when next to nothing arrived.
            session.set_speed(session.sf + (2 if arrived < sent * 0.2 else 1))
            session.slowed += 1
            self._note(dev_eui, f"Firmware update slowed to SF{session.sf}: only {arrived} of {sent} pieces arrived", True)
        missing: list[int] = []
        for offset in range(6, len(body) - 3, 4):   # a speed byte at the end is too short to be a run
            first = int.from_bytes(body[offset:offset + 2], "little")
            missing.extend(range(first, min(session.total, first + int.from_bytes(body[offset + 2:offset + 4], "little"))))
        if not missing:
            return
        if session.started is None:
            session.started = time.time()
            self._note(dev_eui, f"Firmware update started: {session.total} pieces")
        if len(missing) < session.total - held:
            # The message had room for only part of what is missing: the rest follows in order after its last run.
            missing.extend(range(missing[-1] + 1, session.total))
        session.queue = missing
        session.state = "sending"
        session.passes += 1
        session.task = self._joins.spawn(self._stream(dev_eui, session))

    async def _send(self, dev_eui: str, session: _Session, bodies: list[bytes], sf: int | None = None) -> int:
        """Send application messages now, in the window the node keeps open. Returns how many the gateway took."""
        sf = sf or session.sf
        interval = session.interval if sf == session.sf else max(0.2, _LORA_DUTY * _airtime(len(bodies[0]) + 13, sf))
        reserved = await self._joins.async_reserve_downlinks(dev_eui, len(bodies))
        if reserved is None:
            return 0
        taken = 0
        for counter, body in enumerate(bodies, reserved[0]):
            started = time.monotonic()
            result = await self._joins.async_send_now(dev_eui, counter, PORT, body, _BURST_HZ, sf)
            taken += result == "NONE"
            if result == "GATEWAY_UNAVAILABLE":
                return taken
            await asyncio.sleep(max(0.0, interval - (time.monotonic() - started)))
        return taken

    async def _stream(self, dev_eui: str, session: _Session) -> None:
        refused = told = 0
        try:
            while session.queue and session.state == "sending":
                if session.tells_speed and session.node_sf != session.sf:
                    # Tell the node the new speed at the one it still listens at, and wait for it to say so.
                    if told >= 15:
                        self._finish(session, "failed", "The node did not take up the new speed.")
                        return
                    told += 1
                    await self._send(dev_eui, session, [session.offer()] * 3, session.node_sf)
                    await asyncio.sleep(1.5 if told < 4 else 5)
                    continue
                told = 0
                batch = session.queue[:16]
                bodies = [b"\x02" + index.to_bytes(2, "little") + session.image[index * session.piece:(index + 1) * session.piece]
                          for index in batch]
                taken = await self._send(dev_eui, session, bodies)
                if session.state != "sending":
                    return
                del session.queue[:len(batch)]
                session.sent += taken
                session.sent_since += taken
                refused = refused + 1 if taken == 0 else 0
                if refused >= 5:
                    self._finish(session, "failed", "The gateway is not taking messages to send.")
                    return
            if session.state == "sending":
                session.state = "checking"
                session.heard = time.time()
        except Exception:
            _LOGGER.exception("Firmware update for %s stopped", dev_eui)
            self._finish(session, "failed", "RadioHA could not go on. See the log.")

    def _expire(self, session: _Session | None) -> None:
        if session is None:
            return
        quiet = time.time() - session.heard
        if session.state == "checking" and quiet > _SILENCE_S:
            self._finish(session, "failed", "The node stopped answering.")
        elif session.state == "restarting" and quiet > _RESTART_S:
            self._finish(session, "failed", "The node did not come back with the new firmware.")

    def _note(self, dev_eui: str, text: str, warn: bool = False) -> None:
        self._joins.note_event(dev_eui, text, warn)

    def _finish(self, session: _Session, state: str, error: str | None) -> None:
        session.state, session.error, session.finished = state, error, time.time()
        self._note(session.dev_eui, {"done": "Firmware update done: the device runs the new firmware and keeps it",
                                     "cancelled": "Firmware update cancelled"}.get(state) or f"Firmware update failed: {error}",
                   state == "failed")
        session.queue = []
        session.image = session.image if state in ACTIVE else b""
