"""Exercise approval, receive-window timing, and session confirmation without RF."""

import asyncio
import base64
from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

import loader  # noqa: F401
from radioha.lorawan import PacketForwarder, Reception
from radioha import lorawan_codec, lorawan_sensecap
from radioha.lorawan_join import JoinManager, JoinRequest, OPEN_KEY, _crypt_data, _data_mic, _mic
from radioha.lorawan_profiles import PROFILES
from radioha.tracker import Tracker, packet_view

GATEWAY = "3c8427fffeee8134"
FAR_GATEWAY = "3c8427fffeee9999"
DEV_EUI = "1122334455667788"
KEY = bytes.fromhex("2b7e151628aed2a6abf7158809cf4f3c")
PEER = ("192.0.2.10", 7000)


def request(nonce):
    body = bytes.fromhex("00 0102030405060708 8877665544332211") + nonce.to_bytes(2, "little")
    return Reception(body + _mic(KEY, body), 904_500_000, -48, 13.2, "SF10BW125", 0xFFFF0000, None, PEER[0])


def open_request(nonce):
    """A join request signed with the public open key, as a device sends after it is reset and loses its agreed key."""
    body = bytes.fromhex("00 0102030405060708 8877665544332211") + nonce.to_bytes(2, "little")
    return Reception(body + _mic(OPEN_KEY, body), 904_500_000, -48, 13.2, "SF10BW125", 0xFFFF0000, None, PEER[0])


class JoinTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.clock = SimpleNamespace(now=1000)
        clock = patch("radioha.lorawan_join.time", SimpleNamespace(time=lambda: self.clock.now, monotonic=lambda: self.clock.now,
                                                                  time_ns=lambda: int(self.clock.now * 1_000_000_000)))
        clock.start()
        self.addCleanup(clock.stop)
        self.saved = {}
        self.sent = []
        self.tx_status = []
        self.manager = self.build_manager()

    def build_manager(self):
        async def save(value):
            self.saved = deepcopy(value)

        async def send(gateway, source, packet):
            self.sent.append((gateway, source, packet))
            self.assertTrue(self.saved["devices"][DEV_EUI])
            return self.tx_status.pop(0) if self.tx_status else "NONE"

        return JoinManager({GATEWAY: {"channel_plan": "US915 sub-band 2"}}, deepcopy(self.saved), save, send, lambda: None)

    async def asyncTearDown(self):
        await self.manager.async_stop()

    async def approve(self):
        await self.manager.async_approve(DEV_EUI, f"lorawan-{GATEWAY}", KEY.hex())

    async def test_approves_old_request_and_accepts_fresh_one_after_restart(self):
        self.manager.observe(GATEWAY, request(1))
        self.assertEqual(self.manager.view()[0]["status"], "pending")
        with self.assertRaisesRegex(ValueError, "does not match"):
            await self.manager.async_approve(DEV_EUI, f"lorawan-{GATEWAY}", "00" * 16)
        self.clock.now += 9
        await self.approve()
        self.assertEqual(self.sent, [])
        self.assertEqual(self.manager.view()[0]["status"], "ready")
        await self.manager.async_stop()
        self.manager = self.build_manager()
        self.manager.observe(GATEWAY, request(2))
        await asyncio.sleep(0)
        gateway, source, packet = self.sent[0]
        self.assertEqual((gateway, source), (GATEWAY, PEER[0]))
        self.assertEqual((packet["tmst"], packet["freq"], packet["datr"]), (0x4B4B40, 925.1, "SF10BW500"))
        content = base64.b64decode(packet["data"])
        encryptor = Cipher(algorithms.AES(KEY), modes.ECB()).encryptor()
        decoded = encryptor.update(content[1:]) + encryptor.finalize()
        self.assertEqual(content[0], 0x20)
        self.assertEqual(decoded[10:12], b"\x08\x01")
        self.assertEqual(decoded[12:28], bytes.fromhex("00 ff 00 00 00 00 00 00 02 00 00 00 00 00 00 01"))
        self.assertEqual(decoded[-4:], _mic(KEY, content[:1] + decoded[:-4]))
        self.assertEqual(self.manager.view()[0]["status"], "waiting_uplink")
        self.manager.observe(GATEWAY, request(2))
        await asyncio.sleep(0)
        self.assertEqual(len(self.sent), 1)

        offered = self.saved["devices"][DEV_EUI]["offered"]
        address = offered["address"].to_bytes(4, "little")
        body = b"\x40" + address + bytes(3) + b"\x01\xaa"
        b0 = b"\x49" + bytes(5) + address + bytes(5) + bytes([len(body)])
        uplink = body + _mic(bytes.fromhex(offered["nwk_key"]), b0 + body)
        attributed = []
        confirm = lambda eui, address: attributed.append((eui, address))
        self.manager.observe(GATEWAY, replace(request(2), payload=uplink[:-1] + bytes([uplink[-1] ^ 1])), on_uplink=confirm)
        await asyncio.sleep(0)
        self.assertEqual(self.manager.view()[0]["status"], "waiting_uplink")
        self.assertFalse(attributed)
        self.manager.observe(GATEWAY, replace(request(2), payload=uplink), on_uplink=confirm)
        await asyncio.sleep(0)
        self.assertEqual(self.manager.view()[0]["status"], "joined")
        self.assertEqual(self.saved["devices"][DEV_EUI]["active"]["fcnt"], 0)
        self.assertEqual(attributed, [(DEV_EUI, offered["address"])])
        self.manager.observe(GATEWAY, replace(request(2), payload=uplink), on_uplink=confirm)
        await asyncio.sleep(0)
        self.assertEqual(len(attributed), 1)
        restored = Tracker()
        for device in self.manager.joined_devices():
            restored.restore_lorawan_device(*device)
        dev = restored.devices[f"lorawan:{DEV_EUI}"]
        self.assertEqual((dev["protocol"], dev["packets"], dev["last_seen"]), ("lorawan", 1, self.clock.now))
        self.assertEqual(dev["signal"][f"lorawan-{GATEWAY}"]["rssi"], -48)
        self.assertNotIn(KEY.hex(), json.dumps(self.manager.view()))

    def _private_device(self, **extra):
        """A registered device on a private key with an active session, as after a key exchange."""
        self.saved = {"devices": {DEV_EUI: {"join_eui": "0807060504030201", "root_key": KEY.hex(),
                      "key_origin": "exchange", "nonces": [1], "gateway": GATEWAY,
                      "active": {"address": 0x111, "fcnt": 3}, **extra}}}
        self.manager = self.build_manager()

    def test_join_disposition_classifies_resend_regression_and_open_key(self):
        def jr(nonce, key=KEY):
            body = bytes.fromhex("00 0102030405060708 8877665544332211") + nonce.to_bytes(2, "little")
            return JoinRequest.parse(body + _mic(key, body))
        device = {"join_eui": "0807060504030201", "root_key": KEY.hex(), "nonces": [2, 5]}
        d = self.manager._join_disposition
        self.assertEqual(d(device, jr(3)), "ok")                         # fresh nonce, current key
        self.assertEqual(d(device, jr(2)), "nonce_heal")                 # an older nonce returned: counter regressed
        self.assertEqual(d(device, jr(5)), "reject")                     # a resend of the latest nonce: ignore
        self.assertEqual(d(device, jr(1, OPEN_KEY)), "reprovision")      # back on the public open key: a reset
        self.assertEqual(d({**device, "join_eui": "FFFFFFFFFFFFFFFF"}, jr(3)), "reject")   # wrong network
        self.assertEqual(d({**device, "root_key": OPEN_KEY.hex()}, jr(3, OPEN_KEY)), "ok")  # already open: normal

    async def test_open_key_rejoin_of_private_device_is_held_and_flagged(self):
        self._private_device()
        self.manager.observe(GATEWAY, open_request(7))
        await asyncio.sleep(0)
        self.assertEqual(self.sent, [])                                  # secure default: held, never auto-accepted
        dev = self.saved["devices"][DEV_EUI]
        self.assertEqual(dev["root_key"], KEY.hex())                     # key untouched by the unproven open-key join
        self.assertEqual(dev["reset_seen"]["nonce"], 7)                  # surfaced for the warned reset button
        self.assertTrue(self.manager.downlink_view(DEV_EUI)["reset_seen"])

    async def test_reprovision_button_resets_to_open_key_and_clears_nonces(self):
        self._private_device(reset_seen={"at": 1, "gateway": GATEWAY, "nonce": 7})
        await self.manager.async_reprovision(DEV_EUI)
        dev = self.saved["devices"][DEV_EUI]
        self.assertEqual(dev["root_key"], OPEN_KEY.hex())                # dropped to open key to agree a new one
        self.assertEqual(dev["nonces"], [])
        self.assertNotIn("key_origin", dev)
        self.assertNotIn("reset_seen", dev)

    async def test_auto_mode_reprovisions_an_open_key_rejoin(self):
        self._private_device(reprovision_mode="auto")
        self.manager.observe(GATEWAY, open_request(7))
        await asyncio.sleep(0)
        self.assertEqual(len(self.sent), 1)                              # insecure mode: accepted without a button
        dev = self.saved["devices"][DEV_EUI]
        self.assertEqual(dev["root_key"], OPEN_KEY.hex())
        self.assertNotIn("key_origin", dev)

    async def test_reprovision_mode_defaults_manual_and_toggles(self):
        self._private_device()
        dev = self.saved["devices"][DEV_EUI]
        self.assertEqual(self.manager._reprovision_mode(dev), "manual")
        await self.manager.async_set_reprovision_mode(DEV_EUI, "auto")
        self.assertEqual(self.saved["devices"][DEV_EUI]["reprovision_mode"], "auto")
        await self.manager.async_set_reprovision_mode(DEV_EUI, "manual")
        self.assertNotIn("reprovision_mode", self.saved["devices"][DEV_EUI])
        with self.assertRaises(ValueError):
            await self.manager.async_set_reprovision_mode(DEV_EUI, "bogus")

    async def test_nonce_regression_with_the_real_key_is_healed(self):
        self._private_device(nonces=[1, 2, 7])
        self.manager.observe(GATEWAY, request(2))                        # older nonce, signed with the real key
        await asyncio.sleep(0)
        self.assertEqual(len(self.sent), 1)                              # accepted: the device kept its key
        self.assertEqual(self.saved["devices"][DEV_EUI]["root_key"], KEY.hex())  # no downgrade

    async def test_gateway_rejection_uses_join_rx2(self):
        self.manager.observe(GATEWAY, request(1))
        self.tx_status.append("COLLISION_PACKET")
        await self.approve()
        await asyncio.sleep(0)
        self.assertEqual([p[2]["freq"] for p in self.sent], [925.1, 923.3])
        self.assertEqual(self.sent[1][2]["datr"], "SF12BW500")

    async def test_application_report_and_confirmed_interval_change(self):
        self.manager.observe(GATEWAY, request(1))
        await self.approve()
        await asyncio.sleep(0)
        session = self.saved["devices"][DEV_EUI]["offered"]
        address = session["address"].to_bytes(4, "little")
        app_key, nwk_key = bytes.fromhex(session["app_key"]), bytes.fromhex(session["nwk_key"])

        def uplink(counter, seconds, confirmed=False):
            sample = bytes.fromhex("0006061a1e") + (seconds * 1000).to_bytes(4, "big") + b"\x00"
            body = bytes([0x80 if confirmed else 0x40]) + address + b"\x00" + counter.to_bytes(2, "little") + b"\x02"
            body += _crypt_data(app_key, sample, address, counter, 0)
            return replace(request(1), payload=body + _data_mic(nwk_key, body, counter, 0))

        self.manager.observe(GATEWAY, uplink(0, 3600))
        await asyncio.sleep(0)
        await self.manager.async_configure(DEV_EUI, "makerfabs_agrosense_soil", None)
        view = self.manager.app_view(DEV_EUI)
        self.assertEqual(view["readings"], {"soil_adc": 1562, "battery_v": 3.0, "report_interval_s": 3600})
        await self.manager.async_manage_profile("update", "makerfabs_agrosense_soil", manufacturer="Makerfabs",
                                                name="Soil moisture test", model="AGLWSM01")
        self.assertEqual(self.manager.app_view(DEV_EUI)["readings"], view["readings"])
        with self.assertRaisesRegex(ValueError, "devices using"):
            await self.manager.async_manage_profile("delete", "makerfabs_agrosense_soil")
        with self.assertRaisesRegex(ValueError, "does not support"):
            await self.manager.async_configure(DEV_EUI, None, 4)
        await self.manager.async_configure(DEV_EUI, None, 10)
        self.assertEqual(self.manager.app_view(DEV_EUI)["interval"]["request"], {"minutes": 10, "status": "queued"})
        self.manager.observe(GATEWAY, uplink(1, 3600, confirmed=True))
        await asyncio.sleep(0)
        packet = self.sent[-1][2]
        self.assertEqual((packet["tmst"], packet["freq"]), (0xE4240, 925.1))
        body = base64.b64decode(packet["data"])
        self.assertEqual(body[:9], b"\x60" + address + b"\x20\x00\x00\x01")
        self.assertEqual(_crypt_data(app_key, body[9:-4], address, 0, 1), b"\x00\x00\x02\x58")
        self.assertEqual(body[-4:], _data_mic(nwk_key, body[:-4], 0, 1))
        self.assertEqual(self.manager.app_view(DEV_EUI)["interval"]["request"], {"minutes": 10, "status": "sent"})
        synced_at = self.clock.now + 60
        self.manager.observe(GATEWAY, uplink(2, 600), received_at=synced_at)
        await asyncio.sleep(0)
        request_view = {"minutes": 10, "status": "confirmed", "synced_at": synced_at}
        self.assertEqual(self.manager.app_view(DEV_EUI)["interval"]["request"], request_view)
        self.assertEqual(self.saved["devices"][DEV_EUI]["active"]["next_down_counter"], 1)
        self.saved["devices"][DEV_EUI]["interval_request"].pop("synced_at")
        restored = self.build_manager()
        try:
            self.assertEqual(restored.app_view(DEV_EUI)["interval"]["request"], request_view)
            restored.observe(GATEWAY, uplink(3, 600), received_at=synced_at + 600)
            await asyncio.gather(*restored._tasks)
            self.assertEqual(restored.app_view(DEV_EUI)["interval"]["request"]["synced_at"], synced_at + 600)
        finally:
            await restored.async_stop()

    async def test_adr_raises_the_data_rate_after_ten_strong_uplinks(self):
        self.manager.observe(GATEWAY, request(1))
        await self.approve()
        await asyncio.gather(*self.manager._tasks)
        session = self.saved["devices"][DEV_EUI]["offered"]
        address = session["address"].to_bytes(4, "little")
        app_key, nwk_key = bytes.fromhex(session["app_key"]), bytes.fromhex(session["nwk_key"])

        async def uplink(counter, control, options=b"", rate="SF10BW125"):
            body = b"\x40" + address + bytes([control | len(options)]) + counter.to_bytes(2, "little") + options
            body += b"\x02" + _crypt_data(app_key, b"\x00", address, counter, 0)
            self.clock.now += 60
            self.manager.observe(GATEWAY, replace(request(1), payload=body + _data_mic(nwk_key, body, counter, 0), data_rate=rate))
            await asyncio.gather(*self.manager._tasks)

        self.saved["devices"][DEV_EUI]["tx_power"] = {"mode": "off"}   # this test is about the data rate alone
        self.manager._data = self.saved
        sent = len(self.sent)
        for counter in range(9):
            await uplink(counter, 0x80, rate="SF9BW125")
        self.assertEqual(len(self.sent), sent)                      # still measuring: nothing to say
        self.assertEqual(self.manager.app_view(DEV_EUI)["data_rate"]["state"], "measuring")
        await uplink(9, 0x80, rate="SF9BW125")
        down = base64.b64decode(self.sent[-1][2]["data"])
        # 13.2 dB heard, -12.5 dB needed at SF9, 10 dB kept in hand: 15 dB spare, so straight to DR3 on sub-band 2.
        commands = bytes.fromhex("03 30 0200 71  03 30 00ff 01")
        self.assertEqual(down[:-4], b"\x60" + address + b"\x8a\x00\x00" + commands)
        self.assertEqual(self.manager.app_view(DEV_EUI)["data_rate"], {
            "state": "requested", "dr": 3, "samples": 10, "needed": 10, "best_snr": 13.2})
        sent = len(self.sent)
        await uplink(10, 0x80, b"\x03\x07\x03\x07", rate="SF7BW125")
        self.assertEqual(len(self.sent), sent)
        self.assertEqual(self.manager.app_view(DEV_EUI)["data_rate"]["state"], "raised")
        # A device asking whether anyone still hears it gets an empty downlink, or it would slow down again.
        await uplink(11, 0xC0, rate="SF7BW125")
        self.assertEqual(len(self.sent), sent + 1)
        self.assertEqual(base64.b64decode(self.sent[-1][2]["data"])[:-4], b"\x60" + address + b"\x80\x01\x00")

    async def test_history_records_join_rate_changes_and_missed_messages(self):
        self.manager.observe(GATEWAY, request(1))
        await self.approve()
        await asyncio.gather(*self.manager._tasks)
        session = self.saved["devices"][DEV_EUI]["offered"]
        address = session["address"].to_bytes(4, "little")
        app_key, nwk_key = bytes.fromhex(session["app_key"]), bytes.fromhex(session["nwk_key"])

        async def uplink(counter, options=b"", rate="SF9BW125"):
            body = b"\x40" + address + bytes([0x80 | len(options)]) + counter.to_bytes(2, "little") + options
            body += b"\x02" + _crypt_data(app_key, b"\x00", address, counter, 0)
            self.clock.now += 60
            self.manager.observe(GATEWAY, replace(request(1), payload=body + _data_mic(nwk_key, body, counter, 0), data_rate=rate))
            await asyncio.gather(*self.manager._tasks)

        for counter in range(10):
            await uplink(counter)
        await uplink(10, b"\x03\x07\x03\x07", rate="SF7BW125")
        await uplink(11, rate="SF7BW125")
        await uplink(14, rate="SF8BW125")          # two lost, and the device went slower by itself
        self.saved["devices"][DEV_EUI]["key_origin"] = "exchange"   # one of RadioHA's own nodes: a jump to a 32 is a restart
        self.manager._data = self.saved
        await uplink(32, rate="SF8BW125")
        self.manager.note_event(DEV_EUI, "Firmware update failed: test", True)
        await asyncio.gather(*self.manager._tasks)
        events = self.manager.app_view(DEV_EUI)["events"]
        texts = [event["text"] for event in reversed(events)]
        self.assertTrue(texts[0].startswith("Joined at SF9BW125 through "), texts[0])
        self.assertEqual(texts[1:], [
            "Data rate raised to DR3 (SF7): best signal-to-noise 13.2 dB",
            "2 messages from the device not heard (counter 11 to 14)",
            "The device slowed to DR2 (SF8) by itself from DR3 (SF7): it missed an answer",
            "The device restarted after a reset or a loss of power (its counter skipped from 14 to 32)",
            "Firmware update failed: test"])
        self.assertEqual([event.get("warn", False) for event in reversed(events)], [False, False, True, True, True, True])
        self.assertEqual(self.saved["devices"][DEV_EUI]["events"][-1]["text"], "Firmware update failed: test")

    async def test_adr_acts_after_two_uplinks_at_dr0(self):
        self.manager.observe(GATEWAY, request(1))
        await self.approve()
        await asyncio.gather(*self.manager._tasks)
        session = self.saved["devices"][DEV_EUI]["offered"]
        address = session["address"].to_bytes(4, "little")
        nwk_key = bytes.fromhex(session["nwk_key"])

        async def uplink(counter, snr):
            body = b"\x40" + address + b"\x80" + counter.to_bytes(2, "little")
            self.clock.now += 60
            self.manager.observe(GATEWAY, replace(request(1), payload=body + _data_mic(nwk_key, body, counter, 0), snr=snr))
            await asyncio.gather(*self.manager._tasks)

        sent = len(self.sent)
        await uplink(0, 13.0)
        self.assertEqual(len(self.sent), sent)
        self.assertEqual(self.manager.app_view(DEV_EUI)["data_rate"]["needed"], 2)
        # The weaker of the two readings decides: -2 dB heard, -15 needed, 10 in hand leaves 3 dB, one step to DR1.
        await uplink(1, -2.0)
        down = base64.b64decode(self.sent[-1][2]["data"])
        self.assertEqual(down[8:-4], bytes.fromhex("03 10 0200 71  03 10 00ff 01"))

    def two_gateways(self):
        async def save(value):
            self.saved = deepcopy(value)

        async def send(gateway, source, packet):
            self.sent.append((gateway, source, packet))
            return self.tx_status.pop(0) if self.tx_status else "NONE"

        return JoinManager({GATEWAY: {"channel_plan": "US915 sub-band 2"}, FAR_GATEWAY: {"channel_plan": "US915 sub-band 2"}},
                           deepcopy(self.saved), save, send, lambda: None)

    async def join_through_two_gateways(self):
        """Join with the far gateway's weak copy arriving first; return (address, network key)."""
        self.manager = self.two_gateways()
        self.manager.observe(FAR_GATEWAY, replace(request(1), rssi=-118, snr=-9.0, timestamp_us=5_000_000, source_ip="192.0.2.20"))
        self.manager.observe(GATEWAY, request(1))
        await self.approve()
        await asyncio.gather(*self.manager._tasks)
        session = self.saved["devices"][DEV_EUI]["offered"]
        return session["address"].to_bytes(4, "little"), bytes.fromhex(session["nwk_key"])

    async def test_join_accept_goes_out_through_the_gateway_that_heard_best(self):
        await self.join_through_two_gateways()
        gateway, source, packet = self.sent[0]
        self.assertEqual((gateway, source), (GATEWAY, PEER[0]))
        self.assertEqual(packet["tmst"], (0xFFFF0000 + 5_000_000) & 0xFFFFFFFF)      # that gateway's own clock
        self.assertEqual(self.saved["devices"][DEV_EUI]["gateway"], GATEWAY)

    async def test_reply_uses_the_best_copy_and_falls_back_when_it_cannot_send(self):
        address, nwk_key = await self.join_through_two_gateways()
        sightings = []

        async def uplink(counter):
            body = b"\x80" + address + b"\x80" + counter.to_bytes(2, "little")      # confirmed: needs an answer
            near = replace(request(1), payload=body + _data_mic(nwk_key, body, counter, 0))
            self.clock.now += 60
            self.assertTrue(self.manager.observe(FAR_GATEWAY, replace(near, rssi=-118, snr=-9.0, timestamp_us=7_000_000,
                                                                      source_ip="192.0.2.20")))
            self.assertTrue(self.manager.observe(GATEWAY, near, on_uplink=lambda *found: sightings.append(found)))
            await asyncio.gather(*self.manager._tasks)

        sent = len(self.sent)
        await uplink(0)
        self.assertEqual([gateway for gateway, _, _ in self.sent[sent:]], [GATEWAY])
        self.assertEqual(self.saved["devices"][DEV_EUI]["active"]["last_reception"]["gateway"], f"lorawan-{GATEWAY}")
        self.assertEqual(self.saved["devices"][DEV_EUI]["active"]["adr"]["snr"], [13.2])
        self.assertEqual(self.saved["devices"][DEV_EUI]["active"]["uplinks"], 1)       # two copies, one uplink

        sent = len(self.sent)
        self.tx_status = ["GATEWAY_UNAVAILABLE"]
        await uplink(1)
        used = self.sent[sent:]
        self.assertEqual([gateway for gateway, _, _ in used], [GATEWAY, FAR_GATEWAY])
        self.assertEqual(used[1][1], "192.0.2.20")
        self.assertEqual(used[1][2]["tmst"], 7_000_000 + 1_000_000)

    async def test_adr_keeps_every_gateway_sub_band_and_counts_gateways(self):
        async def save(value):
            self.saved = deepcopy(value)

        async def send(gateway, source, packet):
            self.sent.append((gateway, source, packet))
            return "NONE"

        self.manager = JoinManager({GATEWAY: {"channel_plan": "US915 sub-band 2"}, FAR_GATEWAY: {"channel_plan": "US915 sub-band 3"}},
                                   deepcopy(self.saved), save, send, lambda: None)
        self.manager.observe(GATEWAY, request(1))
        await self.approve()
        await asyncio.gather(*self.manager._tasks)
        session = self.saved["devices"][DEV_EUI]["offered"]
        address, nwk_key = session["address"].to_bytes(4, "little"), bytes.fromhex(session["nwk_key"])
        # The join accept lists both sub-bands: channels 8-23 and the two matching 500 kHz channels.
        accept = base64.b64decode(self.sent[0][2]["data"])
        encryptor = Cipher(algorithms.AES(KEY), modes.ECB()).encryptor()
        plain = encryptor.update(accept[1:]) + encryptor.finalize()
        self.assertEqual(int.from_bytes(plain[12:27], "little"), (0xFFFF << 8) | (0b110 << 64))

        async def uplink(counter, options=b""):
            body = b"\x40" + address + bytes([0x80 | len(options)]) + counter.to_bytes(2, "little") + options
            near = replace(request(1), payload=body + _data_mic(nwk_key, body, counter, 0))
            self.clock.now += 60
            self.manager.observe(FAR_GATEWAY, replace(near, rssi=-120, snr=-14.0, timestamp_us=7_000_000, source_ip="192.0.2.20"))
            self.manager.observe(GATEWAY, near)
            await asyncio.gather(*self.manager._tasks)

        await uplink(0, b"\x02")                                                # LinkCheckReq
        down = base64.b64decode(self.sent[-1][2]["data"])
        self.assertEqual(down[8:11], bytes([0x02, 28, 2]))                      # 13.2 dB above the -15 dB floor, two gateways
        await uplink(1)
        down = base64.b64decode(self.sent[-1][2]["data"])
        # Decided on the near gateway's 13.2 dB, not the far one's -14 dB; sub-bands 2 and 3 both stay enabled.
        self.assertEqual(down[8:-4], bytes.fromhex("03 30 0600 71  03 30 00ff 01  03 30 ff00 11"))
        self.assertEqual(self.saved["devices"][DEV_EUI]["active"]["adr"]["snr"], [13.2, 13.2])

    async def joined(self):
        """Join through the one gateway; return a coroutine function that sends a data uplink."""
        self.manager.observe(GATEWAY, request(1))
        await self.approve()
        await asyncio.gather(*self.manager._tasks)
        session = self.saved["devices"][DEV_EUI]["offered"]
        address, nwk_key = session["address"].to_bytes(4, "little"), bytes.fromhex(session["nwk_key"])

        async def uplink(counter, control=0, options=b"", wait=60):
            body = b"\x40" + address + bytes([control | len(options)]) + counter.to_bytes(2, "little") + options
            self.clock.now += wait
            self.manager.observe(GATEWAY, replace(request(1), payload=body + _data_mic(nwk_key, body, counter, 0)))
            await asyncio.gather(*self.manager._tasks)

        return uplink

    async def test_asks_for_device_status_once_a_day_and_reads_the_answer(self):
        uplink = await self.joined()
        sent = len(self.sent)
        await uplink(0)
        self.assertEqual(len(self.sent), sent)                                  # asked less than a day ago (never, at t=0)
        await uplink(1, wait=86_400)
        down = base64.b64decode(self.sent[-1][2]["data"])
        self.assertEqual(down[8:-4], b"\x06")                                   # DevStatusReq
        await uplink(2, options=bytes([0x06, 200, 0x3B]))                       # battery 200 of 254, margin -5 dB
        self.assertEqual(self.manager.device_status(DEV_EUI),
                         {"power": "battery", "battery_percent": 79, "margin_db": -5, "at": self.clock.now})
        self.assertEqual(self.manager.app_view(DEV_EUI)["device_status"]["battery_percent"], 79)
        sent = len(self.sent)
        await uplink(3)
        self.assertEqual(len(self.sent), sent)                                  # not asked again the same day
        await uplink(4, options=bytes([0x06, 0, 0x0A]))
        self.assertEqual(self.manager.device_status(DEV_EUI)["power"], "external")

    async def test_resends_an_unacknowledged_command_then_gives_up(self):
        uplink = await self.joined()
        await uplink(0)
        self.manager._data["devices"][DEV_EUI]["formatter_request"] = {
            "fport": 5, "payload": "0102", "status": "queued", "id": 77, "confirm": True}

        def command():
            return self.saved["devices"][DEV_EUI]["formatter_request"]

        for counter in (1, 2, 3):
            sent = len(self.sent)
            await uplink(counter)                                               # no acknowledgement bit
            self.assertEqual(len(self.sent), sent + 1)
            self.assertEqual(base64.b64decode(self.sent[-1][2]["data"])[0], 0xA0)   # confirmed downlink
            self.assertEqual((command()["status"], command().get("tries", 1)), ("sent", counter))
            shown = self.manager.app_view(DEV_EUI)["formatter_request"]
            self.assertEqual((shown.get("tries", 1), shown["max_tries"]), (counter, 3))
        sent = len(self.sent)
        await uplink(4)
        self.assertEqual(len(self.sent), sent)
        self.assertEqual(command()["status"], "failed")
        self.assertIn("did not acknowledge", command()["error"])

    async def test_acknowledged_command_is_not_resent(self):
        uplink = await self.joined()
        await uplink(0)
        self.manager._data["devices"][DEV_EUI]["formatter_request"] = {
            "fport": 5, "payload": "0102", "status": "queued", "id": 77, "confirm": True}
        await uplink(1)
        sent = len(self.sent)
        await uplink(2, control=0x20)                                           # ACK
        self.assertEqual(len(self.sent), sent)
        self.assertEqual(self.saved["devices"][DEV_EUI]["formatter_request"]["status"], "acknowledged")

    async def test_queued_downlinks_go_out_one_per_uplink_and_are_logged(self):
        uplink = await self.joined()
        await uplink(0)
        with self.assertRaisesRegex(ValueError, "hexadecimal"):
            await self.manager.async_queue_downlink(DEV_EUI, 7, "zz", False)
        await self.manager.async_queue_downlink(DEV_EUI, 7, "01 0A", False)
        await self.manager.async_queue_downlink(DEV_EUI, 8, "ff", True)
        await self.manager.async_queue_downlink(DEV_EUI, 9, "aa", False)
        view = self.manager.downlink_view(DEV_EUI)
        self.assertEqual((view["current"]["fport"], [c["fport"] for c in view["queue"]]), (7, [8, 9]))
        await self.manager.async_cancel_downlink(DEV_EUI, view["queue"][1]["id"])
        await uplink(1)
        self.assertEqual(base64.b64decode(self.sent[-1][2]["data"])[0], 0x60)       # unconfirmed
        self.assertEqual(self.manager.downlink_view(DEV_EUI)["current"]["status"], "sent")
        await uplink(2)
        self.assertEqual(base64.b64decode(self.sent[-1][2]["data"])[0], 0xA0)       # the confirmed one is next
        view = self.manager.downlink_view(DEV_EUI)
        self.assertEqual((view["current"]["fport"], view["queue"], [c["fport"] for c in view["log"]]), (8, [], [7]))
        with self.assertRaisesRegex(ValueError, "already been sent"):
            await self.manager.async_cancel_downlink(DEV_EUI, view["current"]["id"])
        await uplink(3, control=0x20)
        self.assertEqual(self.manager.downlink_view(DEV_EUI)["current"]["status"], "acknowledged")
        frames = self.manager.frames(DEV_EUI)
        kinds = [frame["kind"] for frame in frames]
        self.assertEqual(kinds.count("downlink"), 2)
        self.assertEqual((frames[0]["kind"], frames[0]["counter"]), ("uplink", 3))
        down = next(frame for frame in frames if frame["kind"] == "downlink")
        self.assertEqual((down["fport"], down["payload"], down["result"], down["confirmed"]), (8, "ff", "NONE", True))
        self.assertEqual(frames[0]["gateways"][0]["gateway"], f"lorawan-{GATEWAY}")
        self.assertNotIn(KEY.hex(), json.dumps(frames))

    async def test_class_c_command_is_sent_at_once_on_the_second_window(self):
        uplink = await self.joined()
        await uplink(0)
        await self.manager.async_set_class_c(DEV_EUI, True)
        sent = len(self.sent)
        await self.manager.async_queue_downlink(DEV_EUI, 12, "0102", True)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        self.assertEqual(len(self.sent), sent + 1)
        gateway, _source, packet = self.sent[-1]
        self.assertEqual((gateway, packet["imme"], packet["freq"], packet["datr"]), (GATEWAY, True, 923.3, "SF12BW500"))
        self.assertNotIn("tmst", packet)
        view = self.manager.downlink_view(DEV_EUI)
        self.assertEqual((view["class_c"], view["current"]["status"]), (True, "sent"))
        await uplink(1, control=0x20)
        self.assertEqual(self.manager.downlink_view(DEV_EUI)["current"]["status"], "acknowledged")

    async def test_counter_reset_accepts_a_device_that_started_again_from_zero(self):
        uplink = await self.joined()
        await uplink(0)
        await uplink(40)
        await uplink(3)
        self.assertEqual(self.saved["devices"][DEV_EUI]["active"]["fcnt"], 40)      # an old counter is a replay
        await self.manager.async_reset_counters(DEV_EUI)
        await uplink(3)
        self.assertEqual(self.saved["devices"][DEV_EUI]["active"]["fcnt"], 3)

    async def test_device_added_from_its_label_joins_when_first_heard(self):
        with self.assertRaisesRegex(ValueError, "AppKey"):
            await self.manager.async_register(DEV_EUI, "1234")
        await self.manager.async_register("11-22-33-44-55-66-77-88", KEY.hex().upper())
        row = self.manager.view()[0]
        self.assertEqual((row["dev_eui"], row["status"], row["join_eui"]), (DEV_EUI, "ready", None))
        with self.assertRaisesRegex(ValueError, "already added"):
            await self.manager.async_register(DEV_EUI, KEY.hex())
        self.manager.observe(GATEWAY, request(1))
        await asyncio.sleep(0)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.saved["devices"][DEV_EUI]["join_eui"], "0807060504030201")
        self.assertEqual([frame["kind"] for frame in self.manager.frames(DEV_EUI)], ["join_accept", "join_request"])

    async def test_removed_device_is_forgotten_and_must_be_approved_again(self):
        uplink = await self.joined()
        await uplink(0)
        self.assertTrue(await self.manager.async_remove(DEV_EUI))
        self.assertNotIn(DEV_EUI, self.saved["devices"])
        self.assertIsNone(self.manager.app_view(DEV_EUI))
        self.assertEqual(list(self.manager.joined_devices()), [])
        sent = len(self.sent)
        await uplink(1)                                                         # its old session no longer authenticates
        self.manager.observe(GATEWAY, request(2))
        await asyncio.gather(*self.manager._tasks)
        self.assertEqual(len(self.sent), sent)                                  # no join accept without a new approval
        self.assertEqual(self.manager.view()[0]["status"], "pending")
        self.assertFalse(await self.manager.async_remove(DEV_EUI))

    async def test_downlink_power_follows_the_gateway_setting(self):
        async def save(value):
            self.saved = deepcopy(value)

        async def send(gateway, source, packet):
            self.sent.append((gateway, source, packet))
            return "NONE"

        self.manager = JoinManager({GATEWAY: {"channel_plan": "US915 sub-band 2", "tx_power": 20}}, {}, save, send, lambda: None)
        self.manager.observe(GATEWAY, request(1))
        await self.approve()
        await asyncio.gather(*self.manager._tasks)
        self.assertEqual(self.sent[0][2]["powe"], 20)
        # A value set in the panel is saved and replaces the configured one.
        await self.manager.async_set_power(GATEWAY, 24)
        self.assertEqual((self.manager.power(GATEWAY), self.saved["gateway_power"]), (24, {GATEWAY: 24}))
        with self.assertRaises(ValueError):
            await self.manager.async_set_power(GATEWAY, 30)
        with self.assertRaises(ValueError):
            await self.manager.async_set_power(FAR_GATEWAY, 20)
        self.manager.observe(GATEWAY, request(2))
        await asyncio.gather(*self.manager._tasks)
        self.assertEqual(self.sent[-1][2]["powe"], 24)

    async def test_adr_gives_up_when_the_device_refuses(self):
        self.manager.observe(GATEWAY, request(1))
        await self.approve()
        await asyncio.gather(*self.manager._tasks)
        session = self.saved["devices"][DEV_EUI]["offered"]
        address = session["address"].to_bytes(4, "little")
        nwk_key = bytes.fromhex(session["nwk_key"])
        for counter in range(3):
            options = b"\x03\x05\x03\x07" if counter == 2 else b""       # the data rate was not accepted
            body = b"\x40" + address + bytes([0x80 | len(options)]) + counter.to_bytes(2, "little") + options
            self.clock.now += 60
            self.manager.observe(GATEWAY, replace(request(1), payload=body + _data_mic(nwk_key, body, counter, 0)))
            await asyncio.gather(*self.manager._tasks)
        self.assertEqual(self.manager.app_view(DEV_EUI)["data_rate"]["state"], "refused")
        sent = len(self.sent)
        for counter in range(3, 8):
            body = b"\x40" + address + b"\x80" + counter.to_bytes(2, "little")
            self.clock.now += 60
            self.manager.observe(GATEWAY, replace(request(1), payload=body + _data_mic(nwk_key, body, counter, 0)))
            await asyncio.gather(*self.manager._tasks)
        self.assertEqual(len(self.sent), sent)

    async def test_link_check_and_device_time_share_the_ack_window(self):
        self.manager.observe(GATEWAY, request(1))
        await self.approve()
        await asyncio.gather(*self.manager._tasks)
        session = self.saved["devices"][DEV_EUI]["offered"]
        address = session["address"].to_bytes(4, "little")
        app_key, nwk_key = bytes.fromhex(session["app_key"]), bytes.fromhex(session["nwk_key"])
        gps_seconds = 1_400_000_000
        body = b"\x80" + address + b"\x02\x00\x00\x02\x0d\x0a"
        body += _crypt_data(app_key, b"\x00", address, 0, 0)
        uplink = replace(request(1), payload=body + _data_mic(nwk_key, body, 0, 0), gps_time_ms=gps_seconds * 1000 + 500)
        self.manager.observe(GATEWAY, uplink)
        await asyncio.gather(*self.manager._tasks)
        down = base64.b64decode(self.sent[-1][2]["data"])
        options = b"\x02\x1c\x01\x0d" + gps_seconds.to_bytes(4, "little") + b"\x80"
        self.assertEqual(down[:-4], b"\x60" + address + b"\x29\x00\x00" + options)
        self.assertEqual(down[-4:], _data_mic(nwk_key, down[:-4], 0, 1))

        # An unconfirmed uplink can carry encrypted MAC commands on port zero.
        body = b"\x40" + address + b"\x00\x01\x00\x00" + _crypt_data(nwk_key, b"\x0d", address, 1, 0)
        self.manager.observe(GATEWAY, replace(uplink, payload=body + _data_mic(nwk_key, body, 1, 0)))
        await asyncio.gather(*self.manager._tasks)
        down = base64.b64decode(self.sent[-1][2]["data"])
        self.assertEqual(down[:-4], b"\x60" + address + b"\x06\x01\x00" + options[3:])

    async def test_qingping_intervals_wait_for_application_and_confirm_delivery(self):
        self.manager.observe(GATEWAY, request(1))
        await self.manager.async_approve(DEV_EUI, f"lorawan-{GATEWAY}", KEY.hex(), "qingping_cgp22lh")
        await asyncio.gather(*self.manager._tasks)
        session = self.saved["devices"][DEV_EUI]["offered"]
        address = session["address"].to_bytes(4, "little")
        app_key, nwk_key = bytes.fromhex(session["app_key"]), bytes.fromhex(session["nwk_key"])

        async def uplink(counter, data, *, mtype=0x80, control=0):
            body = bytes([mtype]) + address + bytes([control]) + counter.to_bytes(2, "little")
            if data:
                body += b"\x0a" + _crypt_data(app_key, data, address, counter, 0)
            self.manager.observe(GATEWAY, replace(request(1), payload=body + _data_mic(nwk_key, body, counter, 0)))
            await asyncio.gather(*self.manager._tasks)

        await uplink(0, b"\x00")
        self.assertIn("DR2 (SF8, 125 kHz)", self.manager.app_view(DEV_EUI)["deployment_notes"])
        self.assertEqual(self.manager.app_view(DEV_EUI)["configuration"]["fport"], 10)
        await self.manager.async_queue_formatter(DEV_EUI, 10, '{"recording_minutes":1,"upload_minutes":10}')
        await uplink(1, b"\x00")
        interval_request = {"fport": 10, "status": "queued", "recording_minutes": 1, "upload_minutes": 10, "max_tries": 3}
        self.assertEqual(self.manager.app_view(DEV_EUI)["formatter_request"], interval_request)
        self.assertEqual(self.manager.app_view(DEV_EUI)["configuration"]["request"]["values"],
                         {"recording_minutes": 1, "upload_minutes": 10})
        restored = self.build_manager()
        try:
            self.assertEqual(restored.app_view(DEV_EUI)["formatter_request"], interval_request)
        finally:
            await restored.async_stop()
        await uplink(2, bytes.fromhex("0143001130"))
        packet = base64.b64decode(self.sent[-1][2]["data"])
        self.assertEqual(packet[:9], b"\xa0" + address + b"\x20\x02\x00\x0a")
        self.assertEqual(_crypt_data(app_key, packet[9:-4], address, 2, 1).hex(), "014709000a003c00000000008318")
        self.assertEqual(self.manager.app_view(DEV_EUI)["formatter_request"], {**interval_request, "status": "sent"})
        self.clock.now += 5
        await uplink(3, b"", mtype=0x40, control=0x20)
        self.assertEqual(self.manager.app_view(DEV_EUI)["formatter_request"],
                         {**interval_request, "status": "acknowledged", "synced_at": self.clock.now})
        self.assertEqual(self.manager.app_view(DEV_EUI)["readings"], {})
        await self.manager.async_queue_configuration(DEV_EUI, "qingping_cgp22lh", {"recording_minutes": 2, "upload_minutes": 15})
        self.assertEqual(self.manager.app_view(DEV_EUI)["configuration"]["request"]["values"],
                         {"recording_minutes": 2, "upload_minutes": 15})

    async def test_profile_configuration_uses_encoder_and_waits_for_device_ack(self):
        definition = json.dumps({"fport": 9, "fields": [
            {"name": "period", "label": "Period (min)", "type": "integer", "min": 5, "max": 60},
            {"name": "enabled", "label": "Enabled", "type": "boolean"},
            {"name": "mode", "label": "Mode", "type": "select", "options": [{"label": "Quiet", "value": 0}]},
            {"name": "name", "label": "Name", "type": "text", "required": False, "max_length": 12},
        ]})
        decoder = "function decodeUplink(i) { return {data:{sample:i.bytes[0]}}; }"
        encoder = "function encodeDownlink(i) { return {fPort:i.fPort,bytes:[i.data.period, Number(i.data.enabled), i.data.mode]}; }"
        formatter = json.dumps({"formatters": {"up_formatter_parameter": decoder, "down_formatter_parameter": encoder}})
        profiles = await self.manager.async_manage_profile("create", None, manufacturer="Example", name="Configured sensor",
                                                            model="P-1", formatter=formatter, configuration=definition)
        entry = next(p for p in profiles if p["model"] == "P-1")
        profile_id = entry["id"]
        self.assertEqual(await self.manager.async_profile_formatter_sources(profile_id),
                         {"formatter": formatter, "uplink": decoder, "downlink": encoder})
        await self.manager.async_manage_profile("update", profile_id, manufacturer="Example", name="Renamed", model="P-1")
        self.assertEqual(next(p for p in self.manager.profile_library() if p["id"] == profile_id)["configuration"], entry["configuration"])
        self.manager.observe(GATEWAY, request(1))
        await self.manager.async_approve(DEV_EUI, f"lorawan-{GATEWAY}", KEY.hex(), profile_id)
        await asyncio.gather(*self.manager._tasks)
        session = self.saved["devices"][DEV_EUI]["offered"]
        address = session["address"].to_bytes(4, "little")
        app_key, nwk_key = bytes.fromhex(session["app_key"]), bytes.fromhex(session["nwk_key"])

        async def uplink(counter, flags=0):
            frame = b"\x40" + address + bytes([flags]) + counter.to_bytes(2, "little")
            self.manager.observe(GATEWAY, replace(request(1), payload=frame + _data_mic(nwk_key, frame, counter, 0)))
            await asyncio.gather(*self.manager._tasks)

        await uplink(0)
        with self.assertRaisesRegex(ValueError, "profile changed"):
            await self.manager.async_queue_configuration(DEV_EUI, "qingping_cgp22lh", {})
        fields = {"period": 15, "enabled": False, "mode": 0}
        with self.assertRaisesRegex(ValueError, "Period"):
            await self.manager.async_queue_configuration(DEV_EUI, profile_id, {**fields, "period": 90})
        await self.manager.async_queue_configuration(DEV_EUI, profile_id, fields)
        self.assertEqual(self.manager.app_view(DEV_EUI)["configuration"]["request"]["values"], fields)
        await uplink(1)
        frame = base64.b64decode(self.sent[-1][2]["data"])
        self.assertEqual(frame[:9], b"\xa0" + address + b"\x00\x00\x00\x09")
        self.assertEqual(_crypt_data(app_key, frame[9:-4], address, 0, 1), b"\x0f\x00\x00")
        self.assertEqual(self.manager.app_view(DEV_EUI)["configuration"]["request"]["status"], "sent")
        self.clock.now += 2
        await uplink(2, 0x20)
        self.assertEqual(self.manager.app_view(DEV_EUI)["configuration"]["request"],
                         {"fport": 9, "status": "acknowledged", "synced_at": self.clock.now, "values": fields})

    async def test_native_profile_exposes_its_parser_encoder_and_interval_fields(self):
        sources = await self.manager.async_profile_formatter_sources("makerfabs_agrosense_light")
        self.assertIn("def _agrosense_light", sources["uplink"])
        self.assertIn("def _agrosense_interval", sources["downlink"])
        entry = next(p for p in self.manager.profile_library() if p["id"] == "makerfabs_agrosense_light")
        self.assertEqual(entry["report_interval"]["fields"][0]["name"], "interval_minutes")
        self.assertEqual(entry["report_interval"]["fport"], 1)

    def test_agrosense_reference_timestamp_and_foreign_port(self):
        profile = PROFILES["makerfabs_agrosense_soil"]
        payload = bytes.fromhex("000805c71e0036ee8069cdcded00")
        self.assertEqual(profile.decode(2, payload), {"soil_adc": 1479, "battery_v": 3.0,
                                                      "report_interval_s": 3600, "device_time": 1775095277})
        self.assertEqual(profile.decode(1, payload), {})
        self.assertEqual(profile.decode(2, payload[:-1]), {})

    async def test_live_inspection_authenticates_frames_and_retests_captured_application(self):
        self.manager.observe(GATEWAY, request(1))
        await self.manager.async_approve(DEV_EUI, f"lorawan-{GATEWAY}", KEY.hex(), "qingping_cgp22lh")
        await asyncio.gather(*self.manager._tasks)
        session = self.saved["devices"][DEV_EUI]["offered"]
        address = session["address"].to_bytes(4, "little")
        app_key, nwk_key = bytes.fromhex(session["app_key"]), bytes.fromhex(session["nwk_key"])
        temperature = bytes.fromhex("014115015c7788b62fc29a00004e312e302e305f303034315dc6")
        reports = []

        def record(dev_eui, payload, status):
            reports.append((dev_eui, payload, status))

        for counter, payload, valid in ((0, temperature, True), (1, b"\x01\x43\x00\x11\x30", False), (2, None, True)):
            with self.subTest(counter=counter):
                body = b"\x40" + address + b"\x00" + counter.to_bytes(2, "little")
                if payload is not None:
                    body += b"\x0a" + _crypt_data(app_key, payload, address, counter, 0)
                mic = _data_mic(nwk_key, body, counter, 0)
                bad = replace(request(1), payload=body + mic[:3] + bytes([mic[3] ^ 1]))
                self.assertFalse(self.manager.observe(GATEWAY, bad, on_decode=record))
                self.assertTrue(self.manager.observe(GATEWAY, replace(request(1), payload=body + mic), on_decode=record))
                await asyncio.gather(*self.manager._tasks)
                dev_eui, report, status = reports[-1]
                self.assertEqual(dev_eui, DEV_EUI)
                self.assertEqual(report, (10, payload) if payload is not None else None)
                self.assertEqual(status["ok"], valid)
                if report is not None:
                    packet = {"hex": (body + mic).hex(), "decode": status, "_lorawan_application": (dev_eui, *report)}
                    self.assertNotIn("_lorawan_application", packet_view(packet))
                    tested = await self.manager.async_inspect_application(dev_eui, *report)
                    self.assertEqual(tested["ok"], valid)
                    if valid:
                        self.assertEqual(tested["values"]["temperature"], 26.4)
        self.assertEqual(len(self.sent), 1)

    async def test_profile_crud_persists_and_keeps_assigned_codec(self):
        start = self.manager.profile_library()
        self.assertGreaterEqual(sum(p["manufacturer"] == "Dragino" for p in start), 100)
        self.assertGreaterEqual(sum(p["manufacturer"] == "Milesight" for p in start), 150)
        self.assertTrue(all(p["description"] for p in start))
        milesight = next(p for p in start if p["id"] == "milesight-em300-th")
        self.assertTrue(milesight["source"].endswith("/em-series/em300-th"))
        self.assertIn("temperature", milesight["description"].lower())
        self.assertTrue(next(p for p in start if p["id"] == "milesight-wts305")["source"].endswith("/milesight-iot/wts305/"))
        self.assertTrue(next(p for p in start if p["id"] == "dragino-lht65n")["source"].endswith("/LHT65N"))
        profiles = await self.manager.async_manage_profile("create", None, manufacturer="  Test Maker ", name="Meter", model="T-1")
        entry = next(p for p in profiles if p["model"] == "T-1")
        self.assertEqual((entry["manufacturer"], entry["decoder"]), ("Test Maker", False))
        profiles = await self.manager.async_manage_profile("update", entry["id"], manufacturer="Test Maker", name="Probe", model="T-2")
        self.assertEqual(next(p for p in profiles if p["id"] == entry["id"])["name"], "Probe")
        recreated = self.build_manager()
        self.assertEqual(recreated.profile_library(), profiles)
        await recreated.async_stop()
        profiles = await self.manager.async_manage_profile("delete", entry["id"])
        self.assertEqual(profiles, start)

        await self.manager.async_manage_profile("delete", "dragino-lht65n")
        recreated = self.build_manager()
        self.assertFalse(any(p["id"] == "dragino-lht65n" for p in recreated.profile_library()))
        await recreated.async_stop()

    async def test_profile_deployment_notes_persist_and_allow_clearing(self):
        key = "qingping_cgp22lh"
        fields = {"manufacturer": "Qingping", "name": "Temp & RH Monitor Pro S", "model": "CGP22LH"}

        def profile(entries):
            return next(entry for entry in entries if entry["id"] == key)

        baseline = profile(self.manager.profile_library())["deployment_notes"]
        self.assertIn("DR2", baseline)
        entries = await self.manager.async_manage_profile("update", key, **fields, description="Description only")
        self.assertEqual(profile(entries)["deployment_notes"], baseline)
        note = "Set DR2.\nConfirm channel group before mounting."
        await self.manager.async_manage_profile("update", key, **fields, deployment_notes=note)
        recreated = self.build_manager()
        try:
            entries = await recreated.async_manage_profile("update", key, **fields)
            self.assertEqual(profile(entries)["deployment_notes"], note)
            self.assertEqual(profile(entries)["description"], "Description only")
            with self.assertRaisesRegex(ValueError, "Deployment notes"):
                await recreated.async_manage_profile("update", key, **fields, deployment_notes="a" * 1001)
            entries = await recreated.async_manage_profile("update", key, **fields, deployment_notes="")
            self.assertEqual(profile(entries)["deployment_notes"], "")
        finally:
            await recreated.async_stop()

    async def test_imported_formatter_persists_and_tests_without_transmitting(self):
        source = json.dumps({"formatters": {
            "up_formatter_parameter": "function decodeUplink(i) { return {data: {temperature: i.bytes[0], port: i.fPort}}; }",
            "down_formatter_parameter": "function encodeDownlink(i) { return {fPort: 85, bytes: [i.data.interval]}; }",
        }})
        profiles = await self.manager.async_manage_profile(
            "create", None, manufacturer="Example", name="Meter", model="M-1", description="Reports temperature.", formatter=source)
        entry = next(p for p in profiles if p["model"] == "M-1")
        key = entry["id"]
        self.assertTrue(entry["decoder"] and entry["encoder"] and entry["has_formatter"])
        self.assertNotIn("formatter", entry)
        await self.manager.async_manage_profile("update", key, manufacturer="Example", name="Renamed", model="M-1")
        restarted = self.build_manager()
        try:
            self.assertEqual(restarted.profile_formatter(key), source)
            self.assertEqual(next(p["description"] for p in restarted.profile_library() if p["id"] == key), "Reports temperature.")
            for payload, encoding in (("1A", "hex"), ("Gg==", "base64"),
                                      ('{"uplink_message":{"f_port":2,"frm_payload":"Gg=="}}', "json"),
                                      ('{"fPort":2,"data":"Gg=="}', "auto")):
                decoded = await restarted.async_test_profile(key, None, "decode", payload, 2, encoding)
                self.assertEqual(decoded, {"fPort": 2, "values": {"temperature": 26, "port": 2}})
            encoded = await restarted.async_test_profile(key, None, "encode", '{"interval": 60}', 2, "json")
            self.assertEqual(encoded, {"fPort": 85, "bytes": [60], "hex": "3C", "base64": "PA=="})
            self.assertFalse(self.sent)
        finally:
            await restarted.async_stop()
        await self.manager.async_manage_profile("update", key, manufacturer="Example", name="Renamed", model="M-1", formatter="")
        self.assertEqual(self.manager.profile_formatter(key), "")

    async def test_soil_calibration_in_payload_preview(self):
        report = await self.manager.async_test_profile("makerfabs_agrosense_soil", None, "decode",
                                                       "00 06 06 1A 1E 00 36 EE 80 00", 2, "hex", 2000, 1000)
        self.assertEqual(report["values"]["soil_adc"], 1562)
        self.assertEqual(report["values"]["soil_moisture_pct"], 43.8)

    async def test_assigned_formatter_decodes_and_queues_on_uplink(self):
        self.manager.observe(GATEWAY, request(1))
        await self.approve()
        await asyncio.sleep(0)
        session = self.saved["devices"][DEV_EUI]["offered"]
        address = session["address"].to_bytes(4, "little")
        app_key, nwk_key = bytes.fromhex(session["app_key"]), bytes.fromhex(session["nwk_key"])

        async def uplink(counter, sample):
            body = b"\x40" + address + b"\x00" + counter.to_bytes(2, "little") + b"\x55"
            body += _crypt_data(app_key, sample, address, counter, 0)
            self.manager.observe(GATEWAY, replace(request(1), payload=body + _data_mic(nwk_key, body, counter, 0)))
            await asyncio.gather(*self.manager._tasks)

        await uplink(0, b"\x15")
        source = """
            function decodeUplink(i) {
                return {data: i.bytes[0] === 21 ? {temperature: 21, batteryPercentage: 58} : {temperature: i.bytes[0]}};
            }
            function encodeDownlink(i) { return {fPort: 85, bytes: [i.data.interval]}; }
        """
        profiles = await self.manager.async_manage_profile("create", None, manufacturer="Example", name="Probe", model="P", formatter=source)
        custom = next(p["id"] for p in profiles if p["model"] == "P")
        await self.manager.async_configure(DEV_EUI, custom, None)
        self.assertEqual(self.manager.app_view(DEV_EUI)["decoded"], {"temperature": 21, "batteryPercentage": 58})
        await self.manager.async_queue_formatter(DEV_EUI, 2, '{"interval":60}')
        self.assertEqual(self.manager.app_view(DEV_EUI)["formatter_request"]["status"], "queued")
        self.assertEqual(len(self.sent), 1)  # Join accept only.
        await uplink(1, b"\x16")
        self.assertEqual(self.manager.app_view(DEV_EUI)["decoded"], {"temperature": 22})
        self.assertEqual(self.manager.app_view(DEV_EUI)["readings"], {"battery_pct": 58})
        self.assertEqual(self.manager.app_view(DEV_EUI)["formatter_request"]["status"], "sent")
        downlink = base64.b64decode(self.sent[-1][2]["data"])
        self.assertEqual(downlink[8], 85)
        self.assertEqual(_crypt_data(app_key, downlink[9:-4], address, 0, 1), b"\x3c")
        await self.manager.async_configure(DEV_EUI, None, None)
        self.assertEqual(self.manager.app_view(DEV_EUI)["readings"], {})

    async def test_join_can_bind_sensecap_profile_and_keep_periodic_status(self):
        self.manager.observe(GATEWAY, request(1))
        with self.assertRaisesRegex(ValueError, "Unknown LoRaWAN device profile"):
            await self.manager.async_approve(DEV_EUI, f"lorawan-{GATEWAY}", KEY.hex(), "missing")
        self.assertFalse(self.sent)
        profile = "sensecap-s2104"
        await self.manager.async_approve(DEV_EUI, f"lorawan-{GATEWAY}", KEY.hex(), profile)
        await asyncio.gather(*self.manager._tasks)
        session = self.saved["devices"][DEV_EUI]["offered"]
        address = session["address"].to_bytes(4, "little")
        app_key, nwk_key = bytes.fromhex(session["app_key"]), bytes.fromhex(session["nwk_key"])
        self.assertEqual(self.manager.view()[0]["profile"], profile)

        for counter, sample in enumerate(("00070064000500010610B45F0000010710A41F00003259",
                                          "010610245E0000010710BCB10000A3D9")):
            body = b"\x40" + address + b"\x00" + counter.to_bytes(2, "little") + b"\x02"
            body += _crypt_data(app_key, bytes.fromhex(sample), address, counter, 0)
            self.manager.observe(GATEWAY, replace(request(1), payload=body + _data_mic(nwk_key, body, counter, 0)))
            await asyncio.gather(*self.manager._tasks)

        restored = self.build_manager()
        try:
            self.assertEqual(restored.view()[0]["profile"], profile)
            self.assertEqual(restored.app_view(DEV_EUI)["readings"],
                             {"soil_moisture_pct": 45.5, "temperature": 24.1, "battery_pct": 100, "report_interval_s": 300})
            await restored.async_configure(DEV_EUI, None, None)
            self.assertEqual(restored.app_view(DEV_EUI)["readings"], {})
        finally:
            await restored.async_stop()

    def test_merged_attributed_packet_counts_device_once_and_updates_both_gateways(self):
        tracker = Tracker()
        data = "40 a5 a2 b2 01 00 00 00 01 aa 00 00 00 00"
        first, second = f"lorawan-{GATEWAY}", "lorawan-other"
        packet = tracker.handle(100, first, data, -48, radio="sx1302", protocol="lorawan")
        self.assertFalse(tracker.devices)
        packet["lorawan_rx"] = {first: {"at": 100, "frequency_hz": 904_500_000, "snr": 13.2}}
        tracker.attribute_lorawan_uplink(packet, DEV_EUI, 0x01B2A2A5)
        merged = tracker.handle(100.1, second, data, -51, radio="sx1302", protocol="lorawan")
        self.assertIs(packet, merged)
        merged["lorawan_rx"][second] = {"at": 100.1, "frequency_hz": 904_500_000, "snr": 11.0}
        tracker.attribute_lorawan_uplink(merged, DEV_EUI, 0x01B2A2A5)
        dev = tracker.devices[packet["device"]]
        self.assertEqual((dev["packets"], dev["events"], dev["last_seen"]), (1, 1, 100.1))
        self.assertEqual({key: signal["count"] for key, signal in dev["signal"].items()}, {first: 1, second: 1})


