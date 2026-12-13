"""LoRaWAN carried over ESP-NOW: join, answers through the best gateway, and ESPHome catalogs and reports."""

import asyncio
from copy import deepcopy
from hashlib import sha256
import struct
import unittest

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

import loader  # noqa: F401
from radioha import lorawan_esphome
from radioha.lorawan import Reception
from radioha.lorawan_join import KEY_PORT, LINK_RATE, OPEN_KEY, JoinManager, exchanged_key, _crypt_data, _data_mic, _mic

NEAR, FAR = "radioha-gateway", "garage-gateway"
DEV_EUI = "3485187AFFFE112233"[:16]
KEY = bytes.fromhex("000102030405060708090a0b0c0d0e0f")


def heard(payload, rssi):
    return Reception(payload, 2_412_000_000, rssi, None, LINK_RATE, 0, None)


class Node:
    """What the radioha_lorawan firmware does, in Python."""

    def __init__(self, key=KEY):
        self.key = key
        self.nonce, self.up, self.down = 0, 0, -1
        self.address = self.nwk = self.app = None

    def join(self):
        self.nonce += 1
        body = b"\x00" + bytes(8) + bytes.fromhex(DEV_EUI)[::-1] + self.nonce.to_bytes(2, "little")
        return body + _mic(self.key, body)

    def accept(self, packet):
        cipher = Cipher(algorithms.AES(self.key), modes.ECB())
        encryptor = cipher.encryptor()
        plain = encryptor.update(packet[1:]) + encryptor.finalize()
        assert _mic(self.key, b"\x20" + plain[:-4]) == plain[-4:]
        seed = plain[:6] + self.nonce.to_bytes(2, "little") + bytes(7)
        encryptor = cipher.encryptor()
        keys = encryptor.update(b"\x01" + seed + b"\x02" + seed) + encryptor.finalize()
        self.nwk, self.app, self.address = keys[:16], keys[16:], plain[6:10]

    def uplink(self, port, payload, options=b""):
        body = b"\x40" + self.address + bytes([len(options)]) + (self.up & 0xFFFF).to_bytes(2, "little") + options
        body += bytes([port]) + _crypt_data(self.app, payload, self.address, self.up, 0)
        frame = body + _data_mic(self.nwk, body, self.up, 0)
        self.up += 1
        return frame

    def downlink(self, frame):
        self.down += 1
        assert frame[1:5] == self.address
        assert _data_mic(self.nwk, frame[:-4], self.down, 1) == frame[-4:]
        start = 8 + (frame[5] & 15)
        self.message = (frame[start], _crypt_data(self.app, frame[start + 1:-4], self.address, self.down, 1)) if start < len(frame) - 4 else None
        return frame[8:start]


class LinkTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.saved, self.sent, self.fail = {}, [], set()
        self.uplinks = []

        async def save(value):
            self.saved = deepcopy(value)

        async def send(gateway, source, packet):
            self.sent.append((gateway, packet))
            return "GATEWAY_UNAVAILABLE" if gateway in self.fail else "NONE"

        self.manager = JoinManager({}, {}, save, send, lambda: None)
        self.node = Node()

    async def asyncTearDown(self):
        await self.manager.async_stop()

    async def settle(self):
        await asyncio.sleep(0.35)

    async def join(self):
        request = self.node.join()
        self.manager.observe(FAR, heard(request, -80))
        self.manager.observe(NEAR, heard(request, -45))
        row = self.manager.view()[0]
        self.assertEqual((row["status"], row["gateway"], row["rssi"]), ("pending", NEAR, -45))
        await self.manager.async_approve(DEV_EUI, row["gateway"], KEY.hex())
        await self.settle()
        gateway, packet = self.sent.pop()
        self.assertEqual(gateway, NEAR)
        self.assertEqual(len(packet["link"]), 17)        # no channel list for a link without channels
        self.node.accept(packet["link"])

    def send_up(self, frame, near=-45, far=-80):
        results = []
        for gateway, rssi in ((FAR, far), (NEAR, near)):
            if rssi is not None:
                results.append(self.manager.observe(gateway, heard(frame, rssi),
                                                    on_uplink=lambda eui, address: self.uplinks.append(eui),
                                                    on_decode=lambda eui, report, result: self.decoded.append(report)))
        return results

    async def test_join_and_answer_through_the_best_gateway(self):
        self.decoded = []
        await self.join()
        # A link check is answered by the gateway that heard the node best, counting both gateways.
        self.assertEqual(self.send_up(self.node.uplink(202, b"\x00\x01hello", options=b"\x02")), [True, True])
        await self.settle()
        gateway, packet = self.sent.pop()
        self.assertEqual(gateway, NEAR)
        options = self.node.downlink(packet["link"])
        self.assertEqual(options[:3], bytes([0x02, 50, 2]))                    # -45 dBm is 50 dB above the floor
        self.assertEqual(self.decoded[0], (202, b"\x00\x01hello"))
        self.assertEqual(self.uplinks, [DEV_EUI])
        self.assertEqual(self.manager.view()[0]["status"], "joined")
        session = self.saved["devices"][DEV_EUI]["active"]
        self.assertEqual(session["last_reception"]["gateway"], NEAR)

    async def test_next_gateway_answers_when_the_best_cannot(self):
        self.decoded = []
        await self.join()
        self.fail.add(NEAR)
        self.send_up(self.node.uplink(202, b"\x00\x01x", options=b"\x02"))
        await self.settle()
        self.assertEqual([gateway for gateway, _ in self.sent], [NEAR, FAR])
        self.node.downlink(self.sent[-1][1]["link"])

    async def test_a_gateway_that_moves_closer_takes_over(self):
        self.decoded = []
        await self.join()
        self.send_up(self.node.uplink(202, b"\x00\x01x", options=b"\x02"), near=-90, far=-50)
        await self.settle()
        self.assertEqual(self.sent.pop()[0], FAR)
        self.assertEqual(self.saved["devices"][DEV_EUI]["active"]["last_reception"]["gateway"], FAR)

    async def test_open_key_device_is_approved_without_a_key(self):
        self.decoded = []
        self.node = Node(OPEN_KEY)
        self.manager.observe(NEAR, heard(self.node.join(), -45))
        row = self.manager.view()[0]
        self.assertTrue(row["open_key"])
        await self.manager.async_approve(DEV_EUI, row["gateway"], None)
        await self.settle()
        self.node.accept(self.sent.pop()[1]["link"])
        self.assertEqual(self.send_up(self.node.uplink(202, b"\x00\x01x"), far=None), [True])
        await self.settle()
        self.assertTrue(self.manager.view()[0]["open_key"])
        self.assertEqual(self.manager.view()[0]["status"], "joined")

    async def test_a_keyed_device_cannot_be_approved_without_its_key(self):
        self.manager.observe(NEAR, heard(self.node.join(), -45))
        self.assertFalse(self.manager.view()[0]["open_key"])
        with self.assertRaises(ValueError):
            await self.manager.async_approve(DEV_EUI, NEAR, None)
        self.assertNotIn(DEV_EUI, self.saved.get("devices", {}))

    async def open_join(self):
        self.decoded = []
        self.node = Node(OPEN_KEY)
        self.manager.observe(NEAR, heard(self.node.join(), -45))
        await self.manager.async_approve(DEV_EUI, NEAR, None)
        await self.settle()
        self.node.accept(self.sent.pop()[1]["link"])

    async def exchange(self):
        """The device's side of the key exchange; returns the key it ends up with."""
        private = X25519PrivateKey.generate()
        public = private.public_key().public_bytes_raw()
        self.send_up(self.node.uplink(KEY_PORT, b"\x01" + public), far=None)
        await self.settle()
        self.node.downlink(self.sent.pop()[1]["link"])
        port, answer = self.node.message
        self.assertEqual((port, answer[0], len(answer)), (KEY_PORT, 2, 37))
        key, check = exchanged_key(private.exchange(X25519PublicKey.from_public_bytes(answer[1:33])), public, answer[1:33])
        self.assertEqual(check, answer[33:])
        return key

    async def test_open_key_is_replaced_by_a_key_agreed_over_the_air(self):
        await self.open_join()
        key = await self.exchange()
        self.assertNotEqual(key, OPEN_KEY)
        self.assertEqual(self.saved["devices"][DEV_EUI]["root_key"], OPEN_KEY.hex())     # kept until the new key is used
        # The device joins again with the agreed key, and that key becomes its only key.
        nonce = self.node.nonce
        self.node = Node(key)
        self.node.nonce = nonce
        self.manager.observe(NEAR, heard(self.node.join(), -45))
        await self.settle()
        self.node.accept(self.sent.pop()[1]["link"])
        device = self.saved["devices"][DEV_EUI]
        self.assertEqual((device["root_key"], device["key_origin"], "key_exchange" in device), (key.hex(), "exchange", False))
        self.assertEqual(self.send_up(self.node.uplink(202, b"\x00\x01x"), far=None), [True])
        await self.settle()
        row = self.manager.view()[0]
        self.assertEqual((row["status"], row["open_key"], row["key_origin"]), ("joined", False, "exchange"))
        # The open key no longer works for this device: nothing is answered and nothing changes.
        old = Node(OPEN_KEY)
        old.nonce = self.node.nonce + 5
        self.sent.clear()
        self.manager.observe(NEAR, heard(old.join(), -45))
        await self.settle()
        self.assertEqual(self.sent, [])
        self.assertEqual(self.saved["devices"][DEV_EUI]["root_key"], key.hex())

    async def test_a_repeated_exchange_request_gets_the_same_answer(self):
        await self.open_join()
        private = X25519PrivateKey.generate()
        public = private.public_key().public_bytes_raw()
        answers = []
        for _ in range(2):
            self.send_up(self.node.uplink(KEY_PORT, b"\x01" + public), far=None)
            await self.settle()
            self.node.downlink(self.sent.pop()[1]["link"])
            answers.append(self.node.message[1])
        self.assertEqual(answers[0], answers[1])

    async def test_a_device_with_its_own_key_cannot_exchange(self):
        await self.join()
        self.decoded = []
        self.send_up(self.node.uplink(KEY_PORT, b"\x01" + bytes(range(32))), far=None)
        await self.settle()
        # Routine replies (such as the status request) may still go out, but never a key-exchange answer.
        for _, packet in self.sent:
            self.node.downlink(packet["link"])
            self.assertIsNone(self.node.message)
        self.assertNotIn("key_exchange", self.saved["devices"][DEV_EUI])

    async def test_replayed_uplink_is_refused(self):
        self.decoded = []
        await self.join()
        frame = self.node.uplink(202, b"\x00\x01x")
        self.send_up(frame, far=None)
        await self.settle()
        await asyncio.sleep(1.6)                       # later than the same transmission could still be arriving
        self.assertEqual(self.send_up(frame, far=None), [False])


