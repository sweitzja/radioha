"""YoLink YS7804 (LoRaWAN 1.1, confirmed-data-up, FPort 1, listen-only).

RadioHA holds the device's derived 1.1 session keys, hears its uplinks on one fixed channel,
authenticates each with the cmacF half of the 1.1 MIC (AES-CMAC(FNwkSIntKey, B0)[0:2] == MIC[2:4]),
decrypts the FRMPayload with the AppSKey, and maps it to a motion reading. It never answers the
device (listen-only). The model number "YS7804" auto-selects the decoder at registration.

Every key and identifier here is a throwaway test constant. The D8:8B:4C prefix is only the public
YoLink OUI (vendor recognition); no real device key or identifier belongs in this repository.
"""

import asyncio
import unittest

import loader  # noqa: F401
from radioha.lorawan import Reception
from radioha.lorawan_join import JoinManager, _crypt_data, _data_mic

# ---- throwaway test keys (NOT real) ----
FNWK = bytes.fromhex("0102030405060708090a0b0c0d0e0f10")   # FNwkSIntKey: authenticates the uplink MIC
SNWK = bytes.fromhex("1112131415161718191a1b1c1d1e1f20")   # SNwkSIntKey: stored, unused while listen-only
NWKSENC = bytes.fromhex("2122232425262728292a2b2c2d2e2f30")  # NwkSEncKey: held in the nwk_key slot
APPS = bytes.fromhex("3132333435363738393a3b3c3d3e3f40")   # AppSKey: decrypts the FRMPayload

DEV_EUI = "D88B4C00DEADBEEF"   # OUI D88B4C -> vendor "yolink"; the rest is fake
ADDR = 0x0684CE47              # a DevAddr (printed big-endian; little-endian on the air)
GATEWAY = "lilygo-sc"

# Decrypted YS7804 application payloads (FPort 1): byte 1 is the YoLink message type.
ALERT_PT = bytes.fromhex("0028010304700101000103")    # 0x28 = Alert  -> motion
STATUS_PT = bytes.fromhex("0081000304700101000103")   # 0x81 = StatusChange -> no motion


def yolink_uplink(fnwk: bytes, apps: bytes, fcnt: int, port: int, plaintext: bytes) -> bytes:
    """A YoLink 1.1 confirmed-data-up frame: encrypt the payload with AppSKey, then set the MIC's
    high half to cmacF (the metadata-free half RadioHA validates). The low half (cmacS) is not
    checked for a listen-only device, so a placeholder is fine there."""
    addr = ADDR.to_bytes(4, "little")
    body = b"\x80" + addr + b"\x00" + (fcnt & 0xFFFF).to_bytes(2, "little")
    body += bytes([port]) + _crypt_data(apps, plaintext, addr, fcnt, 0)
    cmac_f = _data_mic(fnwk, body, fcnt, 0)[:2]        # AES-CMAC(FNwkSIntKey, B0 | body)[0:2]
    return body + bytes(2) + cmac_f                    # MIC = <cmacS placeholder> | cmacF


def heard(frame: bytes, rssi: int = -50, snr: float = 8.0) -> Reception:
    return Reception(frame, 910_300_000, rssi, snr, "SF7BW125", 1, None)


class YoLinkYs7804Tests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.saved, self.sent = {}, []

        async def save(value):
            self.saved = value

        async def send(gateway, source, packet):     # must never be called for a listen-only device
            self.sent.append((gateway, packet))
            return "NONE"

        self.manager = JoinManager({}, {}, save, send, lambda: None)
        # model="YS7804" auto-selects profile "yolink-ys7804"; lorawan11 seeds the split-key session.
        await self.manager.async_register_abp(
            DEV_EUI, "0684CE47", NWKSENC.hex(), APPS.hex(),
            lorawan11=True, fnwksint_key=FNWK.hex(), snwksint_key=SNWK.hex(), model="YS7804")

    async def asyncTearDown(self):
        await self.manager.async_stop()

    async def _feed(self, fcnt: int, plaintext: bytes) -> bool:
        queued = self.manager.observe(GATEWAY, heard(yolink_uplink(FNWK, APPS, fcnt, 1, plaintext)))
        await asyncio.gather(*self.manager._tasks)
        return queued

    async def test_model_number_auto_selected_the_decoder(self):
        view = self.manager.app_view(DEV_EUI)
        self.assertEqual(view["profile"], "yolink-ys7804")
        # The model also surfaces so the device card can show it as the description by default.
        self.assertEqual(view["model"], "YS7804")

    async def test_alert_turns_motion_on(self):
        self.assertTrue(await self._feed(21, ALERT_PT))
        self.assertIs(self.manager.app_view(DEV_EUI)["readings"].get("motion"), True)
        self.assertEqual(self.sent, [])               # listen-only: never answered

    async def test_statuschange_turns_motion_off(self):
        self.assertTrue(await self._feed(68, STATUS_PT))
        self.assertIs(self.manager.app_view(DEV_EUI)["readings"].get("motion"), False)
        self.assertEqual(self.sent, [])

    async def test_wrong_fnwksintkey_is_rejected(self):
        wrong = bytes.fromhex("ffffffffffffffffffffffffffffffff")
        frame = yolink_uplink(wrong, APPS, 21, 1, ALERT_PT)   # MIC computed with the wrong key
        self.assertFalse(self.manager.observe(GATEWAY, heard(frame)))
        await asyncio.gather(*self.manager._tasks)
        self.assertNotIn("motion", self.manager.app_view(DEV_EUI)["readings"])


if __name__ == "__main__":
    unittest.main()