class VendorProfileTests(unittest.TestCase):
    def test_sensecap_catalog_and_vendor_hint(self):
        catalog = dict(lorawan_sensecap.catalog())
        self.assertEqual(len(catalog), 25)
        self.assertTrue(all(row["description"] and row["source"] for row in catalog.values()))
        self.assertEqual(catalog["sensecap-s2101"]["sku"], "114992867")
        self.assertEqual(lorawan_sensecap.manufacturer_hint("2cf7f1c00416000b"), "Seeed SenseCAP")
        self.assertIsNone(lorawan_sensecap.manufacturer_hint("48e663fffe300617"))

    def test_sensecap_sample_reports_and_other_models(self):
        samples = [
            ("S2101", "010110B068000001021088F400008CFF", {"temperature": 26.8, "humidity": 62.6}),
            ("S2102", "010310A8550200E3E9", {"lux": 153}),
            ("S2103", "01041080140700010110F46500000102107C7D01003C4D", {"co2_ppm": 464, "temperature": 26.1, "humidity": 97.66}),
            ("S2104", "010610245E0000010710BCB10000A3D9", {"temperature": 24.1, "soil_moisture_pct": 45.5}),
            ("S2105", "0106105C5D000001071048A30000010C10B4000000DD0A", {"temperature": 23.9, "soil_moisture_pct": 41.8, "soil_ec": 0.18}),
            ("S2106", "01011072650000010a108f1a0000e191", {"temperature": 25.97, "soil_ph": 6.799}),
            ("S2108", "0106107a67000001071048a30000010c1064000000016d109e480000016c106c0200001c12",
             {"temperature": 26.49, "soil_moisture_pct": 41.8, "soil_ec": 0.1, "soil_permittivity": 18.59, "soil_pore_ec": 0.62}),
        ]
        for model, sample, readings in samples:
            with self.subTest(model=model):
                profile = PROFILES[lorawan_sensecap.profile_key(model)]
                payload = bytes.fromhex(sample)
                self.assertEqual(profile.decode(2, payload), readings)
                self.assertEqual(profile.decode(4, payload), {})
                self.assertEqual(profile.decode(2, payload[:-1]), {})
        self.assertEqual(PROFILES["sensecap-s2101"].decode(2, bytes.fromhex(samples[2][1])), {})

    def test_chirpstack_codec_and_isolation(self):
        source = json.dumps({"deviceProfile": {"payloadCodecScript": """
            var Buffer = Uint8Array;
            function Decode(fPort, bytes) {
                return {value: bytes[0], port: fPort, host: typeof require + typeof fetch};
            }
            function Encode(fPort, data) { return [data.value]; }
        """}})
        self.assertEqual(lorawan_codec.decode(source, 85, b"\x05"), {"value": 5, "port": 85, "host": "undefinedundefined"})
        self.assertEqual(lorawan_codec.encode(source, 85, {"value": 5}), (85, b"\x05"))
        with self.assertRaisesRegex(ValueError, "interrupted"):
            lorawan_codec.decode("function Decoder() { while(true) {} }", 2, b"\x05")
        with self.assertRaises(ValueError):
            lorawan_codec.encode("function Encoder() { return [256]; }", 2, {})

    def test_published_makerfabs_samples(self):
        pressure = PROFILES["makerfabs_agrosense_pipe_pressure"].decode(2, bytes.fromhex(
            "00 01 28 0c e4 00 00 00 00 00 00 00 00 00 36 ee 80 69 cd cd ed 00"))
        self.assertEqual((pressure["pressure_kpa"], pressure["pressure_sensor_v"], pressure["report_interval_s"]), (1126.8, 3.3, 3600))
        light = PROFILES["makerfabs_agrosense_light"].decode(2, bytes.fromhex("00 03 1d 00 00 22 d4 00 36 ee 80 69 cd cd ed 00"))
        self.assertEqual((light["lux"], light["battery_v"], light["report_interval_s"]), (89.16, 2.9, 3600))
        gen2 = PROFILES["makerfabs_lowaasr01"].decode(2, bytes.fromhex("00 08 05 c7 1e 02 a1 ff f6"))
        self.assertEqual(gen2, {"soil_adc": 1479, "battery_v": 3.0, "humidity": 67.3, "temperature": -1.0})

    def test_makerfabs_light_sensor_live_reports(self):
        decode = PROFILES["makerfabs_agrosense_light"].decode
        for sample, interval in (("00 03 1f 00 00 1c f8 00 36 ee 80 00 00", 3600),
                                 ("00 04 1f 00 00 1c f8 00 04 93 e0 00 00", 300)):
            with self.subTest(interval=interval):
                self.assertEqual(decode(2, bytes.fromhex(sample)),
                                 {"battery_v": 3.1, "battery_estimate_pct": 100,
                                  "lux": 74.16, "report_interval_s": interval})

        sample = bytearray.fromhex("00 04 1f 00 00 1c f8 00 04 93 e0 00 00")
        for voltage, expected in ((19, 0), (24, 40), (30, 100)):
            with self.subTest(voltage=voltage):
                sample[2] = voltage
                self.assertEqual(decode(2, sample)["battery_estimate_pct"], expected)
        sample[2] = 0
        self.assertNotIn("battery_estimate_pct", decode(2, sample))

    def test_qingping_sample_from_manual(self):
        sample = bytes.fromhex("014115015c7788b62fc29a00004e312e302e305f303034315dc6")
        decode = PROFILES["qingping_cgp22lh"].decode
        self.assertEqual(decode(2, sample), {"temperature": 26.4, "device_time": 1551337654, "humidity": 66.6, "battery_pct": 78})
        self.assertEqual(decode(2, sample[:-1]), {})

    def test_qingping_history_from_manual_uses_latest_record(self):
        sample = bytes.fromhex("014125005c7788b60005" + "2fc29a00004e" * 5 + "488c")
        decode = PROFILES["qingping_cgp22lh"].decode
        self.assertEqual(decode(10, sample), {"temperature": 26.4, "device_time": 1551337674, "humidity": 66.6, "battery_pct": 78})
        latest = sample[:-8] + bytes.fromhex("2FF2F5000050") + sample[-2:]
        self.assertEqual(decode(10, latest), {"temperature": 26.7, "device_time": 1551337674, "humidity": 75.7, "battery_pct": 80})
        self.assertEqual(decode(10, sample[:-1]), {})
        self.assertEqual(decode(10, bytes.fromhex("0143001130")), {})

    def test_qingping_interval_command_matches_vendor_example(self):
        encode = PROFILES["qingping_cgp22lh"].encode_command
        port, payload = encode({"upload_minutes": 60, "recording_minutes": 15})
        self.assertEqual(port, 10)
        self.assertEqual(payload.hex(), "014709003c03840000000000285e")
        with self.assertRaises(ValueError):
            encode({"upload_minutes": 5, "recording_minutes": 0})

    def test_dragino_frames_use_distinct_formats(self):
        pb01 = PROFILES["dragino-pb01"].decode(2, bytes.fromhex("0c ea 03 01 01 11 02 a8"))
        self.assertEqual(pb01, {"battery_v": 3.306, "temperature": 27.3, "humidity": 68})
        lht65 = PROFILES["dragino-lht65n"].decode(2, bytes.fromhex("cb 45 ff 06 02 a8 00 00 00 00 00"))
        self.assertEqual(lht65, {"battery_v": 2.885, "temperature": -2.5, "humidity": 68})


class DownlinkTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_matches_tx_ack_to_gateway_route_and_token(self):
        sent = []
        forwarder = PacketForwarder([GATEWAY], lambda _: None, lambda *_: None)
        forwarder.connection_made(SimpleNamespace(sendto=lambda *args: sent.append(args)))
        eui = bytes.fromhex(GATEWAY)
        forwarder.datagram_received(b"\x02\x01\x00\x02" + eui, PEER)
        result = asyncio.create_task(forwarder.async_transmit(GATEWAY, PEER[0], {"tmst": 123}))
        await asyncio.sleep(0)
        frame, destination = sent[-1]
        self.assertEqual(destination, PEER)
        self.assertEqual(frame[3], 3)
        self.assertEqual(json.loads(frame[4:]), {"txpk": {"tmst": 123}})
        ack = frame[:3] + b"\x05" + eui
        forwarder.datagram_received(ack, (PEER[0], PEER[1] + 1))
        self.assertFalse(result.done())
        forwarder.datagram_received(ack, PEER)
        self.assertEqual(await result, "NONE")

    async def test_sends_a_reply_through_the_gateways_espnow_radio(self):
        sent = []
        forwarder = PacketForwarder([GATEWAY], lambda _: None, lambda *_: None)
        forwarder.connection_made(SimpleNamespace(sendto=lambda *args: sent.append(args)))
        eui = bytes.fromhex(GATEWAY)
        self.assertEqual(await forwarder.async_transmit_link(GATEWAY, b"\x60reply"), "GATEWAY_UNAVAILABLE")
        forwarder.datagram_received(b"\x02\x01\x00\x02" + eui, PEER)
        result = asyncio.create_task(forwarder.async_transmit_link(GATEWAY, b"\x60reply"))
        await asyncio.sleep(0)
        frame, destination = sent[-1]
        self.assertEqual(destination, PEER)
        self.assertEqual(json.loads(frame[4:]), {"txpk": {"imme": True, "modu": "ESPNOW", "size": 6,
                                                          "data": base64.b64encode(b"\x60reply").decode()}})
        forwarder.datagram_received(frame[:3] + b"\x05" + eui + b'{"txpk_ack":{"error":"TX_FREQ"}}', PEER)
        self.assertEqual(await result, "TX_FREQ")