class CatalogTests(unittest.TestCase):
    def catalog(self):
        def text(value):
            return bytes([len(value.encode())]) + value.encode()
        body = struct.pack(">I", 60) + text("Porch node") + b"\x02"
        body += b"\x00" + bytes(4) + b"\x00\x00\x00\x01" + bytes([1, 1, 0]) + text("Temperature") + text("°C") + text("temperature")
        body += b"\x01" + bytes(4) + b"\x00\x00\x00\x02" + bytes([0, 0, 0]) + text("Door") + text("") + text("door")
        return body

    def test_fragments_become_a_catalog_and_a_report(self):
        assembler = lorawan_esphome.Assembler()
        body = self.catalog()
        half = len(body) // 2
        self.assertIsNone(assembler.accept("aa", 201, bytes([0, 2]) + body[:half], 10))
        message = assembler.accept("aa", 201, bytes([1, 2]) + body[half:], 11)
        self.assertEqual(message, body)
        dev = {"state": {}}
        changed, summary = lorawan_esphome.apply(dev, 201, message, 11)
        self.assertTrue(changed)
        self.assertEqual((dev["esphome_name"], len(dev["esphome_sensors"]), dev["state"]["report_interval_s"]), ("Porch node", 2, 60))
        report = sha256(body).digest()[:4] + b"\x03" + struct.pack(">f", 21.5) + b"\x01"
        whole = assembler.accept("aa", 202, bytes([0, 1]) + report, 12)
        lorawan_esphome.apply(dev, 202, whole, 12)
        self.assertEqual(sorted(dev["state"]["readings"].values(), key=str), [21.5, True])
        self.assertEqual(dev["esphome_report_at"], 12)
        self.assertFalse(lorawan_esphome.apply(dev, 201, message, 13)[0])     # the same catalog again changes nothing

    def test_report_for_another_catalog_waits(self):
        dev = {"state": {}}
        with self.assertRaises(ValueError):
            lorawan_esphome.apply(dev, 202, bytes(4) + b"\x00", 1)


if __name__ == "__main__":
    unittest.main()
