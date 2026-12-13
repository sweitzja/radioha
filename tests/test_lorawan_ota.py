import asyncio
import base64
from hashlib import sha256
import unittest

import loader  # noqa: F401
from radioha import lorawan_ota as ota


class FakeJoins:
    def __init__(self, link=False):
        self.link = link
        self.sent = []
        self.updates = None
        self.counter = 0
        self.snr = None
        self.speeds = []
        self.answer = None
        self.events = []

    def note_event(self, dev_eui, text, warn=False):
        self.events.append((text, warn))

    def signal(self, dev_eui):
        return self.snr

    def route(self, dev_eui):
        return ("gw", "10.0.0.1")

    def is_link(self, eui):
        return self.link

    def firmware(self, dev_eui):
        return None

    def spawn(self, work):
        return asyncio.ensure_future(work)

    async def async_note_firmware(self, dev_eui, firmware):
        self.noted = firmware

    async def async_reserve_downlinks(self, dev_eui, count):
        first, self.counter = self.counter, self.counter + count
        return first, count

    async def async_send_now(self, dev_eui, counter, fport, body, frequency_hz, sf):
        self.sent.append((counter, fport, body))
        self.speeds.append(sf)
        if body[0] == 1 and self.updates is not None and self.answer is not None:
            self.updates.heard("AA", self.answer + bytes([body[7]]))
        return "NONE"


def image(size=1100):
    body = bytes([0xE9]) + bytes(22) + b"\x01" + bytes(range(256)) * (size // 256 + 1)
    body = body[:size - 32]
    return body + sha256(body).digest()


class OtaTest(unittest.IsolatedAsyncioTestCase):
    async def test_offer_stream_gaps_and_done(self):
        joins = FakeJoins(link=True)
        updates = ota.Updates(joins)
        firmware = image(1100)
        updates.start("AA", base64.b64encode(firmware).decode(), "node.ota.bin")
        session = updates._sessions["AA"]
        session.interval = 0
        offer = updates.offer("AA")
        self.assertEqual(offer[0], 1)
        self.assertEqual(int.from_bytes(offer[1:5], "little"), 1100)
        self.assertEqual(int.from_bytes(offer[5:7], "little"), 180)
        self.assertEqual(offer[8:], sha256(firmware).digest())
        self.assertEqual(session.total, 7)
        # The node takes it up: nothing held, everything missing.
        updates.heard("AA", bytes([0x81, 1, 0, 0, 7, 0, 0, 0, 7, 0]))
        self.assertIsNone(updates.offer("AA"))
        await session.task
        pieces = {int.from_bytes(body[1:3], "little"): body[3:] for _, port, body in joins.sent if port == 204 and body[0] == 2}
        self.assertEqual(b"".join(pieces[i] for i in range(7)), firmware)
        self.assertEqual(updates.view("AA")["update"]["state"], "checking")
        # One piece was lost: only that one goes out again.
        joins.sent.clear()
        updates.heard("AA", bytes([0x81, 1, 6, 0, 7, 0, 3, 0, 1, 0]))
        await session.task
        self.assertEqual([int.from_bytes(body[1:3], "little") for _, _, body in joins.sent], [3])
        updates.heard("AA", bytes([0x81, 2, 7, 0, 7, 0]))
        self.assertEqual(updates.view("AA")["update"]["state"], "restarting")
        updates.heard("AA", bytes([0x82]) + firmware[-32:-24] + bytes([1]))
        await asyncio.sleep(0)
        view = updates.view("AA")
        self.assertEqual(view["update"]["state"], "done")
        self.assertEqual(view["running"]["image_id"], ota.image_id(firmware))
        self.assertEqual([text.split(":")[0] for text, _ in joins.events], [
            "Firmware update queued", "Firmware update started", "Firmware update",
            "The device runs firmware " + ota.image_id(firmware)[:8], "Firmware update done"])
        self.assertFalse(any(warn for _, warn in joins.events))

    async def test_old_firmware_after_restart_is_a_failure(self):
        joins = FakeJoins()
        updates = ota.Updates(joins)
        updates.start("AA", base64.b64encode(image()).decode(), "x.bin")
        updates._sessions["AA"].state = "restarting"
        updates.heard("AA", bytes([0x82]) + bytes(8) + bytes([2]))
        await asyncio.sleep(0)
        view = updates.view("AA")
        self.assertEqual(view["update"]["state"], "failed")
        self.assertEqual(view["running"]["state"], "went back to the previous firmware")
        self.assertEqual(joins.events[1:], [
            ("The device runs firmware 00000000: went back to the previous firmware", True),
            ("Firmware update failed: The node restarted with its old firmware.", True)])

    def test_speed_follows_the_signal(self):
        self.assertEqual([ota.speed_for(snr) for snr in (None, 10, 3.5, 3, 1, -1.5, -2, -10)], [7, 7, 7, 8, 8, 9, 10, 10])

    async def test_slows_down_when_pieces_are_lost(self):
        joins = FakeJoins()
        updates = ota.Updates(joins)
        updates.start("AA", base64.b64encode(image(200 * 40)).decode(), "x.bin")
        session = updates._sessions["AA"]
        self.assertEqual(updates.offer("AA")[7], 7)
        updates.heard("AA", bytes([0x81, 1, 0, 0, 40, 0, 0, 0, 40, 0, 7]))
        session.interval = 0
        await session.task
        self.assertEqual(set(joins.speeds), {7})
        # Half of the 40 arrived: the rest goes out one step slower, after the node is told at the speed it listens at.
        joins.sent.clear(), joins.speeds.clear()
        joins.answer = bytes([0x81, 1, 20, 0, 40, 0, 20, 0, 20, 0])
        updates.heard("AA", bytes([0x81, 1, 20, 0, 40, 0, 20, 0, 20, 0, 7]))
        self.assertEqual(session.sf, 8)
        session.interval = 0
        await session.task
        self.assertEqual([body[0] for _, _, body in joins.sent[:3]], [1, 1, 1])
        self.assertEqual(joins.sent[0][2][7], 8)
        self.assertEqual(joins.speeds[:3], [7, 7, 7])
        self.assertEqual(set(joins.speeds[3:]), {8})
        self.assertEqual(updates.view("AA")["update"]["slowed"], 1)
        self.assertIn(("Firmware update slowed to SF8: only 20 of 40 pieces arrived", True), joins.events)
        # A chosen speed is kept whatever is lost.
        updates._sessions.clear()
        updates.start("AA", base64.b64encode(image(200 * 40)).decode(), "x.bin", 9)
        fixed = updates._sessions["AA"]
        updates.heard("AA", bytes([0x81, 1, 0, 0, 40, 0, 0, 0, 40, 0, 9]))
        fixed.interval = 0
        await fixed.task
        updates.heard("AA", bytes([0x81, 1, 2, 0, 40, 0, 2, 0, 38, 0, 9]))
        self.assertEqual(fixed.sf, 9)
        fixed.interval = 0
        await fixed.task

    async def test_refuses_what_is_not_firmware(self):
        updates = ota.Updates(FakeJoins())
        with self.assertRaises(ValueError):
            updates.start("AA", base64.b64encode(b"hello" * 400).decode(), "x.bin")


if __name__ == "__main__":
    unittest.main()
